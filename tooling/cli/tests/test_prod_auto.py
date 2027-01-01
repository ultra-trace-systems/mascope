"""
Tests for the unattended updater (`mascope prod update --auto`).

Pure helpers (window, pending-state, health polling, discovery seams) are
tested directly; the `_auto` orchestration is tested through main.py with the
seams stubbed, asserting the control flow and exit codes for each
classification and window state.
"""

import datetime
import importlib
import inspect
import json
import os
import re
import subprocess
import urllib.error
from pathlib import Path

import pytest
import typer
import yaml

import mascope_cli
import mascope_cli.cmd.prod.auto_update as au


prod_main = importlib.import_module("mascope_cli.cmd.prod.main")

DATA_DIR = Path(mascope_cli.__file__).resolve().parent / "data"

_HEAD = "abc123def456"


# --- parse_window / in_window ---


@pytest.mark.parametrize(
    "spec, expected",
    [(None, None), ("", None), ("2-5", (2, 5)), ("22-3", (22, 3))],
)
def test_parse_window(spec, expected):
    assert au.parse_window(spec) == expected


@pytest.mark.parametrize("spec", ["nope", "2-99", "-1-5", "2:5"])
def test_parse_window_invalid(spec):
    with pytest.raises(ValueError):
        au.parse_window(spec)


def _at(hour):
    return datetime.datetime(2026, 7, 7, hour, 0, 0)


def test_in_window_none_always_true():
    assert au.in_window(_at(4), None) is True


def test_in_window_normal():
    assert au.in_window(_at(3), (2, 5)) is True
    assert au.in_window(_at(5), (2, 5)) is False  # end exclusive
    assert au.in_window(_at(1), (2, 5)) is False


def test_in_window_wraps_midnight():
    win = (22, 3)
    assert au.in_window(_at(23), win) is True
    assert au.in_window(_at(1), win) is True
    assert au.in_window(_at(12), win) is False


# --- pending state ---


def test_record_load_clear_pending(tmp_path):
    root = str(tmp_path)
    assert au.load_pending(root) is None

    au.record_pending(root, "v1.3.0", _HEAD)
    loaded = au.load_pending(root)
    assert loaded.version == "v1.3.0"
    assert loaded.alembic_head == _HEAD

    au.clear_pending(root)
    assert au.load_pending(root) is None


def test_save_pending_is_atomic(tmp_path, monkeypatch):
    """
    A reader must never catch this write half-done.

    `load_pending` reports an unparseable file as "nothing pending", so a
    partial write would make a doctor cron overlapping an update silently
    forget a pending migration.
    """
    root = str(tmp_path)
    au.record_pending(root, "v1.3.0", _HEAD)
    state_path = au.update_dir(root) / "state.json"
    seen = []
    real_replace = os.replace

    def spy(src, dst):
        # What a concurrent reader would find just before the swap.
        seen.append(au.load_pending(root))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    au.record_pending(root, "v1.4.0", "def456abc123")
    monkeypatch.undo()

    assert [p.version for p in seen] == ["v1.3.0"]  # old file intact until swap
    assert au.load_pending(root).version == "v1.4.0"
    assert [p.name for p in state_path.parent.iterdir()] == ["state.json"]


