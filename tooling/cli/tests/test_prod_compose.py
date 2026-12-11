"""
Tests for production compose invocation error propagation.

CI builds release images via `mascope prod build` and relies on its exit
status; a swallowed docker compose failure means jobs continue against
stale or missing images.

`_run_compose` is also the single place a running deployment provisions the
secrets a newer release added - centralised there so the unattended update
path cannot skip it. That writes into the live secret store, so the three
things it must never do (overwrite a key already in use, invent one of the
long-standing secrets, or run on a command that is not an "up") are pinned
here as well.
"""

import importlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import typer
import yaml

from mascope_cli.cmd import init as init_cmd
from mascope_cli.cmd.init import AUTO_PROVISIONED_SECRETS, GENERATED_SECRETS


# The prod package re-exports a `main` function that shadows the module of
# the same name, so import the module explicitly.
prod_main = importlib.import_module("mascope_cli.cmd.prod.main")

# The secret whose absence on an existing deployment means "this release added
# it". Named literally rather than looped over AUTO_PROVISIONED_SECRETS: a loop
# would pass vacuously if that tuple were ever emptied, which is exactly one of
# the regressions these tests exist to catch.
AUTO_SECRET = "mfa_encryption_key.txt"

# The secrets `mascope init` generates for a fresh home but that an already
# running deployment must never have re-invented under it: a fresh
# postgres_password breaks against the existing database, a fresh
# jwt_secret_key ends every session, and a fresh server_owner_secret_key
# invalidates the owner bootstrap. Their absence is an error to surface.
LONG_STANDING_SECRETS = (
    "postgres_password.txt",
    "jwt_secret_key.txt",
    "server_owner_secret_key.txt",
)

# Every argv shape the `up` command builds (see the `up` command body, which
# appends --build and --detach independently), plus the bare interactive form.
UP_SHAPES = (
    ["up"],
    ["up", "--detach"],
    ["up", "--build"],
    ["up", "--build", "--detach"],
)


# The TLS pair the frontend mounts: the operator's, never made by the CLI.
TLS_FILES = ("mascope.app.pem", "mascope.app.key")


def bundled_config() -> dict:
    """
    The bundled compose file as `docker compose config` gives it to
    `_compose_config`, near enough: secrets, services and the top-level
    blocks, with no docker in the test.
    """
    text = (
        Path(init_cmd.__file__).parent.parent / "data" / "docker-compose.yaml"
    ).read_text(encoding="utf-8")
    return yaml.safe_load(text)


@pytest.fixture
def compose_env(monkeypatch):
    """
    Stub out config resolution and the subprocess itself; the compose file
    read is the bundled one.

    Returns a setter for compose's exit code. ``set_result.calls`` collects
    the commands compose was run with.
    """
    monkeypatch.setattr(
        prod_main,
        "_compose_env",
        lambda building=False: {"MASCOPE_DB_NAME": "db", "MASCOPE_TIMEZONE": "UTC"},
    )
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: bundled_config())
    calls = []

    def set_result(returncode: int):
        def run(**kwargs):
            calls.append(kwargs["command"])
            return subprocess.CompletedProcess([], returncode)

        monkeypatch.setattr(prod_main.lib, "run", run)

    set_result.calls = calls
    return set_result


@pytest.fixture
def secrets_dir(mascope_home):
    """
    The .runtime/secrets of a running deployment under the temp home: the
    long-standing secrets and the TLS pair, and none of the files `up` makes.
    Removed after.
    """
    path = mascope_home / ".runtime" / "secrets"
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    for name in LONG_STANDING_SECRETS + TLS_FILES:
        (path / name).write_text("in use\n", encoding="utf-8")
    yield path
    shutil.rmtree(path, ignore_errors=True)


# --- exit-code propagation ---


def test_compose_failure_propagates_exit_code(compose_env):
    compose_env(17)

    with pytest.raises(typer.Exit) as excinfo:
        prod_main._run_compose(["build"], building=True)

    assert excinfo.value.exit_code == 17


