"""Converting ``.h5`` files, whichever software wrote them.

The extension does not say which reader a file needs: TofDaq and IoniTOF both
write ``.h5``. What is inside does.
"""

from queue import Queue
from threading import Event

from mascope_backend.file_converter.base_processor import FileWorker
from mascope_backend.file_converter.peak_guard import PeakDetectionGuard
from mascope_ionicon.ionitof import is_ionitof, is_ptr
from mascope_ionicon.processor import IoniconProcessor, TofDaqPtrProcessor
from mascope_tofwerk.processor import H5Processor, TofProcessor
from mascope_tofwerk.tofwerk import open_h5_file


def processor_for(file_path: str) -> type[TofProcessor]:
    """The processor for a ``.h5`` file, by the file's content.

    Opened without HDF5's lock. A file another process has open for writing
    cannot be locked, and would otherwise pass for a file of TOFWERK's when that
    process lets go of it before the processor opens it.

    :param file_path: The file.
    :return: ``IoniconProcessor`` for a file IoniTOF wrote,
        ``TofDaqPtrProcessor`` for one TofDaq wrote on Ionicon's PTR instrument,
        and ``H5Processor`` for every other, one that cannot be read included:
        it then fails the file, and says what is wrong with it.
    """
    try:
        with open_h5_file(file_path, locking=False) as h5_file:
            if is_ionitof(h5_file):
                return IoniconProcessor
            if is_ptr(h5_file):
                return TofDaqPtrProcessor
    except Exception:  # noqa: BLE001 - the processor reports what is wrong
        pass
    return H5Processor


class H5Converter(FileWorker):
    """Converts ``.h5`` files, each with the processor for what wrote it.

    :func:`processor_for` says which. The processors are not started as
    threads: this one converts with them, so the files of all share its queue
    and the number of workers the deployment sets for it.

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
        self.processors: dict[type[TofProcessor], TofProcessor] = {
            processor: processor(
                socket_client=socket_client,
                file_queue=file_queue,
                shutdown_event=shutdown_event,
                peak_guard=peak_guard,
            )
            for processor in (H5Processor, TofDaqPtrProcessor, IoniconProcessor)
        }

    def convert(self, file_path: str) -> None:
        """Convert one file with the processor for what wrote it.

        :param file_path: The file, in the streams folder.
        """
        self.file_to_process = file_path
        processor = self.processors[processor_for(file_path)]
        try:
            processor.convert(file_path)
        finally:
            # What is still in hand, if this thread dies of it, is what the
            # processor had not dealt with (requeue_inflight)
            self.file_to_process = processor.file_to_process
