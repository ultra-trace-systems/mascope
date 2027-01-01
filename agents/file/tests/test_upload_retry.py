"""Unit tests for the upload retry policy in FileUploader.process_file_upload.

Hermetic: the upload call is monkeypatched, or the requests under it; no
waiting between attempts, no network.
"""

import threading
import time

import pytest
import requests

from mascope_file_agent import uploader
from mascope_file_agent.credentials import Credentials
from mascope_file_agent.uploader import FileUploader
from mascope_sdk.exceptions import (
    AuthenticationError,
    MascopeAPIError,
    MascopeConnectionError,
    MascopeTimeoutError,
    NotFoundError,
    ServerError,
    ValidationError,
)


URL = "https://mascope.example.com"


class StubLogger:
    def __init__(self):
        self.lines = []

    def _say(self, level, message):
        self.lines.append((level, message))

    def error(self, message):
        self._say("error", message)

    def warning(self, message):
        self._say("warning", message)

    def info(self, message):
        self._say("info", message)

    def debug(self, message):
        self._say("debug", message)

    @property
    def errors(self):
        return self.said("error")

    def said(self, level):
        return [message for lvl, message in self.lines if lvl == level]


@pytest.fixture
def file_uploader(monkeypatch, make_settings):
    """An uploader watching the test's folder, with no wait between attempts."""
    monkeypatch.setattr(uploader, "RETRY_DELAY", 0)
    settings = make_settings()
    logger = StubLogger()
    credentials = Credentials(URL, settings.access_token, logger)
    return FileUploader(settings, URL, credentials, logger=logger)


def _failing_upload(monkeypatch, file_uploader, exception):
    calls = []

    def fail(filepath):
        calls.append(filepath)
        raise exception

    monkeypatch.setattr(file_uploader, "upload_sample_file", fail)
    return calls


def _upload_failing_with(monkeypatch, file_uploader, *errors):
    """Make the upload raise each of ``errors`` in turn, then succeed."""
    calls = []
    pending = list(errors)

    def upload(filepath):
        calls.append(filepath)
        if pending:
            raise pending.pop(0)

    monkeypatch.setattr(file_uploader, "upload_sample_file", upload)
    return calls


def _recorded_waits(monkeypatch, file_uploader):
    """Record the wait asked for before each retry, and wait for none."""
    waits = []

    def wait(filepath, delay, outage):
        waits.append(delay)
        return False

    monkeypatch.setattr(file_uploader, "_wait_to_retry", wait)
    return waits


#: Failures that say the server cannot be reached just now, each waited for
#: however long it lasts.
OUTAGES = [
    MascopeConnectionError("Could not connect to the server."),
    MascopeTimeoutError("The upload request timed out."),
    *(
        MascopeAPIError(f"status {status}", status_code=status)
        for status in (408, 425, 429)
    ),
    *(
        ServerError(f"status {status}", status_code=status)
        for status in (502, 503, 504, 507)
    ),
    # A CDN or tunnel in front of the server, whose host is down.
    *(
        ServerError(f"status {status}", status_code=status)
        for status in (520, 521, 522, 523, 524, 530)
    ),
]


@pytest.mark.parametrize(
    "exception, expected_guidance",
    [
        (
            NotFoundError("Not found.", status_code=404, url="http://x/api/upload"),
            "not the Mascope API",
        ),
        (ValidationError("Invalid.", status_code=422), "cannot succeed"),
        (AuthenticationError("Rejected.", status_code=401), "Retrying will not help"),
    ],
)
def test_no_retry_on_client_errors(
    file_uploader, monkeypatch, tmp_path, exception, expected_guidance
):
    calls = _failing_upload(monkeypatch, file_uploader, exception)
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert len(calls) == 1  # failed fast, no retries
    assert (tmp_path / "failed_uploads" / "x.raw").exists()
    assert any(expected_guidance in e for e in file_uploader.logger.errors)


@pytest.mark.parametrize(
    "outage",
    OUTAGES,
    ids=lambda e: type(e).__name__ + str(getattr(e, "status_code", "") or ""),
)
def test_an_outage_is_waited_for_beyond_the_counted_attempts(
    file_uploader, monkeypatch, tmp_path, outage
):
    """A server out of reach for longer than the counted attempts last does
    not cost the file its upload: it goes once the server answers again, and
    no person has to put a copy back from failed_uploads."""
    calls = _upload_failing_with(monkeypatch, file_uploader, *[outage] * 25)
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample), max_retries=10)

    assert len(calls) == 26
    assert not (tmp_path / "failed_uploads").exists()
    assert file_uploader.logger.errors == []
    # Once when it began to wait, once when it got through: not at every
    # attempt, so that an outage of hours does not bury the log.
    (waiting,) = file_uploader.logger.said("warning")
    assert waiting.startswith("x.raw: the server cannot be reached")
    assert "keeps trying" in waiting
    (through,) = [
        line for line in file_uploader.logger.said("info") if "got through" in line
    ]
    assert through.startswith("x.raw: got through to the server after")
    assert through.endswith("and 26 attempts.")
    assert not any(
        "Upload attempt" in line for line in file_uploader.logger.said("info")
    )