def test_compose_success_returns_normally(compose_env):
    compose_env(0)

    prod_main._run_compose(["build"], building=True)  # must not raise


# --- secret provisioning on "up" ---


def test_up_never_overwrites_an_existing_secret(compose_env, secrets_dir):
    # The MFA key decrypts every enrolled TOTP seed, so rotating it out from
    # under a running deployment locks every enrolled user out at once - the
    # provisioning path must be additive only.
    compose_env(0)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    key = secrets_dir / AUTO_SECRET
    key.write_bytes(b"the-key-the-enrolled-seeds-were-encrypted-with\n")

    prod_main._run_compose(["up", "--detach"])

    assert key.read_bytes() == b"the-key-the-enrolled-seeds-were-encrypted-with\n"


@pytest.mark.parametrize("args", UP_SHAPES, ids=lambda a: " ".join(a))
def test_every_up_shape_creates_a_missing_secret(compose_env, secrets_dir, args):
    # Compose refuses to start on a declared-but-absent secret, so a deployment
    # predating a newly added one must gain it on an ordinary `up` - whichever
    # form the operator or the unattended updater used. A trigger keyed on the
    # full argv rather than the subcommand would strand the bare `mascope prod
    # up` an operator types interactively.
    compose_env(0)

    prod_main._run_compose(args)

    key = secrets_dir / AUTO_SECRET
    assert key.is_file(), f"'{' '.join(args)}' did not provision {AUTO_SECRET}"
    assert len(key.read_text(encoding="utf-8").strip()) >= 32


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
def test_up_creates_a_secret_only_its_owner_can_read(
    compose_env, secrets_dir, open_umask
):
    # Compose mounts the file into the containers with its host mode, so one
    # written at the umask (0644 here) is readable by every uid in them.
    compose_env(0)

    prod_main._run_compose(["up", "--detach"])

    mode = stat.S_IMODE((secrets_dir / AUTO_SECRET).stat().st_mode)
    assert mode == 0o600, f"{AUTO_SECRET} is mode {oct(mode)}"


@pytest.mark.parametrize("args", [["build"], ["down"], ["ps"], ["pull"]])
def test_only_an_up_provisions_secrets(compose_env, secrets_dir, args):
    # Provisioning is scoped to the command that would otherwise fail on a
    # missing secret. `pull` matters most: `prod update` runs it immediately
    # before the `up`, and it must not be the thing that writes the key.
    # Asserted on the secret file rather than on the directory: pre-creating an
    # empty .runtime/secrets is harmless, writing a key into it is not.
    compose_env(0)

    prod_main._run_compose(args)

    assert not (secrets_dir / AUTO_SECRET).exists(), f"'{args[0]}' wrote a secret"


# The operator-supplied file compose needs present to start. Named literally,
# like AUTO_SECRET, so an emptied PLACEHOLDER_SECRETS cannot pass vacuously.
PLACEHOLDER_SECRET = "origin_pull_ca.pem"


@pytest.mark.parametrize("args", UP_SHAPES, ids=lambda a: " ".join(a))
def test_every_up_shape_creates_the_placeholder_empty(compose_env, secrets_dir, args):
    # A deployment from before origin pulls has no CA file, and compose would
    # refuse to recreate the frontend without it. Empty, never invented: the
    # CA is the operator's, and an empty one reads as "origin pulls not set up".
    compose_env(0)

    prod_main._run_compose(args)

    ca = secrets_dir / PLACEHOLDER_SECRET
    assert ca.is_file(), f"'{' '.join(args)}' did not create {PLACEHOLDER_SECRET}"
    assert ca.read_bytes() == b""


def test_up_never_overwrites_the_operator_supplied_ca(compose_env, secrets_dir):
    compose_env(0)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    ca = secrets_dir / PLACEHOLDER_SECRET
    ca.write_bytes(b"-----BEGIN CERTIFICATE-----\n")

    prod_main._run_compose(["up", "--detach"])

    assert ca.read_bytes() == b"-----BEGIN CERTIFICATE-----\n"