def test_record_pending_preserves_first_seen(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setattr(au, "_now", lambda: datetime.datetime(2026, 7, 1, 0, 0, 0))
    first = au.record_pending(root, "v1.3.0", _HEAD)

    # Same version seen again later must keep the original first_seen_at.
    monkeypatch.setattr(au, "_now", lambda: datetime.datetime(2026, 7, 5, 0, 0, 0))
    again = au.record_pending(root, "v1.3.0", _HEAD)
    assert again.first_seen_at == first.first_seen_at

    # A different version resets the clock.
    newer = au.record_pending(root, "v1.4.0", "def456abc123")
    assert newer.first_seen_at != first.first_seen_at


# --- health polling ---


def test_wait_healthy_becomes_healthy(monkeypatch):
    statuses = iter(["starting", "starting", "healthy"])
    monkeypatch.setattr(au, "health_status", lambda c: next(statuses))
    monkeypatch.setattr(au, "_sleep", lambda s: None)
    assert au.wait_healthy("backend", timeout=60, interval=1) is True


# Before the suite's fixture stands in for it.
_lacks_healthcheck = au.lacks_healthcheck


@pytest.mark.parametrize(
    ("returncode", "stdout", "lacks"),
    [
        (0, "no\n", True),
        (0, "yes\n", False),
        (1, "", False),  # no such container: one to wait for, and report
    ],
)
def test_lacks_healthcheck(monkeypatch, returncode, stdout, lacks):
    commands = []

    def _run(cmd, **kwargs):
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(au, "_run", _run)

    assert _lacks_healthcheck("mascope_prod_frontend") is lacks
    assert commands[0][-1] == "mascope_prod_frontend"


def _seconds(duration: str) -> int:
    """A compose duration (``"300s"``, ``"1m30s"``) in seconds."""
    parts = re.findall(r"(\d+)([hms])", duration)
    assert "".join(n + unit for n, unit in parts) == duration, duration
    return sum(int(n) * {"h": 3600, "m": 60, "s": 1}[unit] for n, unit in parts)


@pytest.mark.parametrize("service", ["backend", "frontend"])
def test_the_wait_lasts_as_long_as_the_healthcheck(service):
    """The updater must not give up on a start the container still counts as
    starting: a first start that builds ions for a large library is slow, not
    broken, and the stack it waits on is the one the compose file describes."""
    compose = yaml.safe_load(
        (DATA_DIR / "docker-compose.yaml").read_text(encoding="utf-8")
    )
    check = compose["services"][service]["healthcheck"]
    window = _seconds(check.get("start_period", "0s")) + check["retries"] * _seconds(
        check["interval"]
    )

    assert inspect.signature(au.wait_healthy).parameters["timeout"].default >= window


def test_wait_healthy_times_out(monkeypatch):
    monkeypatch.setattr(au, "health_status", lambda c: "starting")
    monkeypatch.setattr(au, "_sleep", lambda s: None)
    # _now advances past the deadline immediately on the second read.
    times = iter(
        [datetime.datetime(2026, 7, 7, 0, 0, 0)] * 2
        + [datetime.datetime(2026, 7, 7, 1, 0, 0)] * 3
    )
    monkeypatch.setattr(au, "_now", lambda: next(times))
    assert au.wait_healthy("backend", timeout=1, interval=1) is False


# --- discovery seams (tokenless HTTPS) ---


def test_latest_release_tag(monkeypatch):
    monkeypatch.setattr(au, "_http_get_json", lambda url, **k: {"tag_name": "v1.4.0"})
    assert au.latest_release_tag("ultra-trace-systems/mascope") == "v1.4.0"


def test_latest_release_tag_failure(monkeypatch):
    def _boom(url, **k):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr(au, "_http_get_json", _boom)
    assert au.latest_release_tag("ultra-trace-systems/mascope") is None


def test_download_manifest(monkeypatch, tmp_path):
    monkeypatch.setattr(
        au,
        "_http_get_json",
        lambda url, **k: {
            "assets": [
                {
                    "name": au.MANIFEST_FILENAME,
                    "browser_download_url": "https://example.test/m.json",
                }
            ]
        },
    )

    def _fake_download(url, dest, **k):
        dest.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(au, "_http_download", _fake_download)
    path = au.download_manifest("ultra-trace-systems/mascope", "v1.4.0", tmp_path)
    assert path == tmp_path / au.MANIFEST_FILENAME


def test_download_manifest_no_asset(monkeypatch, tmp_path):
    # A release predating the manifest has no matching asset -> None (fallback).
    monkeypatch.setattr(au, "_http_get_json", lambda url, **k: {"assets": []})
    assert (
        au.download_manifest("ultra-trace-systems/mascope", "v1.2.0", tmp_path) is None
    )


def test_download_manifest_of_no_such_release(monkeypatch, tmp_path):
    def _missing(url, **k):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(au, "_http_get_json", _missing)
    assert (
        au.download_manifest("ultra-trace-systems/mascope", "v9.9.9", tmp_path) is None
    )


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("no network"),
        urllib.error.HTTPError("u", 403, "rate limit exceeded", {}, None),
        ValueError("not JSON"),
    ],
)
def test_download_manifest_that_cannot_read_the_release_raises(
    monkeypatch, tmp_path, error
):
    """Not knowing whether a release has a manifest is not "it has none"."""

    def _boom(url, **k):
        raise error

    monkeypatch.setattr(au, "_http_get_json", _boom)
    with pytest.raises(au.ManifestUnavailable):
        au.download_manifest("ultra-trace-systems/mascope", "v1.4.0", tmp_path)


def test_download_manifest_that_cannot_download_the_asset_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(
        au,
        "_http_get_json",
        lambda url, **k: {
            "assets": [
                {
                    "name": au.MANIFEST_FILENAME,
                    "browser_download_url": "https://example.test/m.json",
                }
            ]
        },
    )

    def _boom(url, dest, **k):
        raise urllib.error.URLError("connection reset")

    monkeypatch.setattr(au, "_http_download", _boom)
    with pytest.raises(au.ManifestUnavailable, match="connection reset"):
        au.download_manifest("ultra-trace-systems/mascope", "v1.4.0", tmp_path)


# --- _auto orchestration ---


