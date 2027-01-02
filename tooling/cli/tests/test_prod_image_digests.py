"""
Tests for holding the pulled images against the release manifest's digests.

A release tag can be moved to another image after the release was built; the
digest in the release manifest cannot follow it. Every update path refuses such
an image before it recreates a container and records the failed update. Docker
is a small fake that keeps what the code reads: where each tag points, each
image's registry digests and what each container was started from.
"""

import datetime
import http.client
import importlib
import json
import shutil
import subprocess

import pytest
import typer

import mascope_cli.cmd.prod.auto_update as au
import mascope_cli.cmd.prod.preflight as preflight
import mascope_cli.cmd.prod.release_manifest as rm


prod_main = importlib.import_module("mascope_cli.cmd.prod.main")

_HEAD = "abc123def456"
_OLD_HEAD = "000000aaaaaa"
_TAG = "v1.18.1"
_CANDIDATE = "v1.18.2-rc.1"
_BACKEND = prod_main._BACKEND_IMAGE
_FRONTEND = prod_main._FRONTEND_IMAGE
_BUILT = {_BACKEND: f"sha256:{'b' * 64}", _FRONTEND: f"sha256:{'f' * 64}"}
_MOVED = f"sha256:{'e' * 64}"
_CONTAINERS = {
    _BACKEND: "mascope_prod_backend",
    _FRONTEND: "mascope_prod_frontend",
}


# The real one: the `stack` fixture replaces it.
_DOWNLOAD = au.download_manifest


class FakeDocker:
    """The registry and the local docker, as far as an update reads them."""

    def __init__(self, running="v1.18.0"):
        self.registry = {
            f"{n}:{tag}": d for n, d in _BUILT.items() for tag in (_TAG, _CANDIDATE)
        }
        self.unreachable = ()  # image names whose pull fails
        self.tags = {}  # local NAME:TAG -> image id
        self.digests = {}  # image id -> RepoDigests
        # container -> (image id, the NAME:TAG it was started from)
        self.containers = {
            c: (f"id-old-{n}", f"{n}:{running}") for n, c in _CONTAINERS.items()
        }
        for image_id, ref in self.containers.values():
            self.tags[ref] = image_id
        self.revision = _HEAD
        self.broken = ()  # docker subcommands that fail
        self.takes = {}  # docker subcommand -> the seconds it needs

    def pull(self, image):
        if image.rpartition(":")[0] in self.unreachable:
            return False
        digest = self.registry[image]
        image_id = f"id-{digest}"
        self.tags[image] = image_id
        # Docker lists the names other repositories know the image by, too.
        self.digests[image_id] = [
            f"elsewhere/mirror@sha256:{'0' * 64}",
            f"{image.rpartition(':')[0]}@{digest}",
        ]
        return True

    def run(self, cmd, timeout=30):
        def answer(out, code=0):
            return subprocess.CompletedProcess(cmd, code, stdout=out, stderr="")

        words = cmd[1:]
        for subcommand, seconds in self.takes.items():
            if " ".join(words).startswith(subcommand) and seconds > timeout:
                raise subprocess.TimeoutExpired(cmd, timeout)
        if words[0] in self.broken:
            return answer("", 1)
        if words[:2] == ["image", "inspect"]:
            image_id = self.tags.get(words[-1])
            if image_id is None:
                return answer("", 1)
            if words[3] == "{{.Id}}":
                return answer(image_id + "\n")
            assert words[3] == "{{json .RepoDigests}}"
            return answer(json.dumps(self.digests.get(image_id)) + "\n")
        if words[0] == "inspect":
            if words[-1] not in self.containers:
                return answer("", 1)
            image_id, ref = self.containers[words[-1]]
            if words[2] == "{{.Image}}":
                return answer(image_id + "\n")
            assert words[2] == "{{.Image}} {{.Config.Image}}"
            return answer(f"{image_id} {ref}\n")
        if words[0] == "tag":
            self.tags[words[2]] = words[1]
            return answer("")
        if words[:2] == ["image", "rm"]:
            del self.tags[words[2]]
            return answer("")
        if words[0] == "exec":
            return answer(self.revision + "\n")
        raise AssertionError(cmd)


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(preflight, "_run", fake.run)
    monkeypatch.setattr(preflight, "pull_image", fake.pull)
    return fake