# The placeholder that holds a secret once the operator fills it in.
TURNSTILE_SECRET = "turnstile_secret_key.txt"


@pytest.mark.parametrize("args", UP_SHAPES, ids=lambda a: " ".join(a))
def test_every_up_shape_creates_the_turnstile_secret_empty(
    compose_env, secrets_dir, args
):
    # A deployment from before Turnstile has no such file, and compose would
    # refuse to recreate the backend without it.
    compose_env(0)

    prod_main._run_compose(args)

    secret = secrets_dir / TURNSTILE_SECRET
    assert secret.is_file(), f"'{' '.join(args)}' did not create {TURNSTILE_SECRET}"
    assert secret.read_bytes() == b""


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
def test_up_creates_the_turnstile_secret_owner_only(
    compose_env, secrets_dir, open_umask
):
    compose_env(0)

    prod_main._run_compose(["up", "--detach"])

    mode = stat.S_IMODE((secrets_dir / TURNSTILE_SECRET).stat().st_mode)
    assert mode == 0o600, f"{TURNSTILE_SECRET} is mode {oct(mode)}"


def test_up_never_overwrites_the_operator_supplied_turnstile_secret(
    compose_env, secrets_dir
):
    compose_env(0)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    secret = secrets_dir / TURNSTILE_SECRET
    secret.write_bytes(b"0x4AAA-the-operators-key\n")

    prod_main._run_compose(["up", "--detach"])

    assert secret.read_bytes() == b"0x4AAA-the-operators-key\n"


@pytest.mark.parametrize("args", [["build"], ["down"], ["ps"], ["pull"]])
def test_only_an_up_creates_the_placeholder(compose_env, secrets_dir, args):
    compose_env(0)

    prod_main._run_compose(args)

    assert not (secrets_dir / PLACEHOLDER_SECRET).exists(), f"'{args[0]}' wrote it"


def test_up_never_invents_a_long_standing_secret(compose_env, secrets_dir):
    compose_env(0)
    for name in LONG_STANDING_SECRETS:
        (secrets_dir / name).unlink()

    with pytest.raises(prod_main.SecretsMissing):
        prod_main._run_compose(["up", "--detach"])

    for name in LONG_STANDING_SECRETS:
        assert not (secrets_dir / name).exists(), (
            f"{name} was auto-provisioned; a missing one means an existing "
            "secret was lost, which must be surfaced rather than replaced"
        )
    assert compose_env.calls == []


# --- the compose file in use names its secrets ---


@pytest.mark.parametrize("name", LONG_STANDING_SECRETS + TLS_FILES)
def test_up_refuses_before_compose_runs_on_a_missing_declared_secret(
    compose_env, secrets_dir, monkeypatch, name
):
    # Compose checks a service's secret files only as it creates that
    # service's container, by when it has replaced Postgres and Redis and left
    # them created and stopped. So the CLI checks every one first, and a
    # missing one stops the "up" with no container touched.
    compose_env(0)
    (secrets_dir / name).unlink()
    errors = []
    monkeypatch.setattr(prod_main.runtime.logger, "error", errors.append)

    with pytest.raises(prod_main.SecretsMissing) as excinfo:
        prod_main._run_compose(["up", "--detach"])

    assert excinfo.value.exit_code == 1
    assert compose_env.calls == []
    assert not (secrets_dir / name).exists()
    message = str(excinfo.value)
    assert f"({secrets_dir / name})" in message
    assert "No container has been touched" in message
    assert errors == [message]


def test_the_refusal_names_every_missing_file(compose_env, secrets_dir):
    compose_env(0)
    for name in TLS_FILES:
        (secrets_dir / name).unlink()

    with pytest.raises(prod_main.SecretsMissing) as excinfo:
        prod_main._run_compose(["up"])

    message = str(excinfo.value)
    assert "ssl_certificate" in message and "ssl_secret_key" in message


