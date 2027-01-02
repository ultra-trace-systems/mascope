"""Exception types and helpers for file-conversion failures."""


def describe_exception(e: BaseException) -> str:
    """
    Human-readable one-liner for an exception destined for a user notification.

    The bare message of common builtin exceptions is cryptic on its own - a
    ``KeyError('Configuration File')`` renders as just ``'Configuration File'``
    - so the exception class name is prefixed unless the message already reads
    as a sentence.

    :param e: The exception to describe.
    :return: A one-line description safe to show in a notification.
    :rtype: str
    """
    message = str(e).strip()
    if not message:
        return type(e).__name__
    if (
        isinstance(e, (KeyError, IndexError, TypeError, AttributeError))
        or " " not in message
    ):
        return f"{type(e).__name__}: {message}"
    return message


#: The file recorded nothing at all - the run was aborted before its first
#: scan, or the acquisition software wrote the file and never filled it.
EMPTY_ACQUISITION_MESSAGE = (
    "The file contains no scans; the acquisition is empty or was aborted."
)

#: The acquisition software created the file and the acquisition ended before
#: the file's index was written. Whatever scans were recorded before that
#: cannot be reached, so the message does not claim there were none.
UNFINISHED_ACQUISITION_MESSAGE = (
    "The acquisition was never finished: the file has no index of its scans, "
    "so nothing in it can be read."
)

#: Exactly one scan: there is a spectrum but no second one to measure the
#: spacing against, so neither an interval nor a length can be derived.
SINGLE_SCAN_MESSAGE = (
    "The file contains only one scan; the acquisition was aborted before a "
    "measurable time axis was recorded."
)

#: Scans were recorded but their timestamps are not a usable axis - a partly
#: written or corrupted timing block leaves entries that are not finite.
UNUSABLE_SCAN_TIMES_MESSAGE = (
    "The file's scan timestamps are incomplete, so the acquisition has no "
    "measurable time axis."
)


class EmptyAcquisitionError(Exception):
    """A raw file that carries nothing Mascope can ingest.

    Raised by a processor when the reader reports an empty acquisition - a run
    that was aborted, or that wrote a file before recording a single scan -
    when the file was left without the index its scans are read through,
    and when what was recorded yields no measurable time axis, such as a
    single scan. Nothing downstream can be derived from such a file, so it
    still fails and lands in ``failed_files``; the distinct type marks it as a
    property of the data rather than a fault in Mascope, so
    ``BaseFileProcessor.convert`` logs it at INFO without a traceback and error
    monitoring stays quiet.

    An acquisition of fragmentation scans alone is not one of these. It has no
    MS1 scan for peak detection to run on, but its scans are real data, so it
    is stored without peaks rather than refused
    (``BaseFileProcessor._process_without_survey_scans``).

    The raise site picks which of the messages above applies, because only it
    knows which case it found; the wording lives here because it reaches the
    user's notification verbatim through ``describe_exception`` and both
    reader paths must say the same thing about the same condition.
    """


#: The converter holds no context for the file: who uploaded it, and the
#: credential the file's records are written with. The upload registers one
#: in the converter's memory, so a restart between the upload and the
#: conversion loses it - the watcher still offers a file it finds left in
#: the streams folder at startup, but nothing can store it any more.
UNREGISTERED_FILE_MESSAGE = (
    "The file converter has no record of who uploaded this file, so it cannot "
    "be stored; it was most likely restarted after the upload. Upload the file "
    "again."
)


class UnregisteredFileError(RuntimeError):
    """A file the converter was offered with no upload registered for it.

    Every record of a converted file is written with the uploader's
    credential, which only the upload's ``file_context`` event carries. With
    none registered the file cannot be stored whatever it holds, so
    ``BaseFileProcessor.convert`` checks for it before reading the file and
    fails it there, rather than after the instrument-function fit. Only a file
    written moments ago first gets a few seconds for a late context
    (``BaseFileProcessor._await_file_context``).

    It is not routine: an upload is lost, and the uploader cannot be told
    either, since the notification needs the same credential. The converter
    names the file to the deployment's admins instead (the ``upload_lost``
    event), and it is still reported, as one line pinned to one monitoring
    issue: its stack is always the same, and what tells a restart from a
    context that arrived late is how long the file had waited, which the line
    says.
    """


def is_routine_file_failure(e: BaseException) -> bool:
    """
    Whether a processing failure is a property of the data, not a fault.

    These still fail the file and still notify the user; what they skip is the
    traceback and, with it, the error-monitoring event. A duplicate upload and
    an empty acquisition are both things the world does to us routinely -
    reporting them as faults buries the failures that are ours to fix.

    :param e: The exception that failed the file.
    :return: True when the converter should log a bare INFO line instead of an
        exception with its traceback.
    :rtype: bool
    """
    return isinstance(e, (FileExistsError, EmptyAcquisitionError))