@pytest.fixture
def stack(monkeypatch, docker, mascope_home):
    """
    An update of a checkout install from v1.18.0 to v1.18.1, docker faked.

    ``stack.compose`` lists the compose calls, ``stack.errors`` the errors
    logged, and ``stack.manifest`` is what the release publishes.
    """
    root = str(mascope_home)
    stack = monkeypatch
    stack.docker = docker
    stack.root = root
    stack.compose, stack.errors, stack.warnings = [], [], []
    stack.infos = []
    stack.manifest = {
        "schema_version": 1,
        "app_version": _TAG,
        "alembic_head": _HEAD,
        "images": dict(_BUILT),
    }
    stack.fetched = []

    def download(repo, tag, dest_dir):
        stack.fetched.append(tag)
        if stack.manifest is None:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = dest_dir / rm.MANIFEST_FILENAME
        path.write_text(json.dumps(stack.manifest), encoding="utf-8")
        return path

    def compose(args, building=False):
        stack.compose.append(args[0])
        if args[0] == "pull":
            tag = prod_main.os.environ.get("MASCOPE_VERSION", _TAG)
            tag = _TAG if tag == "latest" else tag
            # Every image is pulled, and one failure fails the command.
            if not all([docker.pull(f"{name}:{tag}") for name in _CONTAINERS]):
                raise typer.Exit(18)

    monkeypatch.setattr(au, "download_manifest", download)
    monkeypatch.setattr(au, "latest_release_tag", lambda repo: _TAG)
    monkeypatch.setattr(au, "_now", lambda: datetime.datetime(2026, 7, 20, 3))
    monkeypatch.setattr(prod_main, "_run_compose", compose)
    monkeypatch.setattr(prod_main, "is_container_running", lambda mode: True)
    monkeypatch.setattr(prod_main, "check_data_dirs", lambda mode: None)
    monkeypatch.setattr(prod_main, "_abort_if_low_disk", lambda **k: None)
    monkeypatch.setattr(prod_main, "_prune_images", lambda: None)
    monkeypatch.setattr(prod_main, "_align_checkout", lambda *a: None)
    monkeypatch.setattr(prod_main, "_record_deployed", lambda *a: None)
    monkeypatch.setattr(prod_main, "_warn_if_cli_stale", lambda **k: None)
    monkeypatch.setattr(prod_main, "_is_wheel_install", lambda *a, **k: False)
    monkeypatch.setattr(prod_main.runtime, "parse_version", lambda **k: "v1.18.0")
    monkeypatch.setattr(prod_main.runtime.logger, "error", stack.errors.append)
    monkeypatch.setattr(prod_main.runtime.logger, "warning", stack.warnings.append)
    monkeypatch.setattr(prod_main.runtime.logger, "info", stack.infos.append)
    monkeypatch.delenv("MASCOPE_UPDATE_WINDOW", raising=False)
    monkeypatch.delenv("MASCOPE_UPDATE_GRACE_DAYS", raising=False)
    monkeypatch.delenv("MASCOPE_UPDATE_REPO", raising=False)
    shutil.rmtree(au.update_dir(root), ignore_errors=True)
    yield stack
    shutil.rmtree(au.update_dir(root), ignore_errors=True)


def _move_tag(stack, name=_BACKEND):
    stack.docker.registry[f"{name}:{_TAG}"] = _MOVED


def _auto(stack, *, pull=True):
    """One unattended run; returns (exit code, the compose calls it made)."""
    stack.compose.clear()
    with pytest.raises(typer.Exit) as e:
        prod_main._auto(pull=pull)
    return e.value.exit_code, list(stack.compose)


def _status(stack):
    return (au.update_dir(stack.root) / "status.log").read_text(encoding="utf-8")


def _by_hand(cli_runner, *args):
    return cli_runner.invoke(prod_main.prod_app, ["update", *args])


# --- the unattended update ---


def test_auto_applies_images_that_match(stack):
    assert _auto(stack) == (au.AUTO_OK, ["pull", "up", "ps"])
    assert au.load_pending(stack.root) is None
    assert stack.warnings == []


