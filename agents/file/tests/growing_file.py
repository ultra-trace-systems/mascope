"""A program that holds a file open and keeps writing to it.

Not a test: tests run it in a process of its own, as acquisition software is
one. It writes a block at once, says ``open``, writes another every interval,
and closes the file when its standard input ends.

Which share the file is opened with decides, on Windows alone, what another
program may do meanwhile. ``write`` is how the C library opens any file, and so
how HDF5 does. IoniTOF writes its files through HDF5; how it opens them has not
been seen.

Usage: python growing_file.py <path> <seconds between blocks> <share>
"""

import os
import sys
import threading


#: Windows' share modes: what other programs may open the file for.
SHARES = {"none": 0, "read": 1, "write": 1 | 2, "delete": 1 | 2 | 4}

GENERIC_WRITE = 0x40000000
CREATE_ALWAYS = 2

BLOCK = b"a cycle" * 1000


def opened(path: str, share: str) -> int:
    """A descriptor of the file, opened for writing with that share."""
    if os.name != "nt":
        return os.open(path, os.O_WRONLY | os.O_CREAT)
    import _winapi
    import msvcrt

    handle = _winapi.CreateFile(
        path, GENERIC_WRITE, SHARES[share], 0, CREATE_ALWAYS, 0, 0
    )
    return msvcrt.open_osfhandle(handle, os.O_WRONLY)


def main() -> None:
    path, interval, share = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    done = threading.Event()

    def wait_for_the_end():
        sys.stdin.read()
        done.set()

    threading.Thread(target=wait_for_the_end, daemon=True).start()
    file = opened(path, share)
    os.write(file, BLOCK)
    print("open", flush=True)
    while not done.wait(interval):
        os.write(file, BLOCK)
    os.close(file)


if __name__ == "__main__":
    main()