def test_up_with_every_declared_file_present_runs_compose(compose_env, secrets_dir):
    compose_env(0)

    prod_main._run_compose(["up", "--detach"])

    assert len(compose_env.calls) == 1 and compose_env.calls[0].endswith("up --detach")


def _stale_cli(monkeypatch):
    """This CLI as the one installed from a release before Turnstile."""
    monkeypatch.setattr(init_cmd, "PLACEHOLDER_SECRETS", ("origin_pull_ca.pem",))
    monkeypatch.setattr(init_cmd, "PRIVATE_PLACEHOLDER_SECRETS", ())


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
def test_a_cli_older_than_the_compose_file_makes_the_secret_it_names(
    compose_env, secrets_dir, monkeypatch, open_umask
):
    # The incident: the installed CLI knew no Turnstile secret, the compose
    # file in use declared one, and compose stopped at the backend with
    # Postgres and Redis already replaced. The compose file now says how to
    # make it, and the CLI reads that.
    compose_env(0)
    _stale_cli(monkeypatch)

    prod_main._run_compose(["up", "--detach"])

    secret = secrets_dir / TURNSTILE_SECRET
    assert secret.read_bytes() == b""
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert len(compose_env.calls) == 1


def test_a_cli_older_than_the_compose_file_refuses_without_its_block(
    compose_env, secrets_dir, monkeypatch
):
    # A compose file whose block does not name the new secret: the CLI cannot
    # know how to make it, and refuses with the stack untouched.
    compose_env(0)
    _stale_cli(monkeypatch)
    config = bundled_config()
    config[prod_main.SECRETS_BLOCK]["private_placeholder"] = []
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    with pytest.raises(prod_main.SecretsMissing) as excinfo:
        prod_main._run_compose(["up", "--detach"])

    assert "turnstile_secret_key" in str(excinfo.value)
    assert not (secrets_dir / TURNSTILE_SECRET).exists()
    assert compose_env.calls == []


def _with_new_secret(config: dict, kind, file=".runtime/secrets/new_secret.txt"):
    """``config`` with one more secret the backend mounts, made as ``kind``."""
    config["secrets"]["new_secret"] = {"file": file}
    config["services"]["backend"]["secrets"].append("new_secret")
    if kind is not None:
        config[prod_main.SECRETS_BLOCK].setdefault(kind, []).append("new_secret")
    return config


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
@pytest.mark.parametrize(
    "kind, mode, empty",
    [
        ("generate", 0o600, False),
        ("placeholder", 0o644, True),
        ("private_placeholder", 0o600, True),
    ],
)
def test_up_makes_a_secret_only_the_compose_file_names(
    compose_env, secrets_dir, monkeypatch, open_umask, kind, mode, empty
):
    compose_env(0)
    config = _with_new_secret(bundled_config(), kind)
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    prod_main._run_compose(["up", "--detach"])

    made = secrets_dir / "new_secret.txt"
    assert stat.S_IMODE(made.stat().st_mode) == mode
    content = made.read_text(encoding="utf-8").strip()
    assert (content == "") if empty else len(content) >= 32
    assert len(compose_env.calls) == 1


def test_up_never_overwrites_a_secret_the_compose_file_names(
    compose_env, secrets_dir, monkeypatch
):
    compose_env(0)
    config = _with_new_secret(bundled_config(), "generate")
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)
    (secrets_dir / "new_secret.txt").write_text("in use\n", encoding="utf-8")

    prod_main._run_compose(["up", "--detach"])

    assert (secrets_dir / "new_secret.txt").read_text() == "in use\n"