def test_the_wait_for_an_unreachable_server_doubles_up_to_its_cap(
    file_uploader, monkeypatch, tmp_path
):
    monkeypatch.setattr(uploader, "RETRY_DELAY", 30)
    waits = _recorded_waits(monkeypatch, file_uploader)
    _upload_failing_with(
        monkeypatch, file_uploader, *[MascopeConnectionError("refused")] * 8
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert waits == [30, 60, 120, 240, 300, 300, 300, 300]
    assert uploader.MAX_RETRY_DELAY == 300


def test_other_failures_are_tried_a_counted_number_of_times(
    file_uploader, monkeypatch, tmp_path
):
    """A 500 can be the server failing on this one file, and an error nobody
    foresaw is no sign the server is away: neither is waited out for ever."""
    for error in (ServerError("broke", status_code=500), RuntimeError("odd")):
        calls = _failing_upload(monkeypatch, file_uploader, error)
        sample = tmp_path / f"{type(error).__name__}.raw"
        sample.write_text("data")

        file_uploader.process_file_upload(str(sample), max_retries=3)

        assert len(calls) == 3
        assert (tmp_path / "failed_uploads" / sample.name).exists()
    gave_up = [line for line in file_uploader.logger.errors if "Gave up" in line]
    assert len(gave_up) == 2
    assert "after 3 attempts" in gave_up[0]


def test_an_outage_neither_counts_nor_keeps_its_wait_across_other_failures(
    file_uploader, monkeypatch, tmp_path
):
    """Only the other failures count towards the attempts, and each starts
    the wait for the server from its shortest again."""
    monkeypatch.setattr(uploader, "RETRY_DELAY", 30)
    waits = _recorded_waits(monkeypatch, file_uploader)
    refused = MascopeConnectionError("refused")
    broke = ServerError("broke", status_code=500)
    calls = _upload_failing_with(
        monkeypatch, file_uploader, refused, refused, broke, refused, refused, broke
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample), max_retries=3)

    assert len(calls) == 7
    assert waits == [30, 60, 30, 30, 60, 30]
    assert not (tmp_path / "failed_uploads").exists()
    # Said once for the file, though it waited for the server twice.
    assert len(file_uploader.logger.said("warning")) == 1


def test_the_counted_attempts_end_without_a_last_wait(
    file_uploader, monkeypatch, tmp_path
):
    waits = _recorded_waits(monkeypatch, file_uploader)
    _failing_upload(monkeypatch, file_uploader, ServerError("broke", status_code=500))
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample), max_retries=3)

    assert len(waits) == 2


