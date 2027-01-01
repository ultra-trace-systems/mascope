"""
Tests for tooling/backup-cron.sh, the nightly backup the operator's cron runs.

The script runs with ``mascope``, ``restic`` and ``curl`` replaced by stubs on
PATH that record their arguments. The ``mascope`` stub's ``backup create``
writes a dump into the dump directory only when told to, so a run can stand
for a night on which the command exited 0 without dumping (MAS-1868): the
script must then neither prune nor push off-site nor ping success, and must
ping the failure address. Skipped where there is no bash (the script targets
Linux servers; CI runs these on Ubuntu).
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "tooling" / "backup-cron.sh"
URL = "https://hc.example/backup"

BASH = None if sys.platform == "win32" else shutil.which("bash")

pytestmark = [
    pytest.mark.skipif(not SCRIPT.is_file(), reason="tooling/backup-cron.sh absent"),
    pytest.mark.skipif(BASH is None, reason="needs bash on a POSIX host"),
]

_STUBS = {
    "mascope": """#!/bin/sh
echo "$*" >>"$STUB_LOG"
case "$*" in
    *"backup create"*)
        if [ "$FAKE_DUMP" = "write" ]; then
            mkdir -p "$DUMP_DIR"
            : >"$DUMP_DIR/mascope_prod_20270101_040000_cron.dump"
        fi
        ;;
esac
exit 0
""",
    "restic": '#!/bin/sh\necho "restic $*" >>"$STUB_LOG"\nexit 0\n',
    # The URL is the last argument.
    "curl": '#!/bin/sh\nfor a; do :; done\necho "$a" >>"$CURL_LOG"\n',
}


class BackupCron:
    """Runs backup-cron.sh against stub commands in a temp MASCOPE_PATH."""

    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "home"
        self.dump_dir = self.home / ".runtime" / "database" / "backups" / "prod"
        self.dump_dir.mkdir(parents=True)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for name, body in _STUBS.items():
            stub = self.bin / name
            stub.write_text(body, encoding="utf-8")
            stub.chmod(0o755)
        self.config = tmp_path / "backup.env"
        self.config.write_text(
            f"RESTIC_REPOSITORY=/nowhere\nRESTIC_PASSWORD=x\nHEALTHCHECK_URL={URL}\n",
            encoding="utf-8",
        )
        self.stub_log = tmp_path / "stub.log"
        self.curl_log = tmp_path / "curl.log"

    def run(self, fake_dump: str):
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.home),
            "MASCOPE_PATH": str(self.home),
            "MASCOPE_BACKUP_ENV": str(self.config),
            "DUMP_DIR": str(self.dump_dir),
            "FAKE_DUMP": fake_dump,
            "STUB_LOG": str(self.stub_log),
            "CURL_LOG": str(self.curl_log),
        }
        return subprocess.run(
            [BASH, str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60
        )

    def calls(self):
        if not self.stub_log.exists():
            return []
        return self.stub_log.read_text(encoding="utf-8").splitlines()

    def pings(self):
        if not self.curl_log.exists():
            return []
        return self.curl_log.read_text(encoding="utf-8").split()


@pytest.fixture
def cron(tmp_path):
    return BackupCron(tmp_path)


def test_fresh_dump_prunes_pushes_and_pings_success(cron):
    result = cron.run("write")

    assert result.returncode == 0, result.stdout + result.stderr
    calls = cron.calls()
    assert any("backup delete" in c for c in calls)
    assert any(c.startswith("restic backup") for c in calls)
    assert cron.pings() == [URL]


def _assert_refused(cron, result):
    assert result.returncode != 0, result.stdout
    calls = cron.calls()
    assert any("backup create" in c for c in calls)
    assert not any("backup delete" in c for c in calls), calls
    assert not any(c.startswith("restic") for c in calls), calls
    assert cron.pings() == [f"{URL}/fail"]
    assert "no dump" in result.stdout


def test_no_dump_after_a_clean_exit_refuses_to_prune(cron):
    """`backup create` exits 0 and writes nothing: fail, prune nothing."""
    _assert_refused(cron, cron.run("none"))


def test_only_an_older_dump_refuses_to_prune(cron):
    """Yesterday's dump in the directory does not count as tonight's."""
    old = cron.dump_dir / "mascope_prod_20261231_040000_cron.dump"
    old.write_bytes(b"")
    day_ago = time.time() - 86400
    os.utime(old, (day_ago, day_ago))

    _assert_refused(cron, cron.run("none"))
    assert old.exists()
