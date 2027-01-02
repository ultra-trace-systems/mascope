"""Uploading the files the watcher reports: when, how often, and what then.

A complete file waits until nothing has read or written it for the configured time,
is uploaded by one of a few workers, is tried again while the failure is one
that can clear, and is set aside in ``failed_uploads`` when it cannot be
uploaded. A server that cannot be reached at all is waited for as long as it
takes: an outage is not the file's fault, and no person should have to put
the file back once the server answers again.
"""

import logging
import os
import shutil
import time
from queue import Empty, Queue
from threading import Event, Lock

from mascope_file_agent._threads import Task, interrupts
from mascope_file_agent.state import UploadRecord
from mascope_sdk import api_post_file_tus
from mascope_sdk.acquisition import sidecar_path
from mascope_sdk.exceptions import (
    AuthenticationError,
    MascopeAPIError,
    MascopeConnectionError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)


#: The folder inside the watched one where files that could not be uploaded
#: are set aside, each in the subfolder it has in the watched one. Never
#: watched.
FAILED_UPLOADS_DIR = "failed_uploads"

#: Seconds between two looks at the files waiting to be uploaded.
POLL_INTERVAL = 1

#: Seconds between two attempts at a file whose upload failed, and the first
#: wait for a server that cannot be reached.
RETRY_DELAY = 30

#: The longest wait between two attempts while the server cannot be reached.
#: The wait doubles from ``RETRY_DELAY`` up to this, so that a long outage
#: costs a request every few minutes per file rather than one every half a
#: minute, and a file still gets through within this long of its end.
MAX_RETRY_DELAY = 5 * 60

#: HTTP statuses that say the server, or a proxy in front of it, cannot take
#: the upload just now, and will once it can: a gateway with no server behind
#: it (502, 504), a server down for maintenance or overloaded (503), a disk
#: nearly full (507), a rate limit (429) and the two "send it again" answers
#: (408, 425). The SDK retries the same ones within one request. A CDN or
#: tunnel in front of the server answers with codes of its own when the
#: server host is down or unreachable (520 to 524, 530), and these are waited
#: out too; the SDK does not retry them. A 500 is not here: it can be the
#: server failing on this one file, which waiting does not mend, so it keeps
#: the counted attempts. 520 (an empty or odd answer from the server) and 524
#: (the server took too long) could in principle come from that too, and
#: stay in the set all the same: behind a CDN they are what a host that is
#: down or overloaded gives, and waiting costs no disk.
OUTAGE_STATUSES = frozenset(
    {408, 425, 429, 502, 503, 504, 507, 520, 521, 522, 523, 524, 530}
)

#: How many files are uploaded at the same time.
UPLOAD_WORKERS = 3


def mkdir(*args: tuple) -> str:
    """
    Creates a directory at the specified path if it does not already exist.

    :param args: Components of the path to be joined.
    :type args: tuple
    :return: The path of the created directory.
    :rtype: str
    """

    path = os.path.join(*args)
    os.makedirs(path, exist_ok=True)
    return path


def _is_outage(error: Exception) -> bool:
    """Whether an upload failed because the server cannot be reached just now.

    A connection that cannot be made or that dropped, a request that timed
    out, and a status from :data:`OUTAGE_STATUSES`. Such a failure says
    nothing about the file, so it is waited out however long it lasts.

    :param error: What the upload raised.
    :type error: Exception
    :return: True for an outage, False for anything else.
    :rtype: bool
    """
    if isinstance(error, MascopeConnectionError):
        # MascopeTimeoutError included, which is one of these.
        return True
    return isinstance(error, MascopeAPIError) and error.status_code in OUTAGE_STATUSES


def _outage_delay(failures: int) -> float:
    """Seconds to wait after the given number of outage failures in a row.

    :param failures: How many attempts in a row the outage has failed, 1 or
        more.
    :type failures: int
    :return: ``RETRY_DELAY`` doubled for each failure after the first, at
        most ``MAX_RETRY_DELAY``.
    :rtype: float
    """
    # The exponent is capped so that a wait days long does not build a huge
    # integer only to throw it away.
    return min(RETRY_DELAY * 2 ** min(failures - 1, 32), MAX_RETRY_DELAY)