@pytest.mark.parametrize("name", LONG_STANDING_SECRETS)
def test_the_compose_file_cannot_make_the_cli_invent_a_long_standing_secret(
    compose_env, secrets_dir, monkeypatch, name
):
    compose_env(0)
    (secrets_dir / name).unlink()
    config = bundled_config()
    key = name.removesuffix(".txt")
    config[prod_main.SECRETS_BLOCK]["generate"].append(key)
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    with pytest.raises(prod_main.SecretsMissing):
        prod_main._run_compose(["up", "--detach"])

    assert not (secrets_dir / name).exists()


def test_the_compose_file_makes_nothing_outside_the_secrets_dir(
    compose_env, secrets_dir, monkeypatch, mascope_home
):
    compose_env(0)
    config = _with_new_secret(
        bundled_config(), "placeholder", file=".runtime/elsewhere.txt"
    )
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    with pytest.raises(prod_main.SecretsMissing):
        prod_main._run_compose(["up", "--detach"])

    assert not (mascope_home / ".runtime" / "elsewhere.txt").exists()


def test_a_secret_named_under_two_kinds_is_made_under_neither(
    compose_env, secrets_dir, monkeypatch
):
    compose_env(0)
    config = _with_new_secret(bundled_config(), "generate")
    config[prod_main.SECRETS_BLOCK]["placeholder"].append("new_secret")
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    with pytest.raises(prod_main.SecretsMissing):
        prod_main._run_compose(["up", "--detach"])

    assert not (secrets_dir / "new_secret.txt").exists()


def test_the_compose_file_is_read_with_the_environment_up_runs_with(
    compose_env, secrets_dir, monkeypatch
):
    # The services compose creates depend on the environment it interpolates.
    compose_env(0)
    seen = []
    monkeypatch.setattr(
        prod_main, "_compose_config", lambda env: seen.append(env) or bundled_config()
    )

    prod_main._run_compose(["up", "--detach"])

    assert seen == [{"MASCOPE_DB_NAME": "db", "MASCOPE_TIMEZONE": "UTC"}]


def test_a_secret_no_service_mounts_is_not_looked_for(
    compose_env, secrets_dir, monkeypatch
):
    # Compose never opens the file of a secret no service mounts.
    compose_env(0)
    config = bundled_config()
    config["secrets"]["unused"] = {"file": ".runtime/secrets/unused.txt"}
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: config)

    prod_main._run_compose(["up", "--detach"])

    assert len(compose_env.calls) == 1


def test_an_unreadable_compose_file_falls_back_to_the_clis_own_list(
    compose_env, secrets_dir, monkeypatch
):
    # Compose names a missing file itself then; the CLI still makes its own.
    compose_env(0)
    for name in TLS_FILES:
        (secrets_dir / name).unlink()
    monkeypatch.setattr(prod_main, "_compose_config", lambda env: None)

    prod_main._run_compose(["up", "--detach"])

    assert (secrets_dir / TURNSTILE_SECRET).exists()
    assert len(compose_env.calls) == 1


def test_the_refusal_names_the_reinstall_when_the_cli_trails_the_checkout(
    compose_env, secrets_dir, monkeypatch
):
    compose_env(0)
    (secrets_dir / "mascope.app.key").unlink()
    monkeypatch.setattr(
        prod_main.cli_drift,
        "detect",
        lambda path: prod_main.cli_drift.DriftResult(
            drifted=True, reason="older", reinstall="uv tool install the-checkout"
        ),
    )

    with pytest.raises(prod_main.SecretsMissing) as excinfo:
        prod_main._run_compose(["up"])

    assert str(excinfo.value).endswith(
        "The installed CLI is older than the checkout: uv tool install the-checkout"
    )