@pytest.mark.parametrize("name", [_BACKEND, _FRONTEND])
@pytest.mark.parametrize(
    ("revision", "kind"), [(_HEAD, "fast"), (_OLD_HEAD, "migration")]
)
def test_auto_refuses_a_moved_tag_and_holds_it(stack, name, revision, kind):
    _move_tag(stack, name)
    stack.docker.revision = revision

    assert _auto(stack) == (au.AUTO_ERROR, [])

    pending = au.load_pending(stack.root)
    assert (pending.version, pending.kind) == (_TAG, kind)
    assert pending.alembic_head == _HEAD
    assert pending.failed_at == "2026-07-20T03:00:00"
    (error,) = stack.errors
    assert error.startswith(f"{kind.capitalize()} update to {_TAG} refused: {name}:")
    assert _MOVED in error and _BUILT[name] in error
    assert "already runs it" not in error
    assert f"--auto holds {_TAG}" in error
    assert error in _status(stack)

    # Held the next night, and a confirm does not get it past the check.
    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "not applying it again" in stack.errors[-1]
    with pytest.raises(typer.Exit):
        prod_main._manage_pending(confirm=True, snooze=None)
    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "refused" in stack.errors[-1]

    # The tag is put right, and the operator confirms: applied.
    stack.docker.registry[f"{name}:{_TAG}"] = _BUILT[name]
    with pytest.raises(typer.Exit):
        prod_main._manage_pending(confirm=True, snooze=None)
    assert _auto(stack) == (au.AUTO_OK, ["pull", "up", "ps"])


@pytest.mark.parametrize(
    ("revision", "quiet"),
    [(_HEAD, au.AUTO_OK), (_OLD_HEAD, au.AUTO_MIGRATION_PENDING)],
)
def test_a_snooze_quiets_a_refused_release(stack, revision, quiet):
    _move_tag(stack)
    stack.docker.revision = revision
    _auto(stack)
    au.snooze_pending(stack.root, 3)
    stack.errors.clear()

    assert _auto(stack) == (quiet, [])
    assert stack.errors == []


def test_auto_refuses_before_the_window_and_before_any_grace(stack):
    """The preflight's pull moves the tag at any hour, so it is checked then."""
    stack.setenv("MASCOPE_UPDATE_WINDOW", "5-6")
    _move_tag(stack)

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert au.load_pending(stack.root).failed_at


def test_auto_without_the_preflights_pull_checks_what_it_applies(stack):
    """The target is not on this host yet: no image is no mismatch."""
    assert _auto(stack, pull=False) == (au.AUTO_OK, ["pull", "up", "ps"])

    _move_tag(stack)
    assert _auto(stack, pull=False) == (au.AUTO_ERROR, ["pull"])


def test_auto_refuses_before_handing_over_to_another_cli(stack):
    """The release's CLI would start the refused image at the next boot."""
    stack.setattr(prod_main, "_is_wheel_install", lambda *a, **k: True)
    stack.setattr(prod_main.mascope_release, "RELEASE", "v1.18.0")
    stack.setattr(prod_main, "_deploy_version", lambda: "v1.18.0")
    stack.manifest["cli_version"] = "2026.11.2"
    _move_tag(stack)

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert not au.cli_handover_path(stack.root).exists()


def test_a_tag_moved_between_the_two_pulls_is_refused(stack):
    """The apply pulls again, and what that fetched is what would start."""
    classify = preflight.build_plan

    def then_move(**kwargs):
        plan = classify(**kwargs)
        _move_tag(stack)
        return plan

    stack.setattr(preflight, "build_plan", then_move)

    # The first check passes on the images built; the tag moves after it.
    check = preflight.refused_images
    calls = []

    def checked(images, digests):
        calls.append(check(images, digests))
        return calls[-1]

    stack.setattr(preflight, "refused_images", checked)

    assert _auto(stack) == (au.AUTO_ERROR, ["pull"])
    assert calls[0] == [] and len(calls[1]) == 1
    pending = au.load_pending(stack.root)
    assert (pending.version, pending.kind) == (_TAG, "fast")
    assert pending.failed_at


def test_a_confirmed_migration_is_checked_where_it_is_applied(stack):
    """As above, for the migration branch's own call."""
    stack.docker.revision = _OLD_HEAD
    au.record_pending(stack.root, _TAG, _HEAD)
    au.confirm_pending(stack.root)
    classify = preflight.build_plan
    answers = iter([[], None])
    check = preflight.refused_images
    stack.setattr(
        preflight,
        "refused_images",
        lambda *a: [] if next(answers) == [] else check(*a),
    )
    stack.setattr(
        preflight, "build_plan", lambda **k: (classify(**k), _move_tag(stack))[0]
    )

    assert _auto(stack) == (au.AUTO_ERROR, ["pull"])
    pending = au.load_pending(stack.root)
    assert pending.kind == "migration" and pending.failed_at