def _plan(classification, target="v1.4.0"):
    return prod_main.preflight.UpdatePlan(
        target=target,
        classification=classification,
        image_changed=True,
        migration_pending=classification == "migration-update",
        current_revision="000000aaaaaa",
        target_revision=_HEAD,
    )


@pytest.fixture
def auto_env(monkeypatch, tmp_path):
    """Baseline stubs: stack up, latest release resolvable, no manifest."""
    monkeypatch.setattr(prod_main, "is_container_running", lambda mode: True)
    monkeypatch.setattr(
        prod_main.auto_update, "latest_release_tag", lambda repo: "v1.4.0"
    )
    monkeypatch.setattr(
        prod_main.auto_update, "download_manifest", lambda *a, **k: None
    )
    monkeypatch.setattr(prod_main.auto_update, "record_status", lambda *a, **k: None)
    # Disk guard and post-deploy prune shell out to docker; keep them inert here
    # (they have their own tests) so the orchestration tests stay hermetic.
    monkeypatch.setattr(prod_main.auto_update, "disk_precheck", lambda: None)
    monkeypatch.setattr(prod_main, "_prune_images", lambda: None)
    # The updater's state lands under MASCOPE_PATH: keep it out of the shared
    # test home, where one test's recorded failure would hold the next's update.
    # Build the runtime singleton first: built from the empty temp dir, its
    # config would not load.
    prod_main.runtime.full_config  # noqa: B018
    monkeypatch.setenv("MASCOPE_PATH", str(tmp_path))
    monkeypatch.delenv("MASCOPE_UPDATE_WINDOW", raising=False)
    # The updater as a checkout install runs it: the temp home is no checkout,
    # which would make it a wheel install's, deploying only its CLI's release
    # (that hand-over is tested in test_prod_wheel_release.py).
    monkeypatch.setattr(prod_main, "_is_wheel_install", lambda *a, **k: False)
    return monkeypatch


def test_auto_up_to_date_clears_pending(auto_env):
    cleared = []
    auto_env.setattr(
        prod_main.auto_update, "clear_pending", lambda p: cleared.append(p)
    )
    auto_env.setattr(prod_main.preflight, "build_plan", lambda **k: _plan("up-to-date"))

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_OK
    assert cleared


def test_auto_migration_records_and_exits_pending(auto_env):
    recorded = {}

    def _record(path, version, head):
        recorded["v"] = version
        # first_seen_at must be "now" so the grace period can never have
        # elapsed, whatever the real date is when the test runs.
        return au.PendingUpdate(version, head, au._now().isoformat())

    auto_env.setattr(prod_main.auto_update, "record_pending", _record)
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("migration-update")
    )

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_MIGRATION_PENDING
    assert recorded["v"] == "v1.4.0"


def test_auto_fast_update_in_window_applies(auto_env):
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("fast-update")
    )
    auto_env.setattr(prod_main.auto_update, "in_window", lambda now, window: True)
    auto_env.setattr(prod_main.auto_update, "wait_healthy", lambda c: True)
    auto_env.setattr(prod_main.auto_update, "clear_pending", lambda p: None)
    auto_env.setattr(prod_main, "check_data_dirs", lambda mode: None)
    applied = []
    auto_env.setattr(prod_main, "_run_compose", lambda args: applied.append(args))

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_OK
    assert ["up", "--detach"] in applied  # the stack was restarted


def test_auto_fast_update_out_of_window_does_not_apply(auto_env):
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("fast-update")
    )
    auto_env.setattr(prod_main.auto_update, "in_window", lambda now, window: False)

    def _fail(args):
        raise AssertionError("must not apply outside the window")

    auto_env.setattr(prod_main, "_run_compose", _fail)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_OK


def test_auto_fast_update_unhealthy_errors(auto_env):
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("fast-update")
    )
    auto_env.setattr(prod_main.auto_update, "in_window", lambda now, window: True)
    auto_env.setattr(prod_main.auto_update, "wait_healthy", lambda c: False)
    auto_env.setattr(prod_main, "check_data_dirs", lambda mode: None)
    auto_env.setattr(prod_main, "_run_compose", lambda args: None)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_ERROR


def test_auto_discovery_failure_errors(auto_env):
    auto_env.setattr(prod_main.auto_update, "latest_release_tag", lambda repo: None)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_ERROR


def test_auto_requires_running_postgres(auto_env):
    auto_env.setattr(prod_main, "is_container_running", lambda mode: False)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_ERROR


def test_auto_bad_window_errors(auto_env):
    auto_env.setenv("MASCOPE_UPDATE_WINDOW", "not-a-window")

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_ERROR


