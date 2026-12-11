"""
Tests for `mascope prod doctor` and its gather module.

The gather functions are tested directly with the docker/subprocess seam and
filesystem stubbed; the command wiring is tested through main.py, asserting the
exit code tracks the report's health and that --json emits the structured form.
"""

import datetime
import importlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import mascope_cli.cmd.prod.auto_update as au
from mascope_cli.main import app


# The prod package does `from .main import *`, so the `doctor` command function
# shadows the `doctor` submodule in the package namespace. Import both modules
# explicitly (as test_prod_update does for `main`) to get the modules, not the
# re-exported function.
doctor = importlib.import_module("mascope_cli.cmd.prod.doctor")
prod_main = importlib.import_module("mascope_cli.cmd.prod.main")


def _completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["docker"], returncode, stdout, stderr)


# --- container_health ---


def test_container_health_running_and_healthy(monkeypatch):
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout="running|healthy")
    )
    c = doctor.container_health("backend", "mascope_prod_backend")
    assert c.state == "running" and c.health == "healthy" and c.ok


def test_container_health_running_no_healthcheck_is_ok(monkeypatch):
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout="running|none")
    )
    c = doctor.container_health("redis", "mascope_prod_redis")
    assert c.health is None and c.ok


def test_container_health_exited_not_ok(monkeypatch):
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout="exited|none")
    )
    c = doctor.container_health("backend", "mascope_prod_backend")
    assert c.state == "exited" and not c.ok


def test_container_health_absent_when_inspect_fails(monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    c = doctor.container_health("backend", "missing")
    assert c.state == "absent" and not c.ok


def test_container_health_unhealthy_not_ok(monkeypatch):
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout="running|unhealthy")
    )
    assert not doctor.container_health("backend", "b").ok


# --- version_status ---


def test_image_tag_parsing():
    assert doctor._image_tag("ghcr.io/org/mascope/backend:v1.6.1") == "v1.6.1"
    assert doctor._image_tag("registry:5000/org/backend:latest") == "latest"
    assert doctor._image_tag("backend") is None
    # digest-pinned references carry no tag
    assert doctor._image_tag("ghcr.io/org/backend@sha256:abc123") is None


def test_version_status_no_drift(monkeypatch):
    monkeypatch.setattr(
        doctor,
        "_run",
        lambda cmd, **k: _completed(stdout="ghcr.io/org/mascope/backend:v1.6.1\n"),
    )
    v = doctor.version_status("v1.6.1", [("backend", "mascope_prod_backend")])
    assert v.running[0].tag == "v1.6.1"
    assert v.drift is False


def test_version_status_detects_the_reboot_channel_switch(monkeypatch):
    # The checkout is at a release tag but the containers came back on the
    # rolling `latest` build - the drift this check exists for.
    monkeypatch.setattr(
        doctor,
        "_run",
        lambda cmd, **k: _completed(stdout="ghcr.io/org/mascope/frontend:latest\n"),
    )
    v = doctor.version_status("v1.6.1", [("frontend", "mascope_prod_frontend")])
    assert v.drift is True


def test_version_status_absent_container_is_not_drift(monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    v = doctor.version_status("v1.6.1", [("backend", "missing")])
    assert v.running[0].tag is None and v.drift is False


def test_version_status_without_an_expected_tag_is_not_drift(monkeypatch):
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout="org/backend:v1.6.1")
    )
    assert doctor.version_status(None, [("backend", "b")]).drift is False


# --- disk_usage ---


def test_disk_usage_low_flag(tmp_path):
    huge = doctor.disk_usage("state", tmp_path, min_free_gb=10**9)
    assert huge.low is True
    ample = doctor.disk_usage("state", tmp_path, min_free_gb=0)
    assert ample.low is False
    assert ample.free_gb is not None and 0 <= ample.free_pct <= 100


def test_disk_usage_walks_up_to_existing(tmp_path):
    missing = tmp_path / "no" / "such" / "dir"
    d = doctor.disk_usage("docker", missing, min_free_gb=0)
    assert d.free_gb is not None  # resolved to an existing ancestor


# --- fill rates ---

GIB = 1024**3
NOW = 1_800_000_000.0
DAY = 86400


def _history(path, mount, samples):
    """Write disk-check history lines from (epoch, avail GiB, size GiB)."""
    with path.open("a", encoding="utf-8") as f:
        for t, avail, size in samples:
            f.write(f"{int(t)}\t{int(avail * GIB)}\t{int(size * GIB)}\t{mount}\n")


def _filling(days, per_day, start_avail=400.0, size=1000.0):
    """Hourly (epoch, avail GiB, size GiB) samples up to an hour before NOW."""
    hours = int(days * 24)
    return [
        (NOW - (hours - i) * 3600, start_avail - per_day * i / 24, size)
        for i in range(hours)
    ]


def _used(history):
    return [(t, size - avail) for t, avail, size in history]


def test_read_disk_history_filters_by_mount_and_skips_garbage(tmp_path):
    history = tmp_path / "history.tsv"
    _history(history, "/", [(NOW - 60, 300, 1000)])
    _history(history, "/data", [(NOW - 60, 10, 50)])
    with history.open("a", encoding="utf-8") as f:
        f.write("not a sample\n")
        f.write("1799999999\t-1\t5\t/\n")
        f.write("1799999999\t12\n")
    # used = size - avail, in GiB
    assert doctor.read_disk_history(history, "/") == [(NOW - 60, 700.0)]
    assert doctor.read_disk_history(tmp_path / "missing.tsv", "/") == []


def test_fill_rates_need_a_day_of_history():
    assert doctor.fill_rates(_used(_filling(0.5, 19)), NOW, 600.0) == []


def test_fill_rates_steady_fill_over_both_windows():
    rates = doctor.fill_rates(_used(_filling(12, 19)), NOW, 1000 - (400 - 19 * 12))
    assert [r.window_days for r in rates] == [7, 30]
    assert all(r.gb_per_day == pytest.approx(19, abs=0.01) for r in rates)
    # The 30-day window holds only the 12 days there are, and says so.
    assert round(rates[1].span_days) == 12


def test_fill_rates_skip_the_30_day_window_until_it_adds_history():
    rates = doctor.fill_rates(_used(_filling(5, 19)), NOW, 1000 - (400 - 19 * 5))
    assert [r.window_days for r in rates] == [7]


def test_fill_rates_ride_out_a_transient_current_reading():
    # A 30 GiB dump being written at the moment of the reading: a
    # first-to-last difference would add 30 / 7 = 4.3 GiB/day to the pace.
    current_used = 1000 - (400 - 19 * 7) + 30
    rate = doctor.fill_rates(_used(_filling(7, 19)), NOW, current_used)[0]
    assert rate.gb_per_day == pytest.approx(19, abs=0.5)


def test_fill_rates_ignore_a_grown_filesystem():
    # 500 GiB added to the filesystem five days ago: avail jumps, used does not.
    grown = [
        (t, a + 500, size + 500) if t > NOW - 5 * DAY else (t, a, size)
        for t, a, size in _filling(10, 19)
    ]
    rates = doctor.fill_rates(_used(grown), NOW, 1000 - (400 - 19 * 10))
    assert all(r.gb_per_day == pytest.approx(19, abs=0.01) for r in rates)