def test_auto_says_when_the_moved_image_already_runs(stack):
    """Nothing is left to apply, and it is reported all the same."""
    _move_tag(stack)
    for name, container in _CONTAINERS.items():
        stack.docker.pull(f"{name}:{_TAG}")
        stack.docker.containers[container] = (
            stack.docker.tags[f"{name}:{_TAG}"],
            f"{name}:{_TAG}",
        )

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "its container already runs it" in stack.errors[-1]
    _auto(stack)
    assert "held while this deployment still runs it" in stack.errors[-1]


@pytest.mark.parametrize("images", [..., None, {}])
def test_a_manifest_without_digests_updates_as_before(stack, cli_runner, images):
    _move_tag(stack)
    if images is ...:
        del stack.manifest["images"]
    else:
        stack.manifest["images"] = images

    assert _auto(stack) == (au.AUTO_OK, ["pull", "up", "ps"])
    assert stack.warnings == []
    stack.compose.clear()
    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0
    assert stack.compose == ["pull", "up", "ps"]


def test_a_manifest_without_digests_asks_docker_nothing_new(stack, cli_runner):
    del stack.manifest["images"]
    stack.docker.takes = {"image inspect": 3600}

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0


def test_a_manifest_naming_only_one_image_refuses_the_other(stack):
    del stack.manifest["images"][_FRONTEND]

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert f"{_FRONTEND}:{_TAG} is {_BUILT[_FRONTEND]}" in stack.errors[0]
    assert "names no digest for it" in stack.errors[0]


def test_an_image_without_a_registry_digest_is_refused(stack):
    stack.setattr(stack.docker, "digests", {})
    stack.setattr(preflight, "_image_digests", lambda image: [])

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "an image without a registry digest" in stack.errors[0]


# --- the manual update ---


def test_an_update_by_hand_applies_images_that_match(stack, cli_runner):
    result = _by_hand(cli_runner, "--version", _TAG)

    assert result.exit_code == 0, result.output
    assert stack.compose == ["pull", "up", "ps"]
    assert stack.fetched == [_TAG]


@pytest.mark.parametrize(
    ("revision", "kind"), [(_HEAD, "fast"), (_OLD_HEAD, "migration")]
)
def test_an_update_by_hand_refuses_a_moved_tag(stack, cli_runner, revision, kind):
    _move_tag(stack)
    stack.docker.revision = revision

    result = _by_hand(cli_runner, "--version", _TAG)

    assert result.exit_code == 1
    assert stack.compose == ["pull"]
    pending = au.load_pending(stack.root)
    assert (pending.version, pending.kind) == (_TAG, kind)
    assert pending.alembic_head == _HEAD
    assert pending.failed_at
    assert "No container was recreated" in stack.errors[0]
    # The timer does not install it either.
    assert _auto(stack) == (au.AUTO_ERROR, [])


def test_a_refused_step_back_keeps_the_hold_on_the_newer_release(stack, cli_runner):
    """Losing it would have `--auto` install the newer, failed release again."""
    au.record_failure(stack.root, "v1.19.0", _HEAD, "migration")
    _move_tag(stack)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 1

    pending = au.load_pending(stack.root)
    assert pending.version == "v1.19.0" and pending.failed_at
    assert "--auto holds" not in stack.errors[0]


def test_a_refused_release_replaces_the_record_of_an_older_one(stack, cli_runner):
    au.record_failure(stack.root, "v1.18.0", _OLD_HEAD, "migration")
    _move_tag(stack)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 1

    pending = au.load_pending(stack.root)
    assert (pending.version, pending.kind) == (_TAG, "fast")
    assert pending.failed_at
    assert f"--auto holds {_TAG}" in stack.errors[0]
    assert _auto(stack) == (au.AUTO_ERROR, [])


def test_a_refused_candidate_keeps_the_hold_on_the_latest_release(stack, cli_runner):
    """`--auto` never installs a candidate; it would reinstall the failed release."""
    au.record_failure(stack.root, _TAG, _HEAD, "fast")
    stack.docker.registry[f"{_BACKEND}:{_CANDIDATE}"] = _MOVED

    stack.setenv("MASCOPE_VERSION", _CANDIDATE)
    stack.setenv("_MASCOPE_VERSION_PINNED", "1")
    assert _by_hand(cli_runner).exit_code == 1
    stack.delenv("MASCOPE_VERSION")
    stack.delenv("_MASCOPE_VERSION_PINNED")

    assert _CANDIDATE in stack.errors[0] and "--auto holds" not in stack.errors[0]
    pending = au.load_pending(stack.root)
    assert pending.version == _TAG and pending.failed_at
    assert _auto(stack) == (au.AUTO_ERROR, [])