def test_auto_low_disk_aborts_before_pull(auto_env):
    """A low disk stops --auto before build_plan pulls anything."""
    auto_env.setattr(
        prod_main.auto_update, "disk_precheck", lambda: "only 1.0 GiB free"
    )

    def _fail(**k):
        raise AssertionError("must not pull/classify when disk is low")

    auto_env.setattr(prod_main.preflight, "build_plan", _fail)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)
    assert e.value.exit_code == au.AUTO_ERROR


def test_auto_uses_manifest_head_when_available(auto_env, tmp_path):
    manifest = tmp_path / au.MANIFEST_FILENAME
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "app_version": "v1.4.0",
                "alembic_head": _HEAD,
                "generated_at": "2026-07-07T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    auto_env.setattr(
        prod_main.auto_update, "download_manifest", lambda *a, **k: manifest
    )

    seen = {}

    def _build_plan(**kwargs):
        seen["target_head"] = kwargs.get("target_head")
        return _plan("up-to-date")

    auto_env.setattr(prod_main.preflight, "build_plan", _build_plan)
    auto_env.setattr(prod_main.auto_update, "clear_pending", lambda p: None)

    with pytest.raises(typer.Exit):
        prod_main._auto(pull=True)
    assert seen["target_head"] == _HEAD


# --- an unattended update only ever moves forward ---


def test_auto_refuses_to_move_a_prerelease_pilot_backwards(auto_env):
    # `releases/latest` excludes pre-releases, so a site piloting a candidate
    # resolves a target BEHIND it. Nothing further down orders the two -
    # preflight classifies on inequality of the Alembic head and the image
    # digest - so the older release would read as a pending update and be
    # applied: the pilot reverted, or the stack booted on images whose
    # migrations do not know the revision the candidate already wrote.
    auto_env.setattr(prod_main, "_deploy_version", lambda: "v2.0.0-rc.1")
    cleared = []
    auto_env.setattr(
        prod_main.auto_update, "clear_pending", lambda p: cleared.append(p)
    )

    def _never(**kwargs):
        raise AssertionError("classified an older release as an update")

    auto_env.setattr(prod_main.preflight, "build_plan", _never)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)

    assert e.value.exit_code == au.AUTO_OK
    assert cleared


def test_auto_still_updates_a_deployment_already_named_the_newest_release(auto_env):
    # Equality is not "nothing to do". `_deploy_version` reports what a boot
    # would deploy, not what is running, so a checkout moved to v1.4.0 whose
    # containers still run the release before it reads as equal here while a
    # real update is outstanding - exactly the drift `prod doctor` reports.
    # Only preflight compares image digests and the applied revision, so
    # equality must reach it.
    auto_env.setattr(prod_main, "_deploy_version", lambda: "v1.4.0")
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("fast-update")
    )
    auto_env.setattr(prod_main.auto_update, "in_window", lambda now, window: True)
    auto_env.setattr(prod_main.auto_update, "wait_healthy", lambda c: True)
    auto_env.setattr(prod_main.auto_update, "clear_pending", lambda p: None)
    auto_env.setattr(prod_main, "check_data_dirs", lambda mode: None)
    applied = []
    auto_env.setattr(prod_main, "_run_compose", lambda args: applied.append(args))

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)

    assert e.value.exit_code == au.AUTO_OK
    assert ["up", "--detach"] in applied  # the outstanding update was applied


def test_auto_applies_the_release_a_candidate_was_a_candidate_for(auto_env):
    # The other side of the same comparison: v1.4.0 does not supersede
    # v1.4.0-rc.1, so the pilot graduates by itself when the real release
    # ships, with no operator step.
    auto_env.setattr(prod_main, "_deploy_version", lambda: "v1.4.0-rc.1")
    auto_env.setattr(
        prod_main.preflight, "build_plan", lambda **k: _plan("fast-update")
    )
    auto_env.setattr(prod_main.auto_update, "in_window", lambda now, window: True)
    auto_env.setattr(prod_main.auto_update, "wait_healthy", lambda c: True)
    applied = []
    auto_env.setattr(
        prod_main, "_run_compose", lambda *a, **k: applied.append(a) or None
    )
    auto_env.setattr(prod_main, "_align_checkout", lambda *a, **k: None)
    auto_env.setattr(prod_main.auto_update, "clear_pending", lambda p: None)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)

    assert e.value.exit_code == au.AUTO_OK
    assert applied


def test_auto_still_updates_a_latest_deployment(auto_env):
    # The guard must not touch the ordinary case: `latest` is not a release
    # tag, so a plain master deployment is compared against nothing.
    auto_env.setattr(prod_main, "_deploy_version", lambda: "latest")
    auto_env.setattr(prod_main.preflight, "build_plan", lambda **k: _plan("up-to-date"))
    auto_env.setattr(prod_main.auto_update, "clear_pending", lambda p: None)

    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=True)

    assert e.value.exit_code == au.AUTO_OK