def _minutes(seconds: float) -> str:
    """A length of time for the log: seconds under two minutes, else minutes.

    :param seconds: The length of time.
    :type seconds: float
    :return: For example ``45 s`` or ``12 min``.
    :rtype: str
    """
    if seconds < 120:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.0f} min"


def _rejection_guidance(error: Exception) -> str:
    """What the operator should do about an upload the server refused outright.

    These are not failures waiting to clear: the request was understood and
    rejected, so the only useful thing the agent can do is name the cause and
    the fix. The commonest by far is a file whose name does not identify an
    instrument, which the person at the acquisition software can correct.

    :param error: The terminal error raised by the upload.
    :type error: Exception
    :return: A sentence or two of guidance, appended to the log line.
    :rtype: str
    """
    if isinstance(error, PermissionDeniedError):
        # Before the look for "instrument" in the message, which carries the
        # URL: a host can have the word in its name.
        return (
            "The server accepted this machine's credential but not the upload. "
            "Usually the machine's account lacks the editor role on the "
            "instrument's acquisition workspace. If the machine is listed "
            "among that workspace's members, have a workspace admin make it "
            "an editor. If it is not, run the agent's setup to pair it again, "
            "approved by someone who is an editor of that workspace. If the "
            "role is in place, a proxy in front of the server may be refusing "
            "the upload."
        )

    message = str(error).lower()

    if "instrument" in message:
        return (
            "Mascope reads the instrument from the start of the file name, up "
            "to the first underscore - 'Orbion_...' is instrument 'Orbion' - "
            "and this name does not give one it recognizes. Either have the "
            "acquisition software name files that way, or set "
            "'filename_prefix' in the agent configuration to add it, "
            "including the underscore (filename_prefix = 'Orbion_')."
        )
    if isinstance(error, NotFoundError):
        return (
            "A 404 usually means the configured host is not the Mascope API "
            "(in development setups the frontend dev server cannot receive "
            "uploads; use the backend address, e.g. http://localhost:8090), "
            "or that the server is too old to accept agent uploads. Fix "
            "'host' in the agent configuration and restart it, or update the "
            "server."
        )
    return (
        "The server understood the request and rejected it, so sending the "
        "same file again cannot succeed."
    )