def test_a_refused_candidate_is_not_recorded_as_held(stack, cli_runner):
    stack.docker.registry[f"{_BACKEND}:{_CANDIDATE}"] = _MOVED

    stack.setenv("MASCOPE_VERSION", _CANDIDATE)
    stack.setenv("_MASCOPE_VERSION_PINNED", "1")
    assert _by_hand(cli_runner).exit_code == 1

    assert au.load_pending(stack.root) is None
    assert stack.errors[0] in _status(stack)


def test_a_refusal_says_to_go_back_before_a_restart(stack, cli_runner):
    _move_tag(stack)
    _by_hand(cli_runner, "--version", _TAG)
    assert f"If its checkout or CLI was moved to {_TAG}" in stack.errors[0]
    assert "go back to the previous release's before a restart" in stack.errors[0]


def test_a_database_that_does_not_answer_still_leaves_the_record(stack, cli_runner):
    _move_tag(stack)
    stack.docker.takes = {"exec": 31}

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 1

    pending = au.load_pending(stack.root)
    assert pending.failed_at and pending.kind == "migration"


@pytest.mark.parametrize("seam", ["_http_get_json", "_http_download"])
def test_an_answer_cut_off_warns_and_updates(stack, cli_runner, seam):
    """`IncompleteRead` is an `HTTPException`, which is no `OSError`."""

    def cut_off(*a, **k):
        raise http.client.IncompleteRead(b"x", 10)

    asset = {"name": rm.MANIFEST_FILENAME, "browser_download_url": "https://x/m"}
    stack.setattr(au, "_http_get_json", lambda url, **k: {"assets": [asset]})
    stack.setattr(au, seam, cut_off)
    stack.setattr(au, "download_manifest", _DOWNLOAD)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0
    assert stack.compose == ["pull", "up", "ps"]
    assert "could not be fetched" in stack.warnings[0]


def test_a_manifest_that_is_not_utf8_warns_and_updates(stack, cli_runner, tmp_path):
    path = tmp_path / "m.json"
    path.write_bytes(b'{"app_version": "\xff"}')
    stack.setattr(au, "download_manifest", lambda *a: path)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0
    assert stack.compose == ["pull", "up", "ps"]
    assert "is invalid" in stack.warnings[0]


def test_a_manifest_that_cannot_be_fetched_warns_and_updates(stack, cli_runner):
    def unreachable(*a):
        raise au.ManifestUnavailable("no network")

    stack.setattr(au, "download_manifest", unreachable)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0
    assert stack.compose == ["pull", "up", "ps"]
    (warning,) = stack.warnings
    assert "could not be fetched (no network)" in warning
    assert "not checked" in warning


def test_an_unwritable_update_directory_warns_and_updates(stack, cli_runner):
    def read_only(*a):
        raise PermissionError("manifests")

    stack.setattr(au, "download_manifest", read_only)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 0
    assert "not checked" in stack.warnings[0]


def test_latest_has_no_manifest_to_fetch(stack, cli_runner):
    assert _by_hand(cli_runner, "--version", "latest").exit_code == 0
    assert stack.fetched == []


def test_the_manifest_comes_from_the_configured_repository(stack, cli_runner):
    repos = []
    stack.setattr(au, "download_manifest", lambda repo, *a: repos.append(repo))
    _by_hand(cli_runner, "--version", _TAG)
    stack.setenv("MASCOPE_UPDATE_REPO", "example/fork")
    _by_hand(cli_runner, "--version", _TAG)
    assert repos == [prod_main._DEFAULT_UPDATE_REPO, "example/fork"]


# --- docker or the database does not answer once the images are pulled ---

# The database's revision, and what a container runs.
_SLOW = pytest.mark.parametrize("slow", ["exec", "inspect"])


