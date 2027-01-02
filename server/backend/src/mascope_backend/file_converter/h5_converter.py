"""Converting ``.h5`` files, whichever software wrote them.

The extension does not say which reader a file needs: TofDaq and IoniTOF both
write ``.h5``. What is inside does.
"""

from queue import Queue
from threading import Event

from mascope_backend.file_converter.base_processor import FileWorker
from mascope_backend.file_converter.peak_guard import PeakDetectionGuard
from mascope_ionicon.ionitof import is_ionitof
from mascope_ionicon.processor import IoniconProcessor
from mascope_tofwerk.processor import H5Processor
from mascope_tofwerk.tofwerk import open_h5_file


def holds_ionitof(file_path: str) -> bool:
    """Whether a ``.h5`` file is one IoniTOF wrote, by its content.

    Opened without HDF5's lock. A file another process has open for writing
    cannot be locked, and would otherwise pass for a TofDaq file when that
    process lets go of it before the processor opens it.

    :param file_path: The file.
    :return: False for a file that cannot be read too: ``H5Processor`` then
        fails it, and says what is wrong with it.
    """
    try:
        with open_h5_file(file_path, locking=False) as h5_file:
            return is_ionitof(h5_file)
    except Exception:  # noqa: BLE001 - the processor reports what is wrong
        return False


class H5Converter(FileWorker):
    """Converts ``.h5`` files, each with the processor for what wrote it.

    An IoniTOF file goes to ``IoniconProcessor`` and every other to
    ``H5Processor``, a PTR file that TofDaq wrote included. The two are not
    started as threads: this one converts with them, so the files of both share
    its queue and the number of workers the deployment sets for it.

    :param socket_client: The converter's connection to the backend.
    :param file_queue: The paths of the files to convert.
    :param shutdown_event: Set when the service stops.
    :param peak_guard: What keeps a file's peaks from being detected twice at
        once.
    """

    def __init__(
        self,
        socket_client,
        file_queue: Queue,
        shutdown_event: Event,
        peak_guard: PeakDetectionGuard | None = None,
    ):
        super().__init__(file_queue, shutdown_event)
        self.tofdaq, self.ionitof = (
            processor(
                socket_client=socket_client,
                file_queue=file_queue,
                shutdown_event=shutdown_event,
                peak_guard=peak_guard,
            )
            for processor in (H5Processor, IoniconProcessor)
        )

    def convert(self, file_path: str) -> None:
        """Convert one file with the processor for what wrote it.

        :param file_path: The file, in the streams folder.
        """
        self.file_to_process = file_path
        processor = self.ionitof if holds_ionitof(file_path) else self.tofdaq
        try:
            processor.convert(file_path)
        finally:
            # What is still in hand, if this thread dies of it, is what the
            # processor had not dealt with (requeue_inflight)
            self.file_to_process = processor.file_to_process