def test_project_uses_the_faster_rate_so_a_quiet_week_does_not_hide_bursts():
    # Three weeks of a running instrument, then a week idle.
    busy = [(t - 7 * DAY, a, s) for t, a, s in _filling(21, 19, start_avail=600)]
    idle_avail = busy[-1][1]
    idle = [(NOW - h * 3600, idle_avail, 1000.0) for h in range(7 * 24, 0, -1)]
    week, month = doctor.fill_rates(_used(busy + idle), NOW, 1000 - idle_avail)
    assert week.gb_per_day == pytest.approx(0, abs=0.01)
    assert month.gb_per_day > 5

    days_to_floor, days_to_full = doctor.project(idle_avail, 5.0, [week, month])
    assert days_to_full == pytest.approx(idle_avail / month.gb_per_day)
    assert days_to_floor == pytest.approx((idle_avail - 5) / month.gb_per_day)


def test_project_not_filling():
    rates = [doctor.FillRate(7, 7.0, -0.3), doctor.FillRate(30, 30.0, 0.0)]
    assert doctor.project(100.0, 5.0, rates) == (None, None)
    assert doctor.project(100.0, 5.0, []) == (None, None)


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, doctor.DEFAULT_MIN_DAYS_TO_FLOOR),
        ("14", 14.0),
        ("0", 0.0),
        ("soon", doctor.DEFAULT_MIN_DAYS_TO_FLOOR),
        # float() takes these, and either would quietly switch the flag off
        # (nan) or on for every filling disk (inf).
        ("nan", doctor.DEFAULT_MIN_DAYS_TO_FLOOR),
        ("inf", doctor.DEFAULT_MIN_DAYS_TO_FLOOR),
        ("-3", doctor.DEFAULT_MIN_DAYS_TO_FLOOR),
    ],
)
def test_min_days_to_floor_from_the_environment(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR", raising=False)
    else:
        monkeypatch.setenv("MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR", raw)
    assert doctor.min_days_to_floor() == expected


def _fake_disk(monkeypatch, free_gb, total_gb=1000.0):
    """Stub the measured filesystem: ``free_gb`` of ``total_gb`` free, on /."""
    usage = shutil._ntuple_diskusage(
        int(total_gb * GIB), int((total_gb - free_gb) * GIB), int(free_gb * GIB)
    )
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda p: usage)
    monkeypatch.setattr(doctor, "_mount_point", lambda p: "/")


def test_disk_usage_flags_a_disk_filling_inside_the_horizon(tmp_path, monkeypatch):
    # 19 GiB/day with 100 GiB free: the 5 GiB floor is five days out.
    history = tmp_path / "history.tsv"
    _history(history, "/", _filling(10, 19, start_avail=100 + 19 * 10))
    _fake_disk(monkeypatch, free_gb=100.0)

    def usage(min_days):
        return doctor.disk_usage(
            "state", tmp_path, 5, history=history, min_days=min_days, now=NOW
        )

    d = usage(min_days=7)
    assert d.low is False and d.filling is True
    assert d.days_to_floor == pytest.approx(95 / 19, rel=0.01)
    assert d.days_to_full == pytest.approx(100 / 19, rel=0.01)
    assert usage(min_days=3).filling is False
    assert usage(min_days=0).filling is False


def test_disk_usage_without_history_has_no_rate(tmp_path, monkeypatch):
    _fake_disk(monkeypatch, free_gb=100.0)
    d = doctor.disk_usage(
        "state", tmp_path, 5, history=tmp_path / "none.tsv", min_days=7, now=NOW
    )
    assert d.rates == [] and d.days_to_full is None and d.filling is False


def test_disk_usage_low_is_not_also_filling(tmp_path, monkeypatch):
    history = tmp_path / "history.tsv"
    _history(history, "/", _filling(10, 19, start_avail=3 + 19 * 10))
    _fake_disk(monkeypatch, free_gb=3.0)
    d = doctor.disk_usage("state", tmp_path, 5, history=history, min_days=7, now=NOW)
    assert d.low is True and d.filling is False
    assert d.days_to_floor == 0.0


def test_mount_point_is_the_name_df_gives(monkeypatch, tmp_path):
    # A bind mount shares its parent's device, so an ismount walk would pass
    # it by; disk-check.sh records df's name for it, and so must the doctor.
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return _completed(
            stdout="Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/sda1 100 50 50 50% /srv/bind\n"
        )

    monkeypatch.setattr(doctor, "_run", fake_run)
    assert doctor._mount_point(tmp_path) == "/srv/bind"
    assert seen == [["df", "-P", str(tmp_path)]]


@pytest.mark.parametrize(
    "answer",
    [FileNotFoundError("df"), _completed(returncode=1), _completed(stdout="garbage")],
    ids=["no df", "df fails", "unparsable"],
)
def test_mount_point_falls_back_to_the_nearest_mount(monkeypatch, tmp_path, answer):
    def fake_run(cmd, **kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(doctor, "_run", fake_run)
    mount = doctor._mount_point(tmp_path)
    assert os.path.ismount(mount)
    assert str(tmp_path.resolve()).startswith(mount.rstrip(os.sep))


# --- backup_status ---


def test_backup_status_empty(tmp_path):
    assert doctor.backup_status(tmp_path).count == 0
    assert doctor.backup_status(tmp_path / "missing").count == 0


def test_backup_status_counts_and_age(tmp_path):
    now = datetime.datetime(2026, 7, 11, 12, 0, 0)
    old = tmp_path / "mascope_20260711_000000_cron.dump"
    old.write_text("x")
    os.utime(old, (now.timestamp() - 3 * 3600, now.timestamp() - 3 * 3600))
    (tmp_path / "notes.txt").write_text("ignored")  # non-dump ignored

    status = doctor.backup_status(tmp_path, now=now)
    assert status.count == 1
    assert 2.9 < status.latest_age_hours < 3.1


# --- update_status ---


def test_update_status_reads_pending_and_log(tmp_path):
    root = str(tmp_path)
    au.save_pending(
        root, au.PendingUpdate("v1.4.0", "abc123def456", "2026-07-01T00:00:00")
    )
    au.record_status(root, "something happened")

    u = doctor.update_status(root)
    assert u.pending_version == "v1.4.0"
    assert u.pending_first_seen == "2026-07-01T00:00:00"
    assert "something happened" in u.last_status


def test_update_status_none_when_absent(tmp_path):
    u = doctor.update_status(str(tmp_path))
    assert u.pending_version is None and u.last_status is None


# --- image_footprint ---


def test_image_footprint_parses_images_row(monkeypatch):
    table = "Images|11|6.2GB|2.1GB (33%)\nContainers|5|0B|0B\nLocal Volumes|2|1GB|0B\n"
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(stdout=table))
    im = doctor.image_footprint()
    assert im.count == 11 and im.size == "6.2GB" and im.reclaimable == "2.1GB (33%)"


def test_image_footprint_none_when_docker_unavailable(monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    im = doctor.image_footprint()
    assert im.count is None


# --- unit scripts ---


def _unit(directory, name, exec_start):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        f"[Service]\nType=oneshot\nUser=deploy\nExecStart={exec_start}\n",
        encoding="utf-8",
    )
    return path