@_SLOW
@pytest.mark.parametrize("was_here", [False, True])
def test_auto_refuses_a_moved_tag_without_an_answer(stack, slow, was_here):
    _move_tag(stack)
    if was_here:
        stack.docker.pull(f"{_BACKEND}:{_TAG}")
    stack.docker.takes = {slow: 31}

    assert _auto(stack) == (au.AUTO_ERROR, [])

    unclassified, refused = stack.errors
    assert f"'docker {slow}' did not answer within 30 s" in unclassified
    assert "refused" in refused and _MOVED in refused
    pending = au.load_pending(stack.root)
    assert pending.version == _TAG and pending.failed_at


def test_auto_puts_the_tag_back_without_an_answer_of_the_database(stack):
    _run_the_release(stack)
    _move_tag(stack)
    stack.docker.takes = {"exec": 31}

    assert _auto(stack) == (au.AUTO_ERROR, [])

    assert stack.docker.tags[f"{_BACKEND}:{_TAG}"] == f"id-{_BUILT[_BACKEND]}"


@_SLOW
def test_auto_without_an_answer_holds_no_release_whose_images_match(stack, slow):
    stack.docker.takes = {slow: 31}

    assert _auto(stack) == (au.AUTO_ERROR, [])

    assert len(stack.errors) == 1
    assert au.load_pending(stack.root) is None
    stack.docker.takes = {}
    assert _auto(stack) == (au.AUTO_OK, ["pull", "up", "ps"])


@_SLOW
@pytest.mark.parametrize("was_here", [False, True])
def test_a_check_without_an_answer_reports_a_moved_image(
    stack, cli_runner, tmp_path, slow, was_here
):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(stack.manifest), encoding="utf-8")
    _move_tag(stack)
    if was_here:
        stack.docker.pull(f"{_BACKEND}:{_TAG}")
    stack.docker.takes = {slow: 31}

    result = _by_hand(cli_runner, "--check", "--manifest", str(path))

    assert result.exit_code == preflight.ERROR_EXIT_CODE
    assert "did not answer" in stack.errors[0]
    assert "would be refused" in stack.errors[1]


# --- a pull that fails halfway ---


def _run_the_release(stack):
    """Both containers run the images built for the release, under its tag."""
    for name, container in _CONTAINERS.items():
        stack.docker.pull(f"{name}:{_TAG}")
        image_id = stack.docker.tags[f"{name}:{_TAG}"]
        stack.docker.containers[container] = (image_id, f"{name}:{_TAG}")


@pytest.mark.parametrize(
    ("revision", "kind"), [(_HEAD, "fast"), (_OLD_HEAD, "migration")]
)
def test_auto_checks_what_a_failed_pull_fetched(stack, revision, kind):
    """The next boot would start the backend's moved tag."""
    _run_the_release(stack)
    stack.docker.revision = revision
    _move_tag(stack)
    stack.docker.unreachable = (_FRONTEND,)

    assert _auto(stack) == (au.AUTO_ERROR, [])

    assert stack.docker.tags[f"{_BACKEND}:{_TAG}"] == f"id-{_BUILT[_BACKEND]}"
    assert "Failed to pull image" in stack.errors[0]
    assert f"refused: {_BACKEND}:" in stack.errors[1]
    assert _FRONTEND not in stack.errors[1]
    pending = au.load_pending(stack.root)
    assert pending.failed_at and pending.kind == kind
    # Held the next night, when the same pull fails again.
    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "not applying it again" in stack.errors[-1]


def test_the_applys_failed_pull_is_checked_too(stack):
    _move_tag(stack)
    stack.docker.unreachable = (_FRONTEND,)

    assert _auto(stack, pull=False) == (au.AUTO_ERROR, ["pull"])

    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags
    assert au.load_pending(stack.root).failed_at


def test_a_failed_pull_by_hand_is_checked_too(stack, cli_runner):
    _move_tag(stack)
    stack.docker.unreachable = (_FRONTEND,)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 1

    assert stack.compose == ["pull"]
    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags
    assert au.load_pending(stack.root).failed_at


def test_a_check_whose_pull_fails_is_checked_too(stack, cli_runner, tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(stack.manifest), encoding="utf-8")
    _move_tag(stack)
    stack.docker.unreachable = (_FRONTEND,)

    result = _by_hand(cli_runner, "--check", "--manifest", str(path))

    assert result.exit_code == preflight.ERROR_EXIT_CODE
    assert "would be refused" in stack.errors[1]
    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags


