"""
What the mascope_signal tests and their fixtures share: the sample name, and the
writer of synthetic IoniTOF files.

A plain module rather than conftest.py content, so the tests can import it:
`from conftest import ...` binds to whichever conftest pytest loaded last,
which in a run spanning several test directories is another directory's.
"""

import importlib.util
import sys
from pathlib import Path


SIGNAL_TEST_FILENAME = "OrbiTest_1001.01.01_12h00m00s_TestFile"

_IONICON_TESTS_DIR = Path(__file__).resolve().parents[2] / "ionicon" / "tests"


def ionicon_test_support():
    """The writer ``mascope_ionicon``'s own tests use
    (``libraries/ionicon/tests/ionicon_test_support.py``).

    Imported by path, as that directory is not on this suite's path, and under
    the name its own tests import it by, so a run spanning both holds one module.
    """
    name = "ionicon_test_support"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(
            name, _IONICON_TESTS_DIR / f"{name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module