def _script(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\n", encoding="utf-8")
    return path


def test_unit_script_reads_the_script_after_bash(tmp_path):
    script = _script(tmp_path / "lib" / "mascope-update.sh")
    unit = _unit(
        tmp_path / "systemd",
        "mascope-update.service",
        f"/bin/bash {script} /home/deploy/.local/bin/mascope /srv/mascope",
    )
    found = doctor.unit_script(unit)
    assert (found.unit, found.script, found.state) == (
        "mascope-update.service",
        str(script),
        "in-place",
    )
    assert found.ok


def test_unit_script_reads_a_command_run_directly(tmp_path):
    # A unit that runs its script itself, not through bash: the script is
    # the command, and what follows it is arguments.
    script = _script(tmp_path / "lib" / "disk-check.sh")
    unit = _unit(tmp_path, "mascope-disk-check.service", f"{script} --flag")
    found = doctor.unit_script(unit)
    assert (found.script, found.state) == (str(script), "in-place")


def test_unit_script_flags_a_script_inside_a_venv(tmp_path):
    # A hand-written or pre-release unit that runs the copy bundled in the
    # CLI's tool venv, which a reinstall or another Python minor moves.
    script = _script(
        tmp_path
        / "tools/mascope-cli/lib/python3.12/site-packages/mascope_cli/data/systemd"
        / "disk-check.sh"
    )
    unit = _unit(tmp_path, "mascope-disk-check.service", f"/bin/bash {script}")
    found = doctor.unit_script(unit)
    assert found.state == "venv"
    # It still runs: flagged, not a failure.
    assert found.ok


def test_unit_script_missing_fails(tmp_path):
    gone = tmp_path / "tools/mascope-cli/lib/python3.12/site-packages/disk-check.sh"
    unit = _unit(tmp_path, "mascope-disk-check.service", f"/bin/bash {gone}")
    found = doctor.unit_script(unit)
    assert (found.script, found.state) == (str(gone), "missing")
    assert not found.ok


def test_unit_script_without_exec_start_is_missing(tmp_path):
    unit = tmp_path / "mascope-update.service"
    unit.write_text("[Service]\nType=oneshot\n", encoding="utf-8")
    found = doctor.unit_script(unit)
    assert (found.script, found.state, found.ok) == (None, "missing", False)


def test_unit_scripts_absent_when_not_installed(tmp_path):
    found = doctor.unit_scripts(tmp_path)
    assert [u.unit for u in found] == list(doctor.SCRIPT_UNITS)
    assert all(u.state == "absent" and u.ok for u in found)


def test_unit_scripts_default_to_the_units_directory(monkeypatch, tmp_path):
    script = _script(tmp_path / "lib" / "disk-check.sh")
    _unit(tmp_path / "systemd", "mascope-disk-check.service", f"/bin/bash {script}")
    monkeypatch.setattr(doctor.prod_units, "SYSTEMD_DIR", tmp_path / "systemd")
    states = {u.unit: u.state for u in doctor.unit_scripts()}
    assert states == {
        "mascope-disk-check.service": "in-place",
        "mascope-update.service": "absent",
    }


def test_build_report_reads_the_units(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    _unit(tmp_path / "systemd", "mascope-update.service", "/bin/bash /gone.sh")
    report = doctor.build_report(
        mascope_path=str(tmp_path),
        container_specs=[],
        versioned_specs=[],
        expected_version=None,
        disk_specs=[],
        backups_dir=tmp_path / "backups",
        min_free_gb=1.0,
        systemd_dir=tmp_path / "systemd",
    )
    states = {u.unit: u.state for u in report.units}
    assert states["mascope-update.service"] == "missing"
    assert report.ok is False


# --- units an older release wrote ---

_REPO = Path(__file__).resolve().parents[3]


def _install(tmp_path, monkeypatch, home, *, user="deploy", mascope_bin=None):
    """
    Write the units and copies as `units install` of this release would, into
    stand-ins for /etc/systemd/system and /usr/local/lib/mascope.
    """
    units = importlib.import_module("mascope_cli.cmd.prod.units")
    monkeypatch.setattr(units, "SCRIPT_DIR", tmp_path / "lib")
    systemd = tmp_path / "systemd"
    systemd.mkdir()
    mascope_bin = mascope_bin or "/home/deploy/.local/bin/mascope"
    sources = units.sources_for(home)
    rendered = units.render(sources, user=user, mascope_bin=mascope_bin, home=home)
    for name, text in rendered.items():
        (systemd / name).write_text(text, encoding="utf-8")
    copies = units.copied_scripts(sources)
    for name, target in copies.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sources.files[name], target)
    return systemd, copies


def test_units_as_this_release_writes_them_are_not_outdated(monkeypatch, tmp_path):
    # A wheel install (no checkout at the home): the bundled templates, and
    # both scripts copied.
    home = tmp_path / "home"
    systemd, copies = _install(tmp_path, monkeypatch, home)
    assert set(copies) == {"disk-check.sh", "mascope-update.sh"}
    assert doctor.outdated_units(str(home), systemd) == []


def test_outdated_units_renders_with_the_installed_account_and_executable(
    monkeypatch, tmp_path
):
    # Installed by another account with --bin elsewhere than the one running
    # the doctor: only a change of release may read as a difference.
    home = tmp_path / "home"
    systemd, _ = _install(
        tmp_path, monkeypatch, home, user="svc-mascope", mascope_bin="/opt/m/mascope"
    )
    assert doctor.outdated_units(str(home), systemd) == []


def test_a_unit_an_older_release_wrote_is_outdated(monkeypatch, tmp_path):
    home = tmp_path / "home"
    systemd, _ = _install(tmp_path, monkeypatch, home)
    unit = systemd / "mascope-update.service"
    unit.write_text(unit.read_text(encoding="utf-8") + "# older\n", encoding="utf-8")
    timer = systemd / "mascope-disk-check.timer"
    timer.write_text("[Timer]\nOnCalendar=hourly\n", encoding="utf-8")
    assert doctor.outdated_units(str(home), systemd) == [str(unit), str(timer)]


def test_a_unit_this_release_adds_is_outdated_until_installed(monkeypatch, tmp_path):
    home = tmp_path / "home"
    systemd, _ = _install(tmp_path, monkeypatch, home)
    (systemd / "mascope-assignment-prune.service").unlink()
    assert doctor.outdated_units(str(home), systemd) == [
        str(systemd / "mascope-assignment-prune.service")
    ]


def test_a_copied_script_an_older_release_wrote_is_outdated(monkeypatch, tmp_path):
    home = tmp_path / "home"
    systemd, copies = _install(tmp_path, monkeypatch, home)
    copies["mascope-update.sh"].write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    copies["disk-check.sh"].unlink()
    assert doctor.outdated_units(str(home), systemd) == [
        str(copies["disk-check.sh"]),
        str(copies["mascope-update.sh"]),
    ]


def test_a_checkouts_disk_check_runs_in_place_and_is_not_compared(
    monkeypatch, tmp_path
):
    # The repository is a checkout: its units come from tooling/systemd, and
    # only the update script is copied.
    systemd, copies = _install(tmp_path, monkeypatch, _REPO)
    assert set(copies) == {"mascope-update.sh"}
    assert not (tmp_path / "lib" / "disk-check.sh").exists()
    assert doctor.outdated_units(str(_REPO), systemd) == []


def test_outdated_units_empty_when_not_installed(tmp_path):
    assert doctor.outdated_units(str(tmp_path), tmp_path / "systemd") == []


def test_an_unreadable_installed_file_is_not_called_outdated(monkeypatch, tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root reads any file")
    home = tmp_path / "home"
    systemd, _ = _install(tmp_path, monkeypatch, home)
    unit = systemd / "mascope-update.service"
    unit.write_text("changed\n", encoding="utf-8")
    unit.chmod(0)
    try:
        assert doctor.outdated_units(str(home), systemd) == []
    finally:
        unit.chmod(0o644)


def test_build_report_reads_outdated_units(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    home = tmp_path / "home"
    systemd, copies = _install(tmp_path, monkeypatch, home)
    copies["mascope-update.sh"].write_text("#!/bin/bash\n", encoding="utf-8")
    report = doctor.build_report(
        mascope_path=str(home),
        container_specs=[],
        versioned_specs=[],
        expected_version=None,
        disk_specs=[],
        backups_dir=tmp_path / "backups",
        min_free_gb=1.0,
        systemd_dir=systemd,
    )
    assert report.units_outdated == [str(copies["mascope-update.sh"])]
    assert report.ok is True


# --- secrets_status ---

posix_only = pytest.mark.skipif(
    os.name == "nt", reason="Windows has no owner-only file mode"
)


def _secrets_dir(tmp_path, dir_mode=0o755, **files):
    """A secrets directory holding ``files`` as name=mode."""
    d = tmp_path / "secrets"
    d.mkdir()
    for name, mode in files.items():
        path = d / name.replace("__", ".")
        path.write_text("x\n")
        path.chmod(mode)
    d.chmod(dir_mode)
    return d


@posix_only
def test_secrets_closed_to_their_owner_are_ok(tmp_path):
    d = _secrets_dir(
        tmp_path,
        postgres_password__txt=0o600,
        jwt_secret_key__txt=0o400,
        # Public by nature, left at the umask by the CLI.
        origin_pull_ca__pem=0o644,
        mascope__app__pem=0o644,
    )
    s = doctor.secrets_status(d)
    assert s.ok and s.skipped is None and s.dir_mode == "0755"
    assert doctor.secrets_fix(s) is None


@posix_only
def test_secrets_readable_or_writable_by_others_are_open(tmp_path, monkeypatch):
    # A secret made at Ubuntu's umask 002 by hand: 0664 files in a 0775 dir.
    d = _secrets_dir(
        tmp_path,
        dir_mode=0o775,
        postgres_password__txt=0o664,
        jwt_secret_key__txt=0o600,
        mascope__app__key=0o640,
        backup__env=0o604,
    )
    uid = os.getuid()
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(stdout=f"{uid}\n"))
    s = doctor.secrets_status(d, "mascope_prod_backend")
    assert not s.ok
    assert [(f.name, f.mode) for f in s.open_files] == [
        ("backup.env", "0604"),
        ("mascope.app.key", "0640"),
        ("postgres_password.txt", "0664"),
    ]
    assert s.dir_writable and s.dir_mode == "0775"
    assert s.backend_uid == uid and s.need_chown == []
    assert doctor.secrets_fix(s) == (
        f"cd {shlex.quote(str(d))} && chmod 600"
        " backup.env mascope.app.key postgres_password.txt"
        " && chmod go-w ."
    )


@posix_only
def test_a_backend_secret_owned_by_another_uid_needs_a_chown(tmp_path, monkeypatch):
    # Closed where it is, the backend could no longer read it: the fix has to
    # give it to the backend's uid first. A file the backend does not read
    # needs no chown.
    d = _secrets_dir(
        tmp_path, dir_mode=0o775, postgres_password__txt=0o644, backup__env=0o644
    )
    other = os.getuid() + 1
    monkeypatch.setattr(
        doctor, "_run", lambda cmd, **k: _completed(stdout=f"{other}\n")
    )
    s = doctor.secrets_status(d, "mascope_prod_backend")
    assert s.need_chown == ["postgres_password.txt"]
    assert doctor.secrets_fix(s) == (
        f"cd {shlex.quote(str(d))} && sudo chown {other} postgres_password.txt"
        " && sudo chmod 600 backup.env postgres_password.txt"
        " && sudo chmod go-w ."
    )


@posix_only
def test_the_fix_quotes_every_path_and_name(tmp_path, monkeypatch):
    # The directory may be writable by others, so they pick the names: one
    # with a space, a `;` or a leading dash must stay one plain file argument.
    home = tmp_path / "my home"
    home.mkdir()
    d = _secrets_dir(home, dir_mode=0o775)
    for name in ("old key.txt", "x;echo PWNED", "-R"):
        (d / name).write_text("x\n")
        (d / name).chmod(0o644)
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    fix = doctor.secrets_fix(doctor.secrets_status(d, "mascope_prod_backend"))
    assert fix == (
        f"cd '{d}' && chmod 600 ./-R 'old key.txt' 'x;echo PWNED' && chmod go-w ."
    )
    assert [shlex.split(step) for step in fix.split(" && ")] == [
        ["cd", str(d)],
        ["chmod", "600", "./-R", "old key.txt", "x;echo PWNED"],
        ["chmod", "go-w", "."],
    ]


@posix_only
def test_the_backend_is_not_asked_when_the_secrets_are_closed(tmp_path, monkeypatch):
    d = _secrets_dir(tmp_path, postgres_password__txt=0o600)

    def no_docker(cmd, **k):
        raise AssertionError(f"ran {cmd}")

    monkeypatch.setattr(doctor, "_run", no_docker)
    assert doctor.secrets_status(d, "mascope_prod_backend").ok


@posix_only
def test_a_stopped_backend_leaves_its_uid_unknown(tmp_path, monkeypatch):
    d = _secrets_dir(tmp_path, postgres_password__txt=0o644)
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    s = doctor.secrets_status(d, "mascope_prod_backend")
    assert s.backend_uid is None and s.need_chown == []
    assert doctor.secrets_fix(s) == (
        f"cd {shlex.quote(str(d))} && chmod 600 postgres_password.txt"
    )


def test_no_secrets_directory_is_not_checked(tmp_path):
    s = doctor.secrets_status(tmp_path / "missing")
    assert s.skipped and s.ok


# --- report / rendering ---


def _healthy_report():
    return doctor.Report(
        containers=[
            doctor.ContainerHealth("backend", "b", "running", "healthy"),
            doctor.ContainerHealth("redis", "r", "running", None),
        ],
        versions=doctor.VersionStatus(
            "v1.6.1", [doctor.RunningImage("backend", "v1.6.1")]
        ),
        disks=[doctor.DiskUsage("state", "/x", 142.0, 61.0, False)],
        updates=doctor.UpdateStatus(None, None, None),
        backups=doctor.BackupStatus(5, 8.0),
        images=doctor.ImageFootprint(11, "6.2GB", "2.1GB"),
        secrets_open=doctor.SecretsStatus("/m/.runtime/secrets", dir_mode="0755"),
    )


def test_report_ok_and_json_serialisable():
    report = _healthy_report()
    assert report.ok is True
    # round-trips through JSON (would raise on a non-serialisable field)
    dumped = json.loads(json.dumps(report.to_dict()))
    assert dumped["ok"] is True
    assert dumped["containers"][0]["label"] == "backend"


def test_report_not_ok_when_container_down():
    report = _healthy_report()
    report.containers[0].state = "exited"
    assert report.ok is False


def test_report_not_ok_when_disk_low():
    report = _healthy_report()
    report.disks[0].low = True
    assert report.ok is False


def test_a_filling_disk_is_a_warning_not_a_failure():
    # The fleet playbooks gate on the doctor's exit code: a disk projected to
    # fill within days must not read as an unhealthy stack.
    report = _healthy_report()
    report.disks[0].filling = True
    assert report.ok is True and report.filling is True
    assert report.exit_code == doctor.EXIT_FILLING == 3
    assert doctor.format_text(report).startswith("[WARNING]")
    assert report.to_dict()["filling"] is True


def test_an_unhealthy_stack_outranks_a_filling_disk():
    report = _healthy_report()
    report.disks[0].filling = True
    report.containers[0].state = "exited"
    assert report.exit_code == 1
    assert doctor.format_text(report).startswith("[ATTENTION]")


def test_report_not_ok_on_version_drift():
    report = _healthy_report()
    report.versions.running[0].tag = "latest"
    assert report.ok is False
    assert report.to_dict()["versions"]["drift"] is True


def test_format_text_contains_sections():
    text = doctor.format_text(_healthy_report())
    assert text.startswith("[OK]")
    for section in (
        "Stack",
        "Version",
        "Disk",
        "Updates",
        "Backups",
        "Images",
        "Units",
        "Secrets",
    ):
        assert section in text
    assert "Units    not installed" in text


def test_units_in_place():
    report = _healthy_report()
    report.units = [
        doctor.UnitScript(name, f"/usr/local/lib/mascope/{name}.sh", "in-place")
        for name in doctor.SCRIPT_UNITS
    ]
    assert report.ok is True
    assert "Units    scripts in place" in doctor.format_text(report)


def test_a_unit_running_from_a_venv_is_flagged_but_ok():
    report = _healthy_report()
    report.units = [
        doctor.UnitScript(
            "mascope-disk-check.service", "/v/site-packages/disk-check.sh", "venv"
        ),
        doctor.UnitScript("mascope-update.service", None, "absent"),
    ]
    assert report.ok is True and report.exit_code == 0
    text = doctor.format_text(report)
    assert text.startswith("[OK]")
    assert "mascope-disk-check.service runs /v/site-packages/disk-check.sh" in text
    assert "STALE" in text and "re-run 'mascope prod units install'" in text
    assert report.to_dict()["units"][0]["state"] == "venv"


def test_outdated_units_are_flagged_but_ok():
    report = _healthy_report()
    report.units = [
        doctor.UnitScript(name, f"/usr/local/lib/mascope/{name}.sh", "in-place")
        for name in doctor.SCRIPT_UNITS
    ]
    report.units_outdated = [
        "/etc/systemd/system/mascope-update.service",
        "/usr/local/lib/mascope/mascope-update.sh",
    ]
    assert report.ok is True and report.exit_code == 0
    text = doctor.format_text(report)
    assert text.startswith("[OK]")
    assert (
        "Units    mascope-update.service, mascope-update.sh not as this release "
        "writes them  OUTDATED · re-run 'mascope prod units install'"
    ) in text
    assert report.to_dict()["units_outdated"] == report.units_outdated


def test_outdated_units_show_when_no_script_unit_is_installed():
    # mascope.service is installed but neither script unit is: a host an old
    # release set up, before those units.
    report = _healthy_report()
    report.units = [
        doctor.UnitScript(name, None, "absent") for name in doctor.SCRIPT_UNITS
    ]
    report.units_outdated = ["/etc/systemd/system/mascope-update.service"]
    assert "mascope-update.service not as this release writes them  OUTDATED" in (
        doctor.format_text(report)
    )


# --- secrets the image cannot read ---


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_build_report_reads_the_secrets_the_image_cannot(monkeypatch, tmp_path):
    # The image runs as a uid the runner is not, as for a home another user
    # made: the runner's 0600 secrets are closed to it.
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_GID", os.getgid() + 1)
    secrets = tmp_path / ".runtime" / "secrets"
    secrets.mkdir(parents=True)
    # Not writable by group or others, whatever the umask: not this test's case.
    secrets.chmod(0o755)
    secret = secrets / "postgres_password.txt"
    secret.write_text("x\n")
    secret.chmod(0o600)
    report = doctor.build_report(
        mascope_path=str(tmp_path),
        container_specs=[],
        versioned_specs=[],
        expected_version=None,
        disk_specs=[],
        backups_dir=tmp_path / "backups",
        min_free_gb=1.0,
        systemd_dir=tmp_path / "systemd",
    )
    assert report.secrets_unreadable == [
        doctor.UnreadableSecret(str(secret), os.getuid())
    ]
    # Flagged, not failed: an image built with its own MASCOPE_UID reads them.
    assert report.ok is True


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_build_report_reads_the_directories_the_image_cannot_write_to(
    monkeypatch, tmp_path
):
    # A home another user made, its filestore on a data volume, for the env
    # the stack runs.
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_GID", os.getgid() + 1)
    home = tmp_path / "home"
    env_dir = home / ".runtime" / "env" / "site1"
    volume = tmp_path / "volume"
    made = [
        env_dir / "logs",
        home / ".runtime" / "database" / "backups" / "prod",
        home / ".runtime" / "database" / "prod",
        volume,
    ]
    for d in made:
        d.mkdir(parents=True)
        d.chmod(0o755)
    # A filestore of its own (MASCOPE_FILESTORE), not the env's.
    (env_dir / "filestore").mkdir()
    (env_dir / "filestore").chmod(0o777)
    # The default env's directories are not the stack's.
    (home / ".runtime" / "env" / "default" / "logs").mkdir(parents=True)
    report = doctor.build_report(
        mascope_path=str(home),
        container_specs=[],
        versioned_specs=[],
        expected_version=None,
        disk_specs=[],
        backups_dir=tmp_path / "backups",
        min_free_gb=1.0,
        systemd_dir=tmp_path / "systemd",
        env_name="site1",
        filestore=volume,
    )
    uid = os.getuid()
    assert report.dirs_unwritable == [
        doctor.UnwritableDir(str(volume), uid, True),
        doctor.UnwritableDir(str(env_dir / "logs"), uid, False),
        doctor.UnwritableDir(str(made[1]), uid, False),
    ]
    # Flagged, not failed: an image built with its own MASCOPE_UID writes as it.
    assert report.ok is True


def test_readable_secrets_read_as_such():
    text = doctor.format_text(_healthy_report())
    assert "Secrets  readable by uid 1000, its directories writable" in text


def _fix_line(text):
    """The fix the Secrets rows name for what the images cannot use."""
    fix = text.split("  fix: ", 1)[1].splitlines()[0]
    return fix.rsplit(" (an image built with", 1)[0]


def test_secrets_the_image_cannot_read_are_flagged_but_ok(split_fix):
    report = _healthy_report()
    report.secrets_unreadable = [
        doctor.UnreadableSecret("/srv/m/.runtime/secrets/postgres_password.txt", 1001),
        doctor.UnreadableSecret("/srv/m/.runtime/secrets/jwt_secret_key.txt", 1001),
    ]
    assert report.ok is True and report.exit_code == 0
    text = doctor.format_text(report)
    assert text.startswith("[OK]")
    assert (
        "Secrets  postgres_password.txt, jwt_secret_key.txt owned by uid 1001, "
        "unreadable to uid 1000 the published images run as  UNREADABLE\n"
    ) in text
    assert split_fix(_fix_line(text)) == (
        [
            "/srv/m/.runtime/secrets/postgres_password.txt",
            "/srv/m/.runtime/secrets/jwt_secret_key.txt",
        ],
        [],
    )
    assert report.to_dict()["secrets_unreadable"] == [
        {
            "path": "/srv/m/.runtime/secrets/postgres_password.txt",
            "owner_uid": 1001,
            "owner_bits_missing": False,
        },
        {
            "path": "/srv/m/.runtime/secrets/jwt_secret_key.txt",
            "owner_uid": 1001,
            "owner_bits_missing": False,
        },
    ]


def test_directories_the_image_cannot_write_to_share_the_secrets_fix(split_fix):
    # A home path with a space: the one fix still splits into exactly the
    # paths found, the filestore's recursive, and never the Postgres data.
    home = "/srv/my home"
    report = _healthy_report()
    report.secrets_unreadable = [
        doctor.UnreadableSecret(f"{home}/.runtime/secrets/postgres_password.txt", 1001)
    ]
    report.dirs_unwritable = [
        doctor.UnwritableDir("/data/up loads", 1001, True),
        doctor.UnwritableDir(f"{home}/.runtime/env/default/logs", 1001, False),
        doctor.UnwritableDir(f"{home}/.runtime/database/backups/prod", 1001, False),
    ]
    assert report.ok is True and report.exit_code == 0
    text = doctor.format_text(report)
    assert (
        f"/data/up loads, {home}/.runtime/env/default/logs, "
        f"{home}/.runtime/database/backups/prod owned by uid 1001, not writable "
        "by uid 1000 the published images run as  UNWRITABLE"
    ) in text
    plain, recursive = split_fix(_fix_line(text))
    assert plain == [
        f"{home}/.runtime/secrets/postgres_password.txt",
        f"{home}/.runtime/env/default/logs",
        f"{home}/.runtime/database/backups/prod",
    ]
    assert recursive == ["/data/up loads"]
    assert text.count("fix: ") == 1
    assert report.to_dict()["dirs_unwritable"][0] == {
        "path": "/data/up loads",
        "owner_uid": 1001,
        "recursive": True,
        "owner_bits_missing": False,
        "missing": False,
    }


def test_directories_alone_are_flagged_with_their_fix(split_fix):
    report = _healthy_report()
    report.dirs_unwritable = [doctor.UnwritableDir("/m/logs", 1001, False)]
    text = doctor.format_text(report)
    assert "UNREADABLE" not in text
    assert "Secrets  /m/logs owned by uid 1001" in text
    assert split_fix(_fix_line(text)) == (["/m/logs"], [])


def test_a_missing_filestore_of_its_own_is_named_with_its_fix(fix_commands):
    report = _healthy_report()
    report.dirs_unwritable = [
        doctor.UnwritableDir("/data/up loads", 0, True, missing=True)
    ]
    text = doctor.format_text(report)
    assert (
        "Secrets  /data/up loads does not exist (mount its volume first if it "
        "has one): Docker would create it owned by root, not writable by uid "
        "1000 the published images run as  MISSING\n"
    ) in text
    assert "UNWRITABLE" not in text
    assert fix_commands(_fix_line(text)) == {
        "mkdir -p": ["/data/up loads"],
        "chown": ["/data/up loads"],
    }
    assert report.to_dict()["dirs_unwritable"][0]["missing"] is True


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_doctor_reads_a_missing_filestore_of_its_own(tmp_path):
    # Through the same helper `prod up` warns with.
    store = tmp_path / "volume" / "store"

    found = doctor.unwritable_dirs(str(tmp_path / "home"), "site", store)

    assert found == [doctor.UnwritableDir(str(store), 0, True, False, True)]


def test_paths_the_images_uid_owns_get_their_bits_back(fix_commands):
    # A chown to the uid that owns them already would change nothing: their
    # own bits withhold the read and the write.
    report = _healthy_report()
    report.secrets_unreadable = [
        doctor.UnreadableSecret("/m/.runtime/secrets/jwt_secret_key.txt", 1000)
    ]
    report.dirs_unwritable = [
        doctor.UnwritableDir("/data/up loads", 1000, True),
        doctor.UnwritableDir("/m/logs", 1000, False),
    ]
    text = doctor.format_text(report)
    assert (
        "Secrets  jwt_secret_key.txt owned by uid 1000 the published images run "
        "as, whose own permission bits withhold the read  UNREADABLE\n"
    ) in text
    assert (
        "/data/up loads, /m/logs owned by uid 1000 the published images run as, "
        "whose own permission bits withhold the write  UNWRITABLE\n"
    ) in text
    assert "unreadable to uid" not in text and "not writable by uid" not in text
    # The filestore's bits are its directory's alone: no recursion.
    assert fix_commands(_fix_line(text)) == {
        "chmod u+r": ["/m/.runtime/secrets/jwt_secret_key.txt"],
        "chmod u+rwx": ["/data/up loads", "/m/logs"],
    }


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_build_report_says_which_paths_their_own_bits_close_too(
    monkeypatch, tmp_path, fix_commands
):
    # A home another user made, a secret at 0200 and the logs at 0555: the
    # report carries that their owner's own bits are closed, and the fix gives
    # them back with the chown.
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_GID", os.getgid() + 1)
    secrets = tmp_path / ".runtime" / "secrets"
    secrets.mkdir(parents=True)
    secrets.chmod(0o755)
    closed = secrets / "postgres_password.txt"
    closed.write_text("x\n")
    closed.chmod(0o200)
    shut = secrets / "jwt_secret_key.txt"
    shut.write_text("x\n")
    shut.chmod(0o600)
    logs = tmp_path / ".runtime" / "env" / "default" / "logs"
    logs.mkdir(parents=True)
    logs.chmod(0o555)
    try:
        report = doctor.build_report(
            mascope_path=str(tmp_path),
            container_specs=[],
            versioned_specs=[],
            expected_version=None,
            disk_specs=[],
            backups_dir=tmp_path / "backups",
            min_free_gb=1.0,
            systemd_dir=tmp_path / "systemd",
        )
    finally:
        logs.chmod(0o755)
    uid = os.getuid()
    assert report.secrets_unreadable == [
        doctor.UnreadableSecret(str(closed), uid, True),
        doctor.UnreadableSecret(str(shut), uid, False),
    ]
    assert [d for d in report.dirs_unwritable if d.path == str(logs)] == [
        doctor.UnwritableDir(str(logs), uid, False, True)
    ]
    commands = fix_commands(_fix_line(doctor.format_text(report)))
    assert commands["chmod u+r"] == [str(closed)]
    assert str(logs) in commands["chmod u+rwx"]


def test_closed_paths_of_another_uid_get_their_bits_with_the_chown(fix_commands):
    report = _healthy_report()
    report.secrets_unreadable = [
        doctor.UnreadableSecret("/m/.runtime/secrets/postgres_password.txt", 1001),
        doctor.UnreadableSecret("/m/.runtime/secrets/jwt_secret_key.txt", 1001, True),
    ]
    report.dirs_unwritable = [
        doctor.UnwritableDir("/data/up loads", 1001, True, True),
        doctor.UnwritableDir("/m/logs", 1001, False),
    ]
    text = doctor.format_text(report)
    assert (
        "Secrets  postgres_password.txt owned by uid 1001, unreadable to uid 1000 "
        "the published images run as  UNREADABLE\n"
    ) in text
    assert (
        "jwt_secret_key.txt owned by uid 1001, unreadable to uid 1000 the "
        "published images run as, and whose own permission bits withhold the "
        "read too  UNREADABLE\n"
    ) in text
    assert (
        "/m/logs owned by uid 1001, not writable by uid 1000 the published "
        "images run as  UNWRITABLE\n"
    ) in text
    assert (
        "/data/up loads owned by uid 1001, not writable by uid 1000 the "
        "published images run as, and whose own permission bits withhold the "
        "write too  UNWRITABLE\n"
    ) in text
    fix = _fix_line(text)
    # The chown first, the filestore's recursive, its chmod of the directory.
    assert fix_commands(fix) == {
        "chown": [
            "/m/.runtime/secrets/postgres_password.txt",
            "/m/.runtime/secrets/jwt_secret_key.txt",
            "/m/logs",
        ],
        "chown -R": ["/data/up loads"],
        "chmod u+r": ["/m/.runtime/secrets/jwt_secret_key.txt"],
        "chmod u+rwx": ["/data/up loads"],
    }
    assert fix.index("chown") < fix.index("chmod")


def test_the_doctor_names_the_fix_init_and_up_name(warning_fix, fix_commands):
    # Paths of both owners at once: one fix line, the very command the
    # warning of `mascope init` and `mascope prod up` names.
    secrets_dir = "/srv/my home/.runtime/secrets"
    report = _healthy_report()
    report.secrets_unreadable = [
        doctor.UnreadableSecret(f"{secrets_dir}/postgres_password.txt", 1001),
        doctor.UnreadableSecret(f"{secrets_dir}/jwt_secret_key.txt", 1000),
    ]
    report.dirs_unwritable = [
        doctor.UnwritableDir("/data/up loads", 1001, True),
        doctor.UnwritableDir("/srv/my home/.runtime/env/default/logs", 1000, False),
        doctor.UnwritableDir("/srv/b", 1001, False),
    ]
    text = doctor.format_text(report)
    warning = doctor.init_cmd.image_owner_warning(
        Path(secrets_dir),
        [("postgres_password.txt", 1001, False), ("jwt_secret_key.txt", 1000, True)],
        [
            doctor.init_cmd.UnwritableDir(Path(d.path), d.owner_uid, d.recursive)
            for d in report.dirs_unwritable
        ],
    )
    assert _fix_line(text) == warning_fix(warning)
    assert set(fix_commands(_fix_line(text))) == {
        "chown",
        "chown -R",
        "chmod u+r",
        "chmod u+rwx",
    }
    assert text.count("fix: ") == 1
    assert "postgres_password.txt owned by uid 1001, unreadable" in text
    assert "jwt_secret_key.txt owned by uid 1000 the published images run as" in text


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_the_doctor_and_init_name_one_fix_for_one_home(
    monkeypatch, tmp_path, cli_runner, warning_fix, fix_commands
):
    # A home the images' uid made, one secret and one directory closed by
    # their own bits: the doctor's fix is the one init's warning names.
    monkeypatch.setattr(doctor, "_run", lambda cmd, **k: _completed(returncode=1))
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_UID", os.getuid())
    monkeypatch.setattr(doctor.init_cmd, "IMAGE_GID", os.getgid())
    home = (tmp_path / "my home").resolve()
    assert cli_runner.invoke(app, ["init", "--path", str(home)]).exit_code == 0
    secret = home / ".runtime" / "secrets" / "postgres_password.txt"
    logs = home / ".runtime" / "env" / "default" / "logs"
    # Not open to group or others, whatever the umask: not this test's case.
    secret.parent.chmod(0o700)
    secret.chmod(0o200)
    logs.chmod(0o555)
    try:
        init_result = cli_runner.invoke(app, ["init", "--path", str(home)])
        report = doctor.build_report(
            mascope_path=str(home),
            container_specs=[],
            versioned_specs=[],
            expected_version=None,
            disk_specs=[],
            backups_dir=tmp_path / "backups",
            min_free_gb=1.0,
            systemd_dir=tmp_path / "systemd",
        )
    finally:
        logs.chmod(0o755)
    fix = _fix_line(doctor.format_text(report))
    assert fix == warning_fix(init_result.stderr)
    assert fix_commands(fix) == {"chmod u+r": [str(secret)], "chmod u+rwx": [str(logs)]}


def test_a_unit_missing_its_script_is_attention():
    report = _healthy_report()
    report.units = [
        doctor.UnitScript("mascope-update.service", "/v/mascope-update.sh", "missing")
    ]
    assert report.ok is False and report.exit_code == 1
    text = doctor.format_text(report)
    assert text.startswith("[ATTENTION]")
    assert "mascope-update.service cannot find /v/mascope-update.sh  MISSING" in text


def test_format_text_shows_fill_rates_and_projection():
    report = _healthy_report()
    disk = report.disks[0]
    disk.rates = [doctor.FillRate(7, 6.99, 19.04), doctor.FillRate(30, 12.2, 17.5)]
    disk.days_to_full = 7.4
    disk.filling = True
    report.disks.append(doctor.DiskUsage("docker", "/y", 38.0, 40.0, False))

    text = doctor.format_text(report)
    assert text.startswith("[WARNING]")
    assert (
        "Disk     state 142 GiB / 61% free · +19.0 GiB/day (7d), "
        "+17.5 GiB/day (12d) · full in ~7 days  FILLING\n"
    ) in text
    # one row per filesystem, the second aligned under the first
    assert "\n         docker 38 GiB / 40% free\n" in text


def test_format_text_folds_paths_on_one_filesystem_into_one_row():
    report = _healthy_report()
    report.disks = [
        doctor.DiskUsage("state", "/m/.runtime", 142.0, 61.0, False, mount="/"),
        doctor.DiskUsage("filestore", "/data/fs", 12.0, 3.0, True, mount="/data"),
        doctor.DiskUsage("docker", "/var/lib/docker", 142.0, 61.0, False, mount="/"),
    ]
    text = doctor.format_text(report)
    assert "Disk     state, docker 142 GiB / 61% free\n" in text
    assert "\n         filestore 12 GiB / 3% free  LOW\n" in text


@pytest.mark.parametrize(
    "days, word",
    [
        (0.4, "<1 day"),
        (1.0, "~1 day"),
        (1.49, "~1 day"),
        (1.5, "~2 days"),
        (21.4, "~21 days"),
        (4000, ">10 years"),
    ],
)
def test_days_are_worded_as_disk_check_words_them(days, word):
    assert doctor._days_word(days) == word


def test_format_text_not_filling():
    report = _healthy_report()
    report.disks[0].rates = [doctor.FillRate(7, 7.0, -0.25)]
    assert "-0.2 GiB/day (7d) · not filling" in doctor.format_text(report)


def test_report_json_carries_fill_rates():
    report = _healthy_report()
    report.disks[0].rates = [doctor.FillRate(7, 7.0, 19.0)]
    report.disks[0].days_to_full = 7.4
    report.disks[0].mount = "/"
    disk = json.loads(json.dumps(report.to_dict()))["disks"][0]
    assert disk["rates"] == [{"window_days": 7, "span_days": 7.0, "gb_per_day": 19.0}]
    assert disk["days_to_full"] == 7.4 and disk["filling"] is False
    assert disk["mount"] == "/"


def _open_secrets(**kwargs):
    return doctor.SecretsStatus(
        "/m/.runtime/secrets",
        open_files=[
            doctor.OpenSecret("jwt_secret_key.txt", "0664", 1000, "karsa"),
            doctor.OpenSecret("postgres_password.txt", "0664", 1000, "karsa"),
        ],
        dir_mode="0775",
        dir_writable=True,
        **kwargs,
    )


def test_an_open_secret_makes_the_report_unhealthy():
    # A job's uid in the backend container could read the database password:
    # attention, not a warning, so the rollout and the monitor both stop on it.
    report = _healthy_report()
    report.secrets_open = _open_secrets(backend_uid=1000)
    assert report.ok is False and report.exit_code == 1
    dumped = json.loads(json.dumps(report.to_dict()))["secrets_open"]
    assert dumped["ok"] is False and dumped["dir_writable"] is True
    assert dumped["fix"].startswith("cd /m/.runtime/secrets && chmod 600 ")


def test_format_text_names_the_open_secrets_and_the_fix():
    report = _healthy_report()
    report.secrets_open = _open_secrets(backend_uid=1000)
    text = doctor.format_text(report)
    assert text.startswith("[ATTENTION]")
    assert (
        "\nSecrets  OPEN to group/others · jwt_secret_key.txt 0664, "
        "postgres_password.txt 0664, directory 0775\n"
        "         fix, as karsa: cd /m/.runtime/secrets && chmod 600 "
        "jwt_secret_key.txt postgres_password.txt && chmod go-w ."
    ) in text
    assert "must be owned by the uid" not in text


def test_format_text_warns_of_the_owner_when_the_backend_uid_is_unknown():
    report = _healthy_report()
    report.secrets_open = _open_secrets()
    text = doctor.format_text(report)
    assert "must be owned by the uid its image runs as" in text


def test_format_text_runs_a_chown_fix_as_root():
    report = _healthy_report()
    report.secrets_open = _open_secrets(
        backend_uid=1001, need_chown=["jwt_secret_key.txt", "postgres_password.txt"]
    )
    assert (
        "fix, as root: cd /m/.runtime/secrets && sudo chown 1001 "
        "jwt_secret_key.txt postgres_password.txt && sudo chmod 600 "
    ) in doctor.format_text(report)


def test_format_text_says_when_the_secrets_were_not_checked():
    report = _healthy_report()
    report.secrets_open = doctor.SecretsStatus("/x", skipped="no secrets directory")
    text = doctor.format_text(report)
    assert text.startswith("[OK]")
    assert (
        "Secrets  readable by uid 1000, its directories writable · modes not "
        "checked (no secrets directory)"
    ) in text


def test_format_text_spells_out_drift():
    report = _healthy_report()
    report.versions.running[0].tag = "latest"
    text = doctor.format_text(report)
    assert "DRIFT" in text and "v1.6.1" in text and "backend latest" in text


# --- command wiring ---


def test_doctor_command_exit_ok(monkeypatch, cli_runner):
    monkeypatch.setattr(
        prod_main.prod_doctor, "build_report", lambda **k: _healthy_report()
    )
    result = cli_runner.invoke(prod_main.prod_app, ["doctor"])
    assert result.exit_code == 0
    assert "[OK]" in result.stdout


def test_doctor_command_exit_attention(monkeypatch, cli_runner):
    report = _healthy_report()
    report.disks[0].low = True
    monkeypatch.setattr(prod_main.prod_doctor, "build_report", lambda **k: report)
    result = cli_runner.invoke(prod_main.prod_app, ["doctor"])
    assert result.exit_code == 1
    assert "ATTENTION" in result.stdout


def test_doctor_command_exits_3_for_a_filling_disk(monkeypatch, cli_runner):
    report = _healthy_report()
    report.disks[0].filling = True
    monkeypatch.setattr(prod_main.prod_doctor, "build_report", lambda **k: report)
    result = cli_runner.invoke(prod_main.prod_app, ["doctor"])
    assert result.exit_code == 3
    assert "[WARNING]" in result.stdout and "FILLING" in result.stdout


def test_doctor_command_reads_the_disk_check_history(
    monkeypatch, cli_runner, mascope_home
):
    seen = {}

    def fake_build_report(**kwargs):
        seen.update(kwargs)
        return _healthy_report()

    monkeypatch.setenv("MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR", "3")
    monkeypatch.setattr(prod_main.prod_doctor, "build_report", fake_build_report)
    result = cli_runner.invoke(prod_main.prod_app, ["doctor"])
    assert result.exit_code == 0
    history = mascope_home / ".runtime" / "disk-check" / "history.tsv"
    assert seen["disk_history"] == history
    assert seen["min_days_to_floor"] == 3.0
    # The filestore is measured on its own: it may be a volume of its own.
    labels = [label for label, _ in seen["disk_specs"]]
    assert labels == ["state", "filestore", "docker"]
    filestore = dict(seen["disk_specs"])["filestore"]
    assert filestore == Path(prod_main.runtime.meta.filestore)
    assert seen["secrets_dir"] == mascope_home / ".runtime" / "secrets"
    assert seen["backend_container"] == dict(seen["container_specs"])["backend"]


def test_doctor_command_checks_the_running_envs_directories(monkeypatch, cli_runner):
    # The directories the images write to are the stack's env's and its
    # filestore wherever that is, as compose mounts them.
    seen = {}

    def fake_build_report(**kwargs):
        seen.update(kwargs)
        return _healthy_report()

    monkeypatch.setattr(prod_main.prod_doctor, "build_report", fake_build_report)
    monkeypatch.setattr(prod_main.runtime.env, "name", "site1")
    cli_runner.invoke(prod_main.prod_app, ["doctor"])
    assert seen["env_name"] == "site1"
    assert seen["filestore"] == Path(prod_main.runtime.meta.filestore)
    assert seen["filestore"].parent.name == "site1"


def test_doctor_command_json(monkeypatch, cli_runner):
    monkeypatch.setattr(
        prod_main.prod_doctor, "build_report", lambda **k: _healthy_report()
    )
    result = cli_runner.invoke(prod_main.prod_app, ["doctor", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["ok"] is True and payload["images"]["count"] == 11


def test_doctor_reports_drift_from_a_wheel_installs_cli_release(
    monkeypatch, cli_runner, tmp_path
):
    """The CLI's release is what a wheel install's next `up` deploys: DRIFT.

    After the CLI is upgraded and before the `prod up` that applies it, the
    containers still run the previous release, which doctor has to say rather
    than compare them with `latest` or with what ran last.
    """
    prod_main.runtime.full_config  # noqa: B018 - built before MASCOPE_PATH moves
    monkeypatch.setenv("MASCOPE_PATH", str(tmp_path))
    monkeypatch.setattr(prod_main.mascope_release, "RELEASE", "v1.12.0")
    prod_main.deployed_release.save(str(tmp_path), "v1.11.0")
    monkeypatch.setattr(
        doctor,
        "_run",
        lambda cmd: _completed(
            stdout="ghcr.io/ultra-trace-systems/mascope/backend:v1.11.0\n"
        ),
    )

    def fake_build_report(**kwargs):
        report = _healthy_report()
        report.versions = doctor.version_status(
            kwargs["expected_version"], kwargs["versioned_specs"][:1]
        )
        return report

    monkeypatch.setattr(prod_main.prod_doctor, "build_report", fake_build_report)

    result = cli_runner.invoke(prod_main.prod_app, ["doctor"])

    assert result.exit_code == 1
    assert "backend v1.11.0  DRIFT (this deployment deploys v1.12.0)" in result.stdout