def test_a_check_whose_pull_fails_with_nothing_to_refuse(stack, cli_runner, tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(stack.manifest), encoding="utf-8")
    stack.docker.unreachable = (_FRONTEND,)

    result = _by_hand(cli_runner, "--check", "--manifest", str(path))

    assert result.exit_code == preflight.ERROR_EXIT_CODE
    assert len(stack.errors) == 1 and "Failed to pull image" in stack.errors[0]


def test_a_failed_pull_of_the_releases_images_is_only_that(stack, cli_runner):
    """Its own exit code, and no word of a check the frontend never had."""
    stack.docker.unreachable = (_FRONTEND,)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 18
    assert _auto(stack) == (au.AUTO_ERROR, [])

    assert f"{_BACKEND}:{_TAG}" in stack.docker.tags
    assert au.load_pending(stack.root) is None
    assert not [line for line in stack.infos if "match" in line]


def test_a_failed_pull_says_nothing_of_an_image_it_did_not_fetch(stack, cli_runner):
    """The release was built again, and the registry does not answer."""
    _run_the_release(stack)
    stack.manifest["images"] = {_BACKEND: _MOVED, _FRONTEND: _MOVED}
    stack.docker.unreachable = tuple(_CONTAINERS)

    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 18
    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert au.load_pending(stack.root) is None


# --- update --check --manifest ---


def test_check_reports_an_image_the_update_would_refuse(stack, cli_runner, tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(stack.manifest), encoding="utf-8")
    check = ("--check", "--json", "--manifest", str(path))
    assert _by_hand(cli_runner, *check).exit_code == 10

    _move_tag(stack)
    result = _by_hand(cli_runner, *check)

    assert result.exit_code == preflight.ERROR_EXIT_CODE
    assert "would be refused" in stack.errors[0]
    assert au.load_pending(stack.root) is None  # a check records nothing
    # Nothing was pulled, so there is nothing to hold against the manifest.
    assert _by_hand(cli_runner, *check, "--no-pull").exit_code == 10


def test_check_reports_a_moved_image_that_was_here_already(stack, cli_runner, tmp_path):
    """A pull that succeeds vouches for nothing by leaving the tag as it was."""
    path = tmp_path / "m.json"
    path.write_text(json.dumps(stack.manifest), encoding="utf-8")
    _move_tag(stack)
    stack.docker.pull(f"{_BACKEND}:{_TAG}")

    result = _by_hand(cli_runner, "--check", "--manifest", str(path))

    assert result.exit_code == preflight.ERROR_EXIT_CODE
    assert "would be refused" in stack.errors[0]


# --- the refused image's tag ---


def test_a_moved_tag_goes_back_to_the_image_that_runs(stack):
    """The same release pushed again: a reboot would start the new image."""
    stack.docker.containers = {
        c: (f"id-{_BUILT[n]}", f"{n}:{_TAG}") for n, c in _CONTAINERS.items()
    }
    _move_tag(stack)

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert stack.docker.tags[f"{_BACKEND}:{_TAG}"] == f"id-{_BUILT[_BACKEND]}"


def test_a_refused_new_release_leaves_no_tag(stack):
    _move_tag(stack)
    _auto(stack)
    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags
    assert f"{_FRONTEND}:{_TAG}" in stack.docker.tags  # this one is the release's


def test_a_refused_image_goes_when_no_container_is_there(stack, cli_runner):
    stack.docker.containers = {}
    _move_tag(stack)
    assert _by_hand(cli_runner, "--version", _TAG).exit_code == 1
    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags


def test_a_tag_that_cannot_be_taken_off_is_reported(stack):
    stack.setattr(preflight, "withdraw_image", lambda *a: False)
    _move_tag(stack)
    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "Could not take the tag" in stack.warnings[0]


def test_a_slow_removal_is_waited_for(stack):
    """Deleting a new image's layers outlasts the usual docker command."""
    stack.docker.takes = {"image rm": 240}
    _move_tag(stack)

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert f"{_BACKEND}:{_TAG}" not in stack.docker.tags
    assert stack.warnings == []


@pytest.mark.parametrize("subcommand", ["image rm", "inspect --format {{.Image}} {{"])
def test_a_removal_that_never_ends_still_leaves_the_record(stack, subcommand):
    stack.docker.takes = {subcommand: 3600}
    _move_tag(stack)

    assert _auto(stack) == (au.AUTO_ERROR, [])
    assert "Could not take the tag" in stack.warnings[0]
    assert au.load_pending(stack.root).failed_at
    assert "refused" in _status(stack)