def test_a_refusal_after_an_outage_sets_the_file_aside_at_once(
    file_uploader, monkeypatch, tmp_path
):
    refused = MascopeConnectionError("refused")
    calls = _upload_failing_with(
        monkeypatch,
        file_uploader,
        *[refused] * 12,
        ValidationError("Invalid.", status_code=422),
        *[refused] * 5,
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert len(calls) == 13
    assert (tmp_path / "failed_uploads" / "x.raw").exists()
    assert not any("got through" in line for line in file_uploader.logger.said("info"))


def test_a_file_that_got_through_at_once_says_nothing_of_waiting(
    file_uploader, monkeypatch, tmp_path
):
    _upload_failing_with(monkeypatch, file_uploader)
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert file_uploader.logger.said("warning") == []
    assert not any("got through" in line for line in file_uploader.logger.said("info"))


def test_a_stop_ends_the_wait_for_an_unreachable_server_at_once(
    file_uploader, monkeypatch, tmp_path
):
    """However long the outage, a stop does not wait for it."""
    monkeypatch.setattr(uploader, "RETRY_DELAY", 3600)
    calls = _failing_upload(
        monkeypatch, file_uploader, MascopeConnectionError("refused")
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")
    worker = threading.Thread(
        target=file_uploader.process_file_upload, args=(str(sample),), daemon=True
    )
    worker.start()
    deadline = time.monotonic() + 10
    while not file_uploader._retrying and time.monotonic() < deadline:
        time.sleep(0.01)
    assert file_uploader._retrying

    # Its wait has no end of its own: a stop ends it when it begins, with or
    # without a deadline, not only when a deadline runs out.
    file_uploader._stopping.set()
    worker.join(5)

    assert not worker.is_alive()
    assert len(calls) == 1
    assert not (tmp_path / "failed_uploads").exists()
    assert any(
        "not uploaded, as the agent is stopping" in line
        for line in file_uploader.logger.said("warning")
    )


def test_a_repaired_credential_still_refused_is_tried_a_counted_number_of_times(
    file_uploader, monkeypatch, tmp_path
):
    """A pairing that hands over a credential the server refuses as well is
    not tried for ever."""
    monkeypatch.setattr(
        file_uploader.credentials, "offer_repair", lambda token, why: True
    )
    calls = _failing_upload(
        monkeypatch,
        file_uploader,
        AuthenticationError("Rejected.", status_code=401),
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample), max_retries=3)

    assert len(calls) == 3
    assert (tmp_path / "failed_uploads" / "x.raw").exists()


def test_a_403_is_a_refusal_and_not_a_dead_credential(
    file_uploader, monkeypatch, tmp_path
):
    """Through the SDK's own upload: the server accepts the credential and
    refuses the upload. Pairing again is not offered, the file is not tried
    again, and the log says which role is missing.

    The host has "instrument" in its name, which must not turn the guidance
    into the one on how files are named."""
    file_uploader.url = "https://instruments.example.com"
    offers = []
    monkeypatch.setattr(
        file_uploader.credentials,
        "offer_repair",
        lambda token, why: offers.append(why) or True,
    )
    requests_made = []

    def server(self, method, url, **kwargs):
        requests_made.append(method.upper())
        answer = requests.Response()
        answer.url = url
        answer.status_code = 403
        answer._content = b'{"error": "Access denied. You do not have permission."}'
        return answer

    monkeypatch.setattr(requests.sessions.Session, "request", server)
    sample = tmp_path / "x.raw"
    sample.write_bytes(b"raw-bytes")

    file_uploader.process_file_upload(str(sample))

    assert requests_made == ["POST"]
    assert offers == []
    assert (tmp_path / "failed_uploads" / "x.raw").exists()
    refused, gave_up = file_uploader.logger.errors
    assert "You do not have permission." in refused
    assert "lacks the editor role" in refused
    assert "revoked" not in refused
    assert "filename_prefix" not in refused
    assert "after 1 attempt." in gave_up


def test_a_server_that_refuses_connections_for_a_while_gets_the_file(
    file_uploader, monkeypatch, tmp_path
):
    """Through the SDK's own upload: the connections it opens are refused for
    longer than the counted attempts would last, then the server accepts."""
    sample = tmp_path / "x.raw"
    sample.write_bytes(b"raw-bytes")
    requests_made = []

    def server(self, method, url, **kwargs):
        requests_made.append((method.upper(), url))
        if len(requests_made) <= 15:
            raise requests.exceptions.ConnectionError("Connection refused")
        answer = requests.Response()
        answer.url = url
        if method.upper() == "POST":
            answer.status_code = 201
            answer.headers["Location"] = f"{url}abc123"
        else:
            answer.status_code = 204
        return answer

    monkeypatch.setattr(requests.sessions.Session, "request", server)

    file_uploader.process_file_upload(str(sample))

    assert [method for method, _ in requests_made[15:]] == ["POST", "PATCH"]
    assert requests_made[-1][1] == f"{URL}/api/sample/files/upload/tus/abc123"
    assert not (tmp_path / "failed_uploads").exists()
    assert file_uploader.logger.errors == []


def test_unknown_instrument_explains_the_filename_rule(
    file_uploader, monkeypatch, tmp_path
):
    """The commonest permanent rejection must name the fix, not just the fault.

    A file the acquisition software named without the instrument is refused
    forever; the operator can fix it at the source or with filename_prefix,
    and neither is guessable from "Invalid value".
    """
    calls = _failing_upload(
        monkeypatch,
        file_uploader,
        ValidationError(
            "Invalid value. Failed to get instrument type for instrument x.",
            status_code=400,
        ),
    )
    sample = tmp_path / "x_run.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert len(calls) == 1
    guidance = " ".join(file_uploader.logger.errors)
    assert "filename_prefix" in guidance
    assert "first underscore" in guidance


def test_the_give_up_line_says_where_the_file_went(
    file_uploader, monkeypatch, tmp_path
):
    """Operators need to find the file and know how to make it try again."""
    _failing_upload(
        monkeypatch, file_uploader, ValidationError("Invalid.", status_code=400)
    )
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    tail = " ".join(file_uploader.logger.errors)
    assert "failed_uploads" in tail
    assert "1 attempt." in tail  # not "1 attempts"
    assert "watched folder" in tail


def test_a_vanished_file_does_not_raise_in_the_worker(
    file_uploader, monkeypatch, tmp_path
):
    """A file deleted mid-retry must not throw where nobody sees it.

    process_file_upload runs on a worker thread, where nobody is waiting for
    what it raises, so the copy that preserves a failed file has to fail
    loudly in the log instead of silently ending the upload.
    """
    _failing_upload(
        monkeypatch, file_uploader, ValidationError("Invalid.", status_code=400)
    )
    missing = tmp_path / "gone.raw"

    file_uploader.process_file_upload(str(missing))

    assert any("could not keep a copy" in e for e in file_uploader.logger.errors)


def test_the_wait_between_attempts_is_the_one_asked_for(
    file_uploader, monkeypatch, tmp_path
):
    """Through the uploader's own wait, which a stop cuts short."""
    monkeypatch.setattr(uploader, "RETRY_DELAY", 30)
    waited = []

    class Abort:
        def wait(self, timeout):
            waited.append(timeout)
            return False

        def is_set(self):
            return False

    monkeypatch.setattr(file_uploader, "_stopping", Abort())
    refused = MascopeConnectionError("refused")
    _upload_failing_with(monkeypatch, file_uploader, refused, refused, refused)
    sample = tmp_path / "x.raw"
    sample.write_text("data")

    file_uploader.process_file_upload(str(sample))

    assert waited == [30, 60, 120]