class FileUploader:
    """Upload the files handed over, each after it has been left alone a while.

    :meth:`enqueue` takes a complete file; :meth:`run_until_complete` hands it
    to the upload workers once it has not been read or written for the configured
    ``timeout``; a worker uploads it, retrying while that can help.

    :param settings: The agent's settings.
    :param url: The server's base URL.
    :param credentials: Holds the live access token, and replaces a refused one.
    :param logger: Where the lines go.
    :param shutdown_event: Set to stop taking files.
    :param timezone: IANA timezone reported with each upload; None when this
        machine could not name its zone.
    :param instrument: Name of the instrument reported with each upload; None
        leaves the server reading it from the file name.
    :param status_follower: Told of each uploaded file, to follow what the
        server makes of it; None to follow nothing.
    :param provenance: Asked for what goes with each upload to say where the
        file came from - its acquisition record and its hash; None to send
        neither.
    :param record: Told of each file taken, uploaded, set aside or gone, and
        written about once a second by the loop; None for a record of its own,
        kept in memory.
    """

    def __init__(
        self,
        settings,
        url: str,
        credentials,
        logger=None,
        shutdown_event=None,
        timezone: str | None = None,
        instrument: str | None = None,
        status_follower=None,
        provenance=None,
        record: UploadRecord | None = None,
    ):
        self.settings = settings
        self.url = url
        self.credentials = credentials
        self.logger = logger or logging.getLogger(__name__)
        self.shutdown_event = shutdown_event or Event()
        self.timezone = timezone
        self.instrument = instrument
        self.status_follower = status_follower
        self.provenance = provenance
        self.record = record if record is not None else UploadRecord(logger=self.logger)
        #: Complete files waiting to have been left alone for long enough.
        self.jobs = Queue()
        # Files handed to the workers. Daemon threads rather than an executor:
        # an executor's threads are joined when the interpreter exits, so an
        # upload stuck on a server that never answers would hold a stopping
        # process open for as long as the request's timeout.
        self._uploads = Queue()
        self._workers: list[Task] = []
        self._lock = Lock()
        # The files a worker has begun, and those of them that are between
        # two attempts rather than in one.
        self._in_flight: set[str] = set()
        self._retrying: set[str] = set()
        # Files the loop could not look at when their turn came, so that the log
        # says so once for each and not once a second. The loop's own.
        self._unreadable: set[str] = set()
        # For each waiting file, the times it had when last looked at and when
        # a look first found it with those. The loop's own.
        self._looks: dict[str, tuple[tuple[int, int], float]] = {}
        # Set once finish() has begun: no file is taken after that, so every
        # file is either handed to a worker ahead of the workers' release or
        # named in the log as not uploaded - never left in a queue nobody reads.
        self._finishing = False
        # Set when finish() begins, with or without a deadline: a file waiting
        # for a server that cannot be reached stops waiting then, as its wait
        # has no end of its own and would hold the stop for the whole outage.
        self._stopping = Event()
        # Set when the wait for the workers ran out: uploads waiting for a
        # retry or for a free worker are abandoned.
        self._abort = Event()

    def start(self) -> None:
        """Start the upload workers."""
        # Created and started under the lock finish() takes, so that it never
        # finds a worker that exists and has not been started.
        with self._lock:
            if self._workers or self._finishing:
                return
            self._workers = [
                Task(self._work, f"file-agent-upload-{number}")
                for number in range(1, UPLOAD_WORKERS + 1)
            ]
            for worker in self._workers:
                worker.start()

    def enqueue(self, fname: str) -> None:
        """Take a complete file, to upload once it has been left alone.

        :param fname: File path
        :type fname: str
        """
        # Noted here too, not only where the file was found: a file handed
        # straight to the uploader is one it has to finish with all the same.
        self.record.add_pending(fname)
        self._put(self.jobs, fname)

    def _put(self, queue: Queue, fname: str) -> None:
        """Queue a file, unless the uploader is past taking any."""
        with self._lock:
            finishing = self._finishing
            if not finishing:
                queue.put(fname)
        if finishing:
            self.not_uploaded(fname)

    def seconds_since_last_touched(self, fname: str) -> float:
        """Count the seconds since the file was last read or written.

        Both times are looked at, because a write does not move the time of
        the last access. A file that grows while its writer holds it open in
        a way that lets it be renamed passes the watcher's test between two
        writes, and the time of the last write is then all that says it is
        not complete.

        The clock that stamped the file need not be this machine's: a copy
        keeps the time its original was written, and a file server stamps
        with its own. A time ahead of this clock would hold the file until
        the clock has passed it, which can be days, so a file whose times
        have not moved since an earlier look has also been left alone for at
        least as long as that.

        :param fname: Path of the file
        :type fname: str
        :return: Seconds since the later of the two, or since the first look
            that found both as they are now, whichever is longer
        :rtype: float
        """
        stat = os.stat(fname)
        times = (stat.st_atime_ns, stat.st_mtime_ns)
        now = time.monotonic()
        seen, since = self._looks.get(fname, (None, now))
        if seen != times:
            since = now
        self._looks[fname] = (times, since)
        return max(time.time() - max(stat.st_atime, stat.st_mtime), now - since)

    def run_until_complete(self):
        """
        Main loop that continuously checks for jobs to process and uploads files if necessary.

        This method runs in a loop until the `shutdown_event` is set. It periodically checks
        for new jobs from the `jobs` queue and processes them. If a job is found, it checks the
        time since it was last touched and decides whether to requeue the job or upload the file.
        The loop handles several exceptions to ensure smooth operation and logs critical errors.

        Exceptions Handled:
            - Empty: Raised when the `jobs` queue is empty.
            - FileNotFoundError: Raised when the file is gone by the time its turn comes.
            - OSError: Raised when the file cannot be looked at just now.
            - KeyboardInterrupt: Raised when the process is interrupted by the user.
            - Exception: Catches all other exceptions and logs them as critical errors.

        The method ensures that the `shutdown_event` is set when exiting, either normally or due
        to an exception.
        """
        try:
            self._poll()
        except KeyboardInterrupt:
            self.logger.info("Shutdown requested by user.")
        except Exception:
            self.logger.exception("Unexpected error in the upload loop")
        finally:
            self.shutdown_event.set()

    def _poll(self) -> None:
        """Hand each waiting file to the workers once it has been left alone.

        The loop of ``run_until_complete``, in a function of its own so that
        the handlers there are a frame away from it. CPython 3.12 acts on a
        pending interrupt at a loop's backward jump only once it has jumped,
        and looks for the handler at the instruction before the jump's
        target (python/cpython#108214). For a loop that opens a ``try``
        block that instruction is outside the block, so an interrupt taken
        on a ``continue`` is not seen by a handler written around the loop
        in the same function. One that leaves this function reaches the
        caller's handlers as any exception does.

        The issue is not being fixed in 3.12. Python 3.13 looks before it
        jumps, which mends the ``continue``, but leaves such a loop's own
        jump back from the end of its body outside the block, and an
        interrupt taken there is lost the same way. 3.14 mends both of
        these, though not every jump that looks for signals, so no later
        Python is simply the way out: see
        ``tests/test_interrupt_handlers.py`` before the agent moves to one.

        An interrupt that was counted while the agent runs on the main
        thread (``_threads.Interrupts``) is raised here, once every time
        round: after the wait and before the look at the queue, with the
        lock of neither in hand.
        """
        while not self.shutdown_event.wait(POLL_INTERVAL):
            interrupts.raise_pending()
            # What changed since the last time round, so that a crash loses at
            # most a second of the record.
            self.record.flush()
            fname = None
            try:
                fname = self.jobs.get_nowait()
                self.logger.debug(fname)
                try:
                    untouched = self.seconds_since_last_touched(fname)
                except FileNotFoundError as e:
                    # Deleted or renamed since it appeared, which acquisition
                    # software does as a matter of course. One file less to
                    # upload, not a reason to stop uploading the others.
                    self._unreadable.discard(fname)
                    self._looks.pop(fname, None)
                    self.record.discard(fname)
                    self.logger.warning(
                        f"{os.path.basename(fname)}: not uploaded, as it was "
                        f"gone when its turn came ({e}). A file renamed to a "
                        "name the agent watches for is uploaded under that "
                        "name."
                    )
                    continue
                except OSError as e:
                    # Still there, for all this says: a folder on a network
                    # that dropped out for a moment, a file something has
                    # locked. It waits its turn again, as a file not yet
                    # left alone does, and the log says so once.
                    if fname not in self._unreadable:
                        self._unreadable.add(fname)
                        self.logger.warning(
                            f"{os.path.basename(fname)}: could not be looked "
                            f"at just now ({e}). It stays in the queue and "
                            "is uploaded once it can be."
                        )
                    self._put(self.jobs, fname)
                    continue
                self._unreadable.discard(fname)
                if untouched < self.settings.timeout:
                    self._put(self.jobs, fname)
                    self.logger.debug(f"Put {fname} back to queue")
                    continue
                # Hand the file to the upload workers
                self._looks.pop(fname, None)
                self._put(self._uploads, fname)
            except Empty:
                continue

    def finish(self, timeout: float | None = None) -> bool:
        """Let the uploads already handed to the workers end, then stop them.

        Files still waiting to have been left alone are not uploaded, and
        neither is a file waiting for a server that cannot be reached: that
        wait ends at once, as it would otherwise last as long as the outage.
        When ``timeout`` runs out first, the uploads waiting for a retry or for a
        free worker are abandoned too; one a worker is in the middle of is left
        to its thread, which does not keep the process from exiting.

        :param timeout: Seconds to wait; None to wait until they have ended
        :type timeout: float | None
        :return: Whether every upload handed to a worker ended in that time
        :rtype: bool
        """
        with self._lock:
            first, self._finishing = not self._finishing, True
            # Not the worker this is called from, if it is one: a Repair that
            # stops the agent on a refused upload is on a worker's thread, and
            # that thread cannot wait for its own end.
            workers = [w for w in self._workers if not w.is_current]
        self._stopping.set()
        if first:
            self._release_workers()
        deadline = None if timeout is None else time.monotonic() + timeout
        for worker in workers:
            worker.wait(
                None if deadline is None else max(0.0, deadline - time.monotonic())
            )
        done = all(worker.ended for worker in workers)
        if not done:
            with self._lock:
                # Not the ones between two attempts: the abort ends their
                # wait, and each says for itself that it was not uploaded.
                uploading = sorted(self._in_flight - self._retrying)
            self._abort.set()
            for fname in uploading:
                self.logger.warning(
                    f"{os.path.basename(fname)}: its upload had not ended when "
                    "the agent stopped. Whether it arrived shows in Raw files "
                    "on the server."
                )
        # Whatever never reached a worker.
        for waiting in (self._uploads, self.jobs):
            while True:
                try:
                    fname = waiting.get_nowait()
                except Empty:
                    break
                if fname is not None:
                    self.not_uploaded(fname)
        # Emptying the queue took with it the release of every worker that had
        # not picked its own up yet: one still in an upload when the wait ran
        # out, or the one this was called from. Each gets it again, or it
        # would wait for it for ever once its upload is over.
        self._release_workers()
        return done

    def _release_workers(self) -> None:
        """Tell each worker still running to end once nothing is left to upload."""
        for worker in self._workers:
            if not worker.ended:
                self._uploads.put(None)

    def not_uploaded(self, fname: str) -> None:
        """Say that a file was left behind because the agent stopped.

        :param fname: File path
        :type fname: str
        """
        if self.record.kept:
            # Still in the record's pending list, which the next start queues.
            self.logger.warning(
                f"{os.path.basename(fname)}: not uploaded, as the agent is "
                "stopping. It stays in the watched folder, and the agent "
                "uploads it when it starts again."
            )
            return
        self.logger.warning(
            f"{os.path.basename(fname)}: not uploaded, as the agent is stopping. "
            "It stays in the watched folder; to upload it, move it out of the "
            "folder and back in once the agent runs again."
        )

    def _work(self) -> None:
        """Upload the files handed over, one after another, until released."""
        while True:
            fname = self._uploads.get()
            if fname is None:
                return
            if self._abort.is_set():
                self.not_uploaded(fname)
                continue
            with self._lock:
                self._in_flight.add(fname)
            try:
                self.process_file_upload(fname)
            except Exception:
                # Nothing collects what a worker raises, so say it here.
                self.logger.exception(
                    f"Unexpected error uploading {os.path.basename(fname)}"
                )
            finally:
                with self._lock:
                    self._in_flight.discard(fname)

    def _wait_to_retry(self, filepath: str, delay: float, outage: bool) -> bool:
        """Wait out the time between two attempts at a file.

        A wait for a server that cannot be reached ends as soon as a stop
        begins: it has no end of its own, so letting it run would hold the
        stop for as long as the outage lasts. A wait between counted
        attempts ends only when the stop gives up on its uploads, so a stop
        without a deadline lets those attempts run to their end.

        :param filepath: Full path to the file being retried
        :type filepath: str
        :param delay: Seconds to wait
        :type delay: float
        :param outage: Whether the server could not be reached
        :type outage: bool
        :return: Whether the wait was cut short because the agent is stopping
        :rtype: bool
        """
        # A stop that gives up on its uploads has begun first, so the stop's
        # own event covers it too.
        stop = self._stopping if outage else self._abort
        with self._lock:
            self._retrying.add(filepath)
        try:
            return stop.wait(delay)
        finally:
            with self._lock:
                self._retrying.discard(filepath)

    def get_upload_filename(self, filepath: str) -> str | None:
        """Compute the upload filename by applying configured prefix and/or suffix.

        Returns the modified filename if prefix or suffix is configured,
        otherwise returns None (indicating the original filename should be used).

        :param filepath: Full path to the file
        :type filepath: str
        :return: Modified filename or None
        :rtype: str | None
        """
        prefix = self.settings.filename_prefix or ""
        suffix = self.settings.filename_suffix or ""
        if not prefix and not suffix:
            return None
        for label, value in (("filename_prefix", prefix), ("filename_suffix", suffix)):
            if any(sep in value for sep in ("/", "\\", os.sep) if sep) or ".." in value:
                raise ValueError(f"{label} contains invalid characters: {value!r}")
        basename = os.path.basename(filepath)
        stem, ext = os.path.splitext(basename)
        return f"{prefix}{stem}{suffix}{ext}"

    def process_file_upload(self, filepath: str, max_retries: int = 10) -> None:
        """Process file upload

        :param filepath: Full path to the file to be uploaded
        :type filepath: str
        """
        try:
            self._upload_or_set_aside(filepath, max_retries)
        finally:
            # What was kept for the attempts - the file's hash above all -
            # was kept for this upload and no longer.
            if self.provenance is not None:
                self.provenance.forget(filepath)

    def _upload_or_set_aside(self, filepath: str, max_retries: int) -> None:
        """Upload a file, trying again while that can help; set it aside when
        it cannot be uploaded.

        A server that cannot be reached (:func:`_is_outage`) is tried again
        for as long as it takes, with a wait that grows to
        ``MAX_RETRY_DELAY``, and those attempts are not counted. A refusal
        sets the file aside at once. Any other failure is tried again until
        ``max_retries`` attempts have failed so.

        :param filepath: Full path to the file to be uploaded
        :type filepath: str
        :param max_retries: How many attempts that fail for a reason other
            than an outage to make
        :type max_retries: int
        """
        name = os.path.basename(filepath)
        attempt = 0
        counted = 0
        # Outage failures in a row, which set the wait; and when the file
        # began to wait for the server, None while it has not.
        outages = 0
        waiting_since = None
        sent = None
        while True:
            attempt += 1
            token_used = self.credentials.current_access_token()
            # The file as this attempt sends it, which is what the record
            # keeps: one written again during the upload is sent again.
            try:
                sent = os.stat(filepath)
            except OSError:
                sent = None
            try:
                self.upload_sample_file(filepath)
            except ValueError as ve:
                self.logger.error(f"File upload failed: {ve}")
                break  # do not retry on validation errors
            except (PermissionDeniedError, NotFoundError, ValidationError) as e:
                # Ahead of AuthenticationError, which a PermissionDeniedError
                # is too: its token was accepted, so the credential is fine.
                self.logger.error(
                    f"File upload failed for file {name}: {e} {_rejection_guidance(e)}"
                )
                break  # a refused upload cannot heal by waiting
            except AuthenticationError as e:
                if self.credentials.offer_repair(token_used, str(e)):
                    counted += 1
                    if counted < max_retries:
                        continue  # fresh credential in hand - try this file again
                    break
                self.logger.error(
                    f"File upload failed for file {name}: {e} "
                    "Retrying will not help - the server rejected this machine's "
                    "credential. It may have been revoked, or have expired while "
                    "the agent was offline. "
                    f"{self.credentials.repair.advice_on_upload}"
                )
                break  # a rejected token stays rejected until the machine re-pairs
            except Exception as e:
                if _is_outage(e):
                    # The server cannot be reached: wait for it, however long
                    # it takes. Said once for the file, not at every attempt,
                    # so that an outage of hours does not bury the log.
                    outages += 1
                    delay = _outage_delay(outages)
                    if waiting_since is None:
                        waiting_since = time.monotonic()
                        self.logger.warning(
                            f"{name}: the server cannot be reached ({e}). The "
                            "agent keeps trying, at most "
                            f"{_minutes(MAX_RETRY_DELAY)} apart, until the "
                            "upload gets through."
                        )
                    else:
                        self.logger.debug(
                            f"{name}: attempt {attempt} failed: {e}. Next in "
                            f"{delay:g} s."
                        )
                else:
                    # Any other failure - a server error on this file, a
                    # request that failed for a reason nobody foresaw - is
                    # tried a few times, then the file is set aside.
                    # INFO per attempt: the give-up below logs at ERROR.
                    outages = 0
                    counted += 1
                    self.logger.info(
                        f"Upload attempt {counted}/{max_retries} for file "
                        f"{name} failed: {e}"
                    )
                    if counted >= max_retries:
                        break
                    delay = RETRY_DELAY
                    self.logger.info(f"Retrying upload in {delay} seconds...")
                if self._wait_to_retry(filepath, delay, outage=outages > 0):
                    self.not_uploaded(filepath)
                    return
                continue
            if waiting_since is not None:
                self.logger.info(
                    f"{name}: got through to the server after "
                    f"{_minutes(time.monotonic() - waiting_since)} and "
                    f"{attempt} attempts."
                )
            self.record.uploaded(filepath, sent)
            return
        # Out of attempts, or refused outright: set the file aside where the
        # operator can find it, and say how to make it try again.
        try:
            failed_dir = mkdir(self._failed_dir(filepath))
            shutil.copyfile(filepath, os.path.join(failed_dir, name))
            self._keep_sidecar(filepath, failed_dir)
        except OSError as e:
            # The file can disappear mid-retry (an operator tidying up, an
            # instrument rewriting it). Nothing left to preserve, and this runs in
            # a worker thread, so say it and stop.
            self.logger.error(f"Gave up on {name}, and could not keep a copy: {e}")
            self.record.discard(filepath)
            return
        # Not tried again at the next start: the copy is where the operator
        # puts it back from once the cause is fixed.
        self.record.set_aside(filepath, sent)
        self.logger.error(
            f"Gave up on {name} after {attempt} "
            f"attempt{'s' if attempt != 1 else ''}. A copy is in {failed_dir} - "
            "once the cause is fixed, put it back in the watched folder to "
            "upload it."
        )

    def _failed_dir(self, filepath: str) -> str:
        """The folder a file is set aside in.

        The file's own subfolder of the watched folder, under
        ``FAILED_UPLOADS_DIR``, so that two files of one name in different
        subfolders do not overwrite each other. A file that is not in the
        watched folder, which only a program calling :meth:`enqueue` itself
        can hand over, has no such subfolder and goes straight in.

        :param filepath: Full path of the file being set aside
        :type filepath: str
        :return: The folder's path; it may not exist yet
        :rtype: str
        """
        failed_dir = os.path.join(self.settings.source, FAILED_UPLOADS_DIR)
        try:
            subfolder = os.path.relpath(os.path.dirname(filepath), self.settings.source)
        except ValueError:
            # On another drive.
            return failed_dir
        if subfolder == os.curdir or subfolder.split(os.sep)[0] == os.pardir:
            return failed_dir
        return os.path.join(failed_dir, subfolder)

    def _keep_sidecar(self, filepath: str, failed_dir: str) -> None:
        """Set a file's acquisition record aside with it, if it has one.

        So that the file put back in the watched folder is uploaded with its
        record, when the record comes back with it. A record that cannot be
        copied does not keep the file from being set aside.

        :param filepath: Full path of the file being set aside
        :type filepath: str
        :param failed_dir: The folder its copy is in
        :type failed_dir: str
        """
        sidecar = sidecar_path(filepath)
        try:
            shutil.copyfile(
                sidecar, os.path.join(failed_dir, os.path.basename(sidecar))
            )
        except FileNotFoundError:
            # No record beside the file, which is the ordinary case.
            pass
        except OSError as e:
            self.logger.warning(
                f"Could not keep the acquisition record of "
                f"{os.path.basename(filepath)} with its copy: {e}"
            )

    def upload_sample_file(self, filepath: str) -> None:
        """Upload the acquired file to Mascope server using Mascope API

        Uploads with the resumable TUS protocol (chunked, no size limit).
        There is no fallback to the legacy single-request endpoint: every
        supported server accepts agent TUS uploads, so a refusal here is a real
        failure - a rejected credential above all - and must be reported as one
        rather than retried against a capped endpoint.

        :param filepath: Full path to the file to be uploaded
        :type filepath: str
        :raises Exception: Raises an exception if the request fails (status code != 200)
        """
        # Validate file extension before upload request
        file_ext = os.path.splitext(filepath)[1].lower()
        mask_ext = os.path.splitext(self.settings.mask)[1].lower()
        if file_ext != mask_ext:
            raise ValueError(f"{file_ext} is not an allowed file extension!")

        self.logger.debug(f"Making an upload request to {self.url} for file {filepath}")
        upload_filename = self.get_upload_filename(filepath)
        if upload_filename:
            self.logger.info(
                f"Uploading file {os.path.basename(filepath)} as {upload_filename}"
            )

        record, sha256 = None, None
        if self.provenance is not None:
            record, sha256 = self.provenance.for_upload(filepath)
        try:
            self._send(filepath, upload_filename, record, sha256)
        except ValidationError as refused:
            if record is None:
                raise
            # The record must not cost the file its upload, and it is large
            # for a request header: a proxy in front of the server can refuse
            # the request for it. Whatever else was refused is refused again.
            #
            # Not every refusal comes here. A 409 is no ValidationError to the
            # SDK, so a server that will not have an upload at all, record or
            # no record, can say so with one and is not sent the file anyway.
            self.logger.warning(
                f"{os.path.basename(filepath)}: refused with its acquisition "
                f"record ({refused}). Uploading it without the record."
            )
            record = None
            self._send(filepath, upload_filename, None, sha256)
        self.logger.info(f"File upload of file {os.path.basename(filepath)} succeeded!")
        if record is not None:
            self.logger.info(
                f"{os.path.basename(filepath)}: its acquisition record went with it."
            )
        if self.status_follower is not None:
            # By the name it had here, which the server keeps as its
            # source_filename whatever name it was uploaded under.
            self.status_follower.follow(os.path.basename(filepath))

    def _send(
        self,
        filepath: str,
        upload_filename: str | None,
        record: bytes | None,
        sha256: str | None,
    ) -> None:
        """Make one upload of a file, with what goes with it.

        :param filepath: Full path to the file to be uploaded
        :type filepath: str
        :param upload_filename: The name to upload it under; None for its own
        :type upload_filename: str | None
        :param record: The document of its acquisition record; None for none
        :type record: bytes | None
        :param sha256: Its SHA-256; None to send none
        :type sha256: str | None
        """
        with_it = {}
        if record is not None:
            with_it["acquisition"] = record
        if sha256 is not None:
            with_it["sha256"] = sha256
        # Raises a typed mascope_sdk exception carrying the specific cause
        # (rejected token, timeout, connection error, server error message).
        api_post_file_tus(
            url=self.url,
            # The live token, not the one the agent was started with: renewal
            # rotates it and the server reaps the superseded ones, so a stale copy
            # here would 401 non-retryably while the agent holds a valid credential.
            access_token=self.credentials.current_access_token(),
            filepath=filepath,
            upload_filename=upload_filename,
            timezone=self.timezone,
            instrument=self.instrument,
            **with_it,
        )