def test_withdraw_reports_a_docker_that_refuses(docker):
    image = f"{_BACKEND}:{_TAG}"
    docker.pull(image)
    docker.broken = ("image",)
    assert preflight.withdraw_image(image, "mascope_prod_backend") is False


# --- what docker reports ---


def test_an_image_pushed_twice_matches_either_digest(docker):
    image = f"{_BACKEND}:{_TAG}"
    docker.pull(image)
    docker.digests[docker.tags[image]].append(f"{_BACKEND}@{_MOVED}")
    images = {image: "mascope_prod_backend"}
    assert preflight.refused_images(images, {_BACKEND: _MOVED}) == []
    assert preflight.refused_images(images, {_BACKEND: _BUILT[_BACKEND]}) == []


def test_another_repositorys_digest_does_not_count(docker):
    image = f"{_BACKEND}:{_TAG}"
    docker.pull(image)
    (refused,) = preflight.refused_images(
        {image: "mascope_prod_backend"}, {_BACKEND: f"sha256:{'0' * 64}"}
    )
    assert refused.pulled == [_BUILT[_BACKEND]]


def test_a_missing_or_locally_built_image_has_no_digest(docker):
    image = f"{_BACKEND}:{_TAG}"
    assert preflight._image_digests(image) == []
    docker.tags[image] = "built-here"  # RepoDigests is null
    assert preflight._image_digests(image) == []


# --- the manifest ---


def _manifest_command(cli_runner, *references):
    args = ["manifest", "--version", _TAG]
    for reference in references:
        args += ["--image", reference]
    return cli_runner.invoke(prod_main.prod_app, args)


def _references():
    return [f"{name}@{digest}" for name, digest in _BUILT.items()]


@pytest.fixture
def head(monkeypatch):
    monkeypatch.setattr(rm, "read_alembic_head", lambda backend_path: _HEAD)
    errors = []
    monkeypatch.setattr(prod_main.runtime.logger, "error", errors.append)
    return errors


def test_the_manifest_command_writes_the_digests(head, cli_runner, tmp_path):
    result = _manifest_command(cli_runner, *_references())

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["images"] == _BUILT
    assert json.loads(result.stdout)["schema_version"] == 1
    path = tmp_path / "m.json"
    path.write_text(result.stdout, encoding="utf-8")
    assert rm.load_manifest(path)["images"] == _BUILT


def test_the_manifest_command_without_digests_names_none(head, cli_runner):
    result = _manifest_command(cli_runner)
    assert result.exit_code == 0, result.output
    assert "images" not in json.loads(result.stdout)


def test_the_manifest_command_refuses_half_the_images(head, cli_runner):
    assert _manifest_command(cli_runner, _references()[0]).exit_code == 1
    assert f"No digest given for {_FRONTEND}" in head[0]


@pytest.mark.parametrize(
    "reference",
    [
        _BACKEND,
        f"{_BACKEND}@",
        f"{_BACKEND}@sha256:abc",
        f"{_BACKEND}@sha256:{'B' * 64}",
        f"{_BACKEND}@sha512:{'b' * 64}",
        f"{_BACKEND}@sha256:{'b' * 65}",
        f"@sha256:{'b' * 64}",
    ],
)
def test_the_manifest_command_refuses_a_reference_without_a_digest(
    head, cli_runner, reference
):
    result = _manifest_command(cli_runner, *_references()[1:], reference)
    assert result.exit_code == 1
    assert "Invalid image digest" in head[0]


def test_the_manifest_command_refuses_two_digests_of_one_image(head, cli_runner):
    twice = _manifest_command(cli_runner, *_references(), *_references())
    assert twice.exit_code == 0
    result = _manifest_command(cli_runner, *_references(), f"{_BACKEND}@{_MOVED}")
    assert result.exit_code == 1
    assert "Two different digests" in head[0]


@pytest.mark.parametrize(
    "images", [["x"], "x", {_BACKEND: "latest"}, {_BACKEND: None}, {_BACKEND: 1}]
)
def test_a_manifest_with_an_invalid_digest_is_invalid(tmp_path, images):
    path = tmp_path / "m.json"
    data = {"schema_version": 1, "app_version": _TAG, "alembic_head": _HEAD}
    path.write_text(json.dumps({**data, "images": images}), encoding="utf-8")
    with pytest.raises(rm.ManifestError, match="images"):
        rm.load_manifest(path)