def test_declared_secrets_reads_what_docker_compose_config_prints(tmp_path):
    # `docker compose config --format json` writes a service's secrets as
    # objects, resolves `file` to an absolute path, and keeps the block.
    config = {
        "services": {
            "a": {"secrets": [{"source": "s1", "target": "/run/secrets/s1"}]},
            "b": {"secrets": ["s2", "s3"]},
            "c": {},
        },
        "secrets": {
            "s1": {"name": "p_s1", "file": "/abs/s1.txt"},
            "s2": {"name": "p_s2", "file": "rel/s2.txt"},
            "s3": {"name": "p_s3", "environment": "S3"},
            "s4": {"name": "p_s4", "file": "/abs/s4.txt"},
        },
        prod_main.SECRETS_BLOCK: {"placeholder": ["s2"], "unknown_kind": ["s1"]},
    }

    declared = prod_main.declared_secrets(config, tmp_path)

    assert declared == [
        prod_main.DeclaredSecret("s1", Path("/abs/s1.txt"), None),
        prod_main.DeclaredSecret("s2", tmp_path / "rel" / "s2.txt", "placeholder"),
    ]


def test_the_bundled_block_says_what_the_clis_lists_say():
    # A CLI older than the compose file makes what the block says, a current
    # one what its lists say: the two have to agree, or which one runs decides
    # how a secret is made.
    config = bundled_config()
    files = {name: Path(spec["file"]).name for name, spec in config["secrets"].items()}
    block = config[prod_main.SECRETS_BLOCK]
    assert set(block) <= set(prod_main.SECRET_KINDS)

    def named(kind):
        return {files[name] for name in block.get(kind, [])}

    assert named("generate") == set(AUTO_PROVISIONED_SECRETS)
    assert named("private_placeholder") == set(init_cmd.PRIVATE_PLACEHOLDER_SECRETS)
    assert named("placeholder") == set(init_cmd.PLACEHOLDER_SECRETS) - set(
        init_cmd.PRIVATE_PLACEHOLDER_SECRETS
    )


def test_the_root_compose_file_is_the_bundled_one():
    root = Path(init_cmd.__file__).parents[5] / "docker-compose.yaml"
    bundled = Path(init_cmd.__file__).parent.parent / "data" / "docker-compose.yaml"
    assert root.read_bytes() == bundled.read_bytes()


# --- reading the compose file in use ---


def _fake_run(monkeypatch, result=None, raises=None):
    seen = {}

    def run(command, **kwargs):
        seen["command"], seen["kwargs"] = command, kwargs
        if raises is not None:
            raise raises
        return result

    monkeypatch.setattr(prod_main.subprocess, "run", run)
    return seen


def test_compose_config_reads_the_compose_file_in_use(monkeypatch, mascope_home):
    seen = _fake_run(
        monkeypatch,
        subprocess.CompletedProcess([], 0, stdout='{"secrets": {}}', stderr=""),
    )

    config = prod_main._compose_config({"MASCOPE_VERSION": "v9.9.9"})

    assert config == {"secrets": {}}
    assert seen["command"] == [
        "docker",
        "compose",
        "--file",
        str(mascope_home / "docker-compose.yaml"),
        "config",
        "--format",
        "json",
    ]
    assert seen["kwargs"]["cwd"] == str(mascope_home)
    assert seen["kwargs"]["env"]["MASCOPE_VERSION"] == "v9.9.9"
    assert seen["kwargs"]["env"]["MASCOPE_PATH"] == os.environ["MASCOPE_PATH"]


@pytest.mark.parametrize(
    "result, raises",
    [
        # Even with JSON on stdout, a failed compose is not believed.
        (subprocess.CompletedProcess([], 1, stdout="{}", stderr="bad file"), None),
        (subprocess.CompletedProcess([], 0, stdout="not json", stderr=""), None),
        (subprocess.CompletedProcess([], 0, stdout="[]", stderr=""), None),
        (None, FileNotFoundError("docker")),
        (None, subprocess.TimeoutExpired("docker", 120)),
    ],
    ids=["exit-1", "not-json", "not-an-object", "no-docker", "timeout"],
)
def test_compose_config_is_none_when_compose_cannot_read_it(
    monkeypatch, result, raises
):
    _fake_run(monkeypatch, result, raises)
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)

    assert prod_main._compose_config({}) is None
    assert len(warnings) == 1, warnings
    if result is not None and result.returncode:
        assert "bad file" in warnings[0]


def test_auto_provisioned_secrets_are_declared_secrets():
    # Anything auto-provisioned on `up` must also be generated by `mascope
    # init`, or a freshly initialized home and an updated deployment disagree
    # about which files the compose secrets resolve to.
    assert set(AUTO_PROVISIONED_SECRETS) <= set(GENERATED_SECRETS)


def test_the_long_standing_secrets_are_the_ones_not_auto_provisioned():
    # Keeps the lists above honest: a secret added to GENERATED_SECRETS has to
    # be classified as auto-provisionable or not, deliberately.
    assert set(AUTO_PROVISIONED_SECRETS) == {AUTO_SECRET}
    assert set(LONG_STANDING_SECRETS) == set(GENERATED_SECRETS) - set(
        AUTO_PROVISIONED_SECRETS
    )


# --- secrets the image cannot read ---


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
@pytest.mark.parametrize("args", UP_SHAPES, ids=lambda a: " ".join(a))
def test_every_up_warns_when_the_image_cannot_read_the_secrets(
    compose_env, secrets_dir, monkeypatch, args, split_fix, warning_fix
):
    # A home another user made holds 0600 secrets the image's uid cannot
    # open, and db_init would stop on them with a bare "Permission denied".
    # Warned on every "up", the unattended update's included, never refused:
    # an image built with its own MASCOPE_UID reads them as that uid.
    compose_env(0)
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid() + 1)
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)

    prod_main._run_compose(args)

    owner = [w for w in warnings if "Permission denied" in w]
    assert len(owner) == 1, warnings
    assert AUTO_SECRET in owner[0] and "turnstile_secret_key.txt" in owner[0]
    plain, _ = split_fix(warning_fix(owner[0]))
    assert str(secrets_dir / AUTO_SECRET) in plain
    assert str(secrets_dir / "turnstile_secret_key.txt") in plain


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
@pytest.mark.parametrize("own", [True, False], ids=["images-own", "another-uids"])
def test_up_warns_when_the_image_cannot_write_to_the_envs_directories(
    compose_env,
    secrets_dir,
    mascope_home,
    monkeypatch,
    tmp_path,
    fix_commands,
    warning_fix,
    own,
):
    # The env the stack runs, and its filestore on a path of its own: the
    # ones compose mounts, not the default env's. Directories of the images'
    # own uid get their bits back; another uid's are given to the images'.
    compose_env(0)
    uid = os.getuid() if own else os.getuid() + 1
    monkeypatch.setattr(init_cmd, "IMAGE_UID", uid)
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid() if own else os.getgid() + 1)
    monkeypatch.setattr(prod_main.runtime.env, "name", "site1")
    store = tmp_path / "volume store"
    store.mkdir()
    monkeypatch.setattr(prod_main.runtime.meta, "filestore", str(store))
    logs = mascope_home / ".runtime" / "env" / "site1" / "logs"
    logs.mkdir(parents=True)
    logs.chmod(0o555)
    store.chmod(0o555)
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)
    try:
        prod_main._run_compose(["up", "--detach"])
    finally:
        logs.chmod(0o755)
        store.chmod(0o755)
        shutil.rmtree(logs.parent)

    owner = [w for w in warnings if "pre-migration dumps" in w]
    assert len(owner) == 1, warnings
    commands = fix_commands(warning_fix(owner[0]))
    if own:
        assert "The secrets" not in owner[0]
        assert "withhold the write" in owner[0]
        assert commands == {"chmod u+rwx": [str(store), str(logs)]}
    else:
        # At 0555 their owner's own bits withhold the write too: the chown
        # and the chmod both, in one run, the filestore's chmod not recursive.
        assert "cannot write to them" in owner[0]
        assert "withhold the write from their owner too" in owner[0]
        assert set(commands) == {"chown", "chown -R", "chmod u+rwx"}
        assert str(logs) in commands["chown"]
        assert commands["chown -R"] == [str(store)]
        assert commands["chmod u+rwx"] == [str(store), str(logs)]


@pytest.fixture
def new_env(monkeypatch, mascope_home):
    """
    An env `env create` of an older CLI left: its directory alone, without
    the filestore and logs the stack mounts. Its filestore is the env's own,
    as `[meta] filestore` gives it by default. Removed after.
    """
    env_dir = mascope_home / ".runtime" / "env" / "site7"
    env_dir.mkdir(parents=True)
    monkeypatch.setattr(prod_main.runtime.env, "name", "site7")
    monkeypatch.setattr(prod_main.runtime.meta, "filestore", str(env_dir / "filestore"))
    yield env_dir
    shutil.rmtree(env_dir, ignore_errors=True)


@pytest.mark.parametrize("args", UP_SHAPES, ids=lambda a: " ".join(a))
def test_up_makes_the_envs_missing_filestore_before_compose(
    compose_env, secrets_dir, new_env, monkeypatch, args
):
    # Left to compose, Docker would create the mount source owned by root,
    # where the backend image cannot write: every upload would fail.
    compose_env(0)
    seen = []

    def run(**kwargs):
        seen.append(((new_env / "filestore").is_dir(), (new_env / "logs").is_dir()))
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(prod_main.lib, "run", run)

    prod_main._run_compose(args)

    assert seen and all(made == (True, True) for made in seen)
    assert (new_env / "filestore").stat().st_uid == os.getuid()


def test_up_leaves_an_existing_filestore_alone(compose_env, secrets_dir, new_env):
    compose_env(0)
    store = new_env / "filestore"
    store.mkdir()
    store.chmod(0o750)
    (store / "deployment-id").write_text("kept\n", encoding="utf-8")

    prod_main._run_compose(["up", "--detach"])

    assert stat.S_IMODE(store.stat().st_mode) == 0o750
    assert (store / "deployment-id").read_text(encoding="utf-8") == "kept\n"


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="needs POSIX modes, not as root"
)
def test_up_starts_when_the_envs_filestore_cannot_be_made(
    compose_env, secrets_dir, new_env, monkeypatch
):
    # A home the runner may not write to: the ownership check names the
    # rest, and the start is not lost to a traceback.
    compose_env(0)
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)
    new_env.chmod(0o555)
    try:
        prod_main._run_compose(["up", "--detach"])
    finally:
        new_env.chmod(0o755)

    assert not (new_env / "filestore").exists()
    assert compose_env.calls
    assert [w for w in warnings if w.startswith("Could not create")]


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_up_names_a_missing_filestore_of_its_own_and_starts(
    compose_env, secrets_dir, new_env, monkeypatch, tmp_path, fix_commands, warning_fix
):
    # A path of its own may be a data volume not mounted yet: made here, the
    # store would land on the wrong disk. So it is named, never made, and the
    # stack still starts, as on any other ownership warning.
    compose_env(0)
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid())
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid())
    store = tmp_path / "data volume" / "store"
    monkeypatch.setattr(prod_main.runtime.meta, "filestore", str(store))
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)

    prod_main._run_compose(["up", "--detach"])

    assert not store.exists()
    assert (new_env / "logs").is_dir()
    assert compose_env.calls
    missing = [w for w in warnings if "does not exist" in w]
    assert len(missing) == 1, warnings
    assert str(store) in missing[0] and "owned by root" in missing[0]
    assert fix_commands(warning_fix(missing[0])) == {
        "mkdir -p": [str(store)],
        "chown": [str(store)],
    }


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)
def test_up_is_quiet_when_the_image_can_read_the_secrets(
    compose_env, secrets_dir, monkeypatch
):
    compose_env(0)
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid())
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid())
    warnings = []
    monkeypatch.setattr(prod_main.runtime.logger, "warning", warnings.append)

    prod_main._run_compose(["up", "--detach"])

    assert not [w for w in warnings if "published images" in w]
