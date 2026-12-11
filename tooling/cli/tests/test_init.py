"""
Tests for `mascope init` — runtime home creation.

The command materializes bundled config/compose files, creates the
`.runtime/` skeleton, and generates secrets. It must be safe to re-run
(idempotent), must never regenerate secrets, and must work without any
pre-existing environment.
"""

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

from mascope_cli.cmd import init as init_cmd
from mascope_cli.cmd.init import (
    CONFIG_FILES,
    GENERATED_SECRETS,
    IMAGE_READ_SECRETS,
    PLACEHOLDER_SECRETS,
    RUNTIME_DIRS,
)
from mascope_cli.main import app


def _init(cli_runner, home, *args):
    return cli_runner.invoke(app, ["init", "--path", str(home), *args])


def test_init_creates_a_complete_home(cli_runner, tmp_path):
    home = tmp_path / "home"

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    for name in CONFIG_FILES:
        assert (home / name).is_file(), f"missing config file {name}"
    for rel in RUNTIME_DIRS:
        assert (home / rel).is_dir(), f"missing directory {rel}"
    for name in GENERATED_SECRETS:
        secret = (home / ".runtime" / "secrets" / name).read_text().strip()
        assert len(secret) >= 32, f"secret {name} looks too short"


def test_init_still_makes_the_default_envs_data_dirs():
    # Read from ENV_DATA_DIRS now, which `env create` makes for every env.
    assert ".runtime/env/default/filestore" in RUNTIME_DIRS
    assert ".runtime/env/default/logs" in RUNTIME_DIRS


def test_env_create_makes_the_envs_data_dirs(cli_runner, mascope_home):
    # The stack mounts the env's filestore and logs: one missing at the first
    # start is made by Docker, owned by root, where the backend cannot write.
    env_dir = mascope_home / ".runtime" / "env" / "site9"
    try:
        result = cli_runner.invoke(app, ["env", "create", "site9"])

        assert result.exit_code == 0, result.output
        assert (env_dir / "filestore").is_dir()
        assert (env_dir / "logs").is_dir()
        assert (env_dir / "filestore").stat().st_uid == os.getuid()
    finally:
        shutil.rmtree(env_dir, ignore_errors=True)


def test_init_creates_the_operator_supplied_ca_empty(cli_runner, tmp_path):
    # Compose refuses to start on a declared secret whose file is missing, and
    # the origin-pull CA is the operator's to bring: an empty file lets a site
    # without origin pulls start, and reads as "not set up" to the frontend.
    home = tmp_path / "home"

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    assert "origin_pull_ca.pem" in PLACEHOLDER_SECRETS
    ca = home / ".runtime" / "secrets" / "origin_pull_ca.pem"
    assert ca.is_file()
    assert ca.read_bytes() == b""


def test_init_creates_the_turnstile_secret_empty(cli_runner, tmp_path):
    # The site's Turnstile secret key is the operator's to bring as well, and
    # an empty file reads as "no secret" to the backend.
    home = tmp_path / "home"

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    secret = home / ".runtime" / "secrets" / "turnstile_secret_key.txt"
    assert secret.is_file()
    assert secret.read_bytes() == b""


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
def test_init_creates_the_turnstile_secret_owner_only(cli_runner, tmp_path, open_umask):
    # The operator writes the secret key into the file the CLI made, and the
    # file keeps its mode: made at the umask, the key would be world-readable.
    # The CA holds nothing secret and stays at the umask.
    home = tmp_path / "home"

    _init(cli_runner, home)

    secrets_dir = home / ".runtime" / "secrets"
    mode = stat.S_IMODE((secrets_dir / "turnstile_secret_key.txt").stat().st_mode)
    assert mode == 0o600, f"turnstile_secret_key.txt is mode {oct(mode)}"
    ca_mode = stat.S_IMODE((secrets_dir / "origin_pull_ca.pem").stat().st_mode)
    assert ca_mode == 0o644, f"origin_pull_ca.pem is mode {oct(ca_mode)}"


def test_init_keeps_an_operator_supplied_turnstile_secret(cli_runner, tmp_path):
    home = tmp_path / "home"
    secret = home / ".runtime" / "secrets" / "turnstile_secret_key.txt"
    secret.parent.mkdir(parents=True)
    secret.write_bytes(b"0x4AAA-the-operators-key\n")

    result = _init(cli_runner, home, "--force")

    assert result.exit_code == 0
    assert secret.read_bytes() == b"0x4AAA-the-operators-key\n"


def test_init_keeps_an_operator_supplied_ca(cli_runner, tmp_path):
    home = tmp_path / "home"
    ca = home / ".runtime" / "secrets" / "origin_pull_ca.pem"
    ca.parent.mkdir(parents=True)
    ca.write_bytes(b"-----BEGIN CERTIFICATE-----\n")

    result = _init(cli_runner, home, "--force")

    assert result.exit_code == 0
    assert ca.read_bytes() == b"-----BEGIN CERTIFICATE-----\n"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no owner-only file mode")
def test_init_writes_secrets_only_their_owner_can_read(
    cli_runner, tmp_path, open_umask
):
    # Compose mounts each secret into the containers with the host file's mode,
    # so a secret written at the umask (0644 here) could be read by every user
    # on the server and every uid in the backend container, not only the app.
    home = tmp_path / "home"

    _init(cli_runner, home)

    for name in GENERATED_SECRETS:
        mode = stat.S_IMODE((home / ".runtime" / "secrets" / name).stat().st_mode)
        assert mode == 0o600, f"secret {name} is mode {oct(mode)}"


def test_init_generates_unique_secrets(cli_runner, tmp_path):
    _init(cli_runner, tmp_path / "a")
    _init(cli_runner, tmp_path / "b")

    a = (tmp_path / "a" / ".runtime" / "secrets" / "jwt_secret_key.txt").read_text()
    b = (tmp_path / "b" / ".runtime" / "secrets" / "jwt_secret_key.txt").read_text()
    assert a != b


def test_init_keeps_existing_files(cli_runner, tmp_path):
    home = tmp_path / "home"
    _init(cli_runner, home)

    config = home / "base.mascope.toml"
    secret = home / ".runtime" / "secrets" / "postgres_password.txt"
    config.write_text("# operator override\n", encoding="utf-8")
    original_secret = secret.read_text()

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    assert config.read_text(encoding="utf-8") == "# operator override\n"
    assert secret.read_text() == original_secret


def test_init_force_refreshes_config_but_never_secrets(cli_runner, tmp_path):
    home = tmp_path / "home"
    _init(cli_runner, home)

    config = home / "base.mascope.toml"
    secret = home / ".runtime" / "secrets" / "postgres_password.txt"
    config.write_text("# operator override\n", encoding="utf-8")
    original_secret = secret.read_text()

    result = _init(cli_runner, home, "--force")

    assert result.exit_code == 0
    assert "[meta]" in config.read_text(encoding="utf-8")  # bundled content is back
    assert secret.read_text() == original_secret


def test_init_defaults_to_platform_home(cli_runner, tmp_path, monkeypatch):
    monkeypatch.delenv("MASCOPE_PATH", raising=False)
    default = tmp_path / "default-home"
    monkeypatch.setattr("mascope_cli.cmd.init.default_home", lambda: default)

    result = cli_runner.invoke(app, ["init"])

    assert result.exit_code == 0
    assert (default / "base.mascope.toml").is_file()


def test_init_hints_when_not_the_default_home(cli_runner, tmp_path):
    result = _init(cli_runner, tmp_path / "custom")

    assert result.exit_code == 0
    assert "MASCOPE_PATH" in result.output


# --- secrets the image cannot read ---
#
# The published backend image runs as uid 1000 and compose mounts each secret
# with its host owner and mode, so a home made by any other user holds 0600
# secrets the containers cannot open. The tests play "another user" by setting
# the image's uid and gid to ones the runner does not have, rather than
# chowning, which needs root.

linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the check runs on Linux only"
)


@pytest.fixture
def image_is_another_user(monkeypatch):
    """The image runs as a uid and gid other than the runner's."""
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid() + 1)


@pytest.fixture
def image_is_this_user(monkeypatch):
    """The image runs as the runner's uid and gid."""
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid())
    monkeypatch.setattr(init_cmd, "IMAGE_GID", os.getgid())


def _secrets(home):
    return home / ".runtime" / "secrets"


# The directories the backend image writes to besides the filestore, whose fix
# is recursive, in the order the check reports them.
FILESTORE = ".runtime/env/default/filestore"
WRITTEN_DIRS = (".runtime/env/default/logs", ".runtime/database/backups/prod")


@pytest.fixture
def fix_operands(split_fix, warning_fix):
    """
    The paths a warning's fix gives to the image's uid, as a shell splits
    the command: ``(chown operands, chown -R operands)``.
    """

    def operands(warning):
        assert "Give them to that uid (" in warning
        return split_fix(warning_fix(warning))

    return operands


@linux_only
def test_secrets_another_user_made_are_unreadable_to_the_image(
    cli_runner, tmp_path, image_is_another_user
):
    home = tmp_path / "home"
    _init(cli_runner, home)

    unreadable = init_cmd.secrets_unreadable_by_image(_secrets(home))

    assert unreadable == [(name, os.getuid(), False) for name in IMAGE_READ_SECRETS]
    # The ones the backend mounts: the generated secrets and the Turnstile key.
    assert set(GENERATED_SECRETS) <= set(IMAGE_READ_SECRETS)
    assert "turnstile_secret_key.txt" in IMAGE_READ_SECRETS
    # Not the TLS files nor the CA, which the frontend reads as root.
    assert "origin_pull_ca.pem" not in IMAGE_READ_SECRETS


@linux_only
def test_secrets_the_images_user_made_are_readable(
    cli_runner, tmp_path, image_is_this_user
):
    home = tmp_path / "home"
    _init(cli_runner, home)

    assert init_cmd.secrets_unreadable_by_image(_secrets(home)) == []


@linux_only
@pytest.mark.parametrize(
    ("mode", "same_group", "readable"),
    [
        (0o640, True, True),  # the image's group may read it
        (0o600, True, False),  # its group may not
        (0o604, False, True),  # anyone may read it
        (0o640, False, False),  # another group's file
    ],
)
def test_a_secret_of_another_owner_is_read_by_group_or_others(
    tmp_path, monkeypatch, mode, same_group, readable
):
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(
        init_cmd, "IMAGE_GID", os.getgid() if same_group else os.getgid() + 1
    )
    secret = tmp_path / "postgres_password.txt"
    secret.write_text("x\n")
    secret.chmod(mode)

    unreadable = init_cmd.secrets_unreadable_by_image(tmp_path)

    assert unreadable == (
        [] if readable else [("postgres_password.txt", os.getuid(), False)]
    )


@linux_only
def test_the_owners_bits_decide_for_the_owner(
    tmp_path, monkeypatch, image_is_this_user
):
    # POSIX reads the owner's bits alone for the owner: a group-readable file
    # its owner may not read stays closed to the owner.
    secret = tmp_path / "jwt_secret_key.txt"
    secret.write_text("x\n")
    secret.chmod(0o044)

    unreadable = init_cmd.secrets_unreadable_by_image(tmp_path)

    assert unreadable == [("jwt_secret_key.txt", os.getuid(), True)]


@linux_only
def test_a_missing_secret_is_not_reported(tmp_path, image_is_another_user):
    assert init_cmd.secrets_unreadable_by_image(tmp_path) == []


@linux_only
@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_secrets_are_not_checked_off_linux(
    cli_runner, tmp_path, monkeypatch, image_is_another_user, platform
):
    # Docker Desktop shares host files into its VM under rules of its own.
    home = tmp_path / "home"
    _init(cli_runner, home)
    monkeypatch.setattr(init_cmd.sys, "platform", platform)

    assert init_cmd.secrets_unreadable_by_image(_secrets(home)) == []


@linux_only
def test_init_warns_when_the_image_cannot_read_the_secrets(
    cli_runner, tmp_path, image_is_another_user, open_umask, fix_operands
):
    home = tmp_path / "home"

    result = _init(cli_runner, home)

    # A warning, not a refusal: an image built with its own MASCOPE_UID reads
    # them as that uid.
    assert result.exit_code == 0
    assert "WARNING" in result.stderr
    assert "postgres_password.txt" in result.stderr
    assert f"belong to uid {os.getuid()}" in result.stderr
    # The directories it writes to were made by the same user, at the umask.
    assert "cannot write to them" in result.stderr
    home = home.resolve()
    plain, recursive = fix_operands(result.stderr)
    assert plain == [str(_secrets(home) / name) for name in IMAGE_READ_SECRETS] + [
        str(home / d) for d in WRITTEN_DIRS
    ]
    # The uploads already in the filestore carry the old owner too.
    assert recursive == [str(home / FILESTORE)]


@linux_only
def test_init_warns_when_the_image_cannot_write_to_its_own_directory(
    cli_runner, tmp_path, image_is_this_user, fix_commands, warning_fix
):
    # The home is the image's uid's own; one directory it writes to has lost
    # its owner's write bit. A chown to that uid would change nothing.
    home = tmp_path / "home"
    _init(cli_runner, home)
    (home / WRITTEN_DIRS[0]).chmod(0o555)

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    assert "WARNING" in result.stderr
    assert "The secrets" not in result.stderr
    logs = home.resolve() / WRITTEN_DIRS[0]
    assert (
        f"The directories {logs} belong to uid {os.getuid()}, as the published "
        "images run, but their own permission bits withhold the write"
    ) in result.stderr
    assert "Give them to that uid" not in result.stderr
    assert "Give their owner back the missing bits (" in result.stderr
    assert fix_commands(warning_fix(result.stderr)) == {"chmod u+rwx": [str(logs)]}


@linux_only
def test_init_warns_when_the_image_cannot_read_its_own_secret(
    cli_runner, tmp_path, image_is_this_user, fix_commands, warning_fix
):
    home = tmp_path / "home"
    _init(cli_runner, home)
    secret = _secrets(home) / "postgres_password.txt"
    secret.chmod(0o200)

    result = _init(cli_runner, home)

    assert result.exit_code == 0
    assert (
        f"The secrets postgres_password.txt in {_secrets(home.resolve())} belong "
        f"to uid {os.getuid()}, as the published images run, but their own "
        "permission bits withhold the read"
    ) in result.stderr
    assert "cannot write to them" not in result.stderr
    assert "Give them to that uid" not in result.stderr
    assert fix_commands(warning_fix(result.stderr)) == {
        "chmod u+r": [str(_secrets(home.resolve()) / "postgres_password.txt")]
    }


@linux_only
def test_init_gives_its_own_filestore_its_bits_back_without_recursing(
    cli_runner, tmp_path, image_is_this_user, fix_commands, warning_fix
):
    # The check reads the filestore directory alone, so a filestore the image
    # owns gets a chmod of that directory, never one over the uploads in it.
    home = tmp_path / "home"
    _init(cli_runner, home)
    store = home / FILESTORE
    store.chmod(0o555)
    try:
        result = _init(cli_runner, home)
    finally:
        store.chmod(0o755)

    assert fix_commands(warning_fix(result.stderr)) == {
        "chmod u+rwx": [str(store.resolve())]
    }


def test_a_warning_on_paths_of_both_owners_names_both_fixes(fix_commands, warning_fix):
    # One secret and one directory of each owner, and a filestore of another
    # uid, paths with spaces: one warning, one fix of all four commands.
    uid = init_cmd.IMAGE_UID
    secrets_dir = Path("/srv/my home/.runtime/secrets")
    unreadable = [
        ("postgres_password.txt", 1001, False),
        ("jwt_secret_key.txt", uid, True),
    ]
    unwritable = [
        init_cmd.UnwritableDir(Path("/data/up loads"), 1001, True),
        init_cmd.UnwritableDir(Path("/srv/my home/.runtime/env/default/logs"), uid),
        init_cmd.UnwritableDir(
            Path("/srv/my home/.runtime/database/backups/prod"), 1001
        ),
    ]

    warning = init_cmd.image_owner_warning(secrets_dir, unreadable, unwritable)

    assert fix_commands(warning_fix(warning)) == {
        "chown": [
            "/srv/my home/.runtime/secrets/postgres_password.txt",
            "/srv/my home/.runtime/database/backups/prod",
        ],
        "chown -R": ["/data/up loads"],
        "chmod u+r": ["/srv/my home/.runtime/secrets/jwt_secret_key.txt"],
        "chmod u+rwx": ["/srv/my home/.runtime/env/default/logs"],
    }
    assert (
        f"The secrets postgres_password.txt in {secrets_dir} belong to uid 1001"
    ) in warning
    assert (
        f"The secrets jwt_secret_key.txt in {secrets_dir} belong to uid {uid}, as "
        "the published images run, but their own permission bits withhold the read"
    ) in warning
    assert (
        "The directories /data/up loads, /srv/my home/.runtime/database/backups/prod "
        "belong to uid 1001, and the published images cannot write to them"
    ) in warning
    assert (
        "The directories /srv/my home/.runtime/env/default/logs belong to uid "
        f"{uid}, as the published images run, but their own permission bits "
        "withhold the write"
    ) in warning
    assert "Give them to that uid" not in warning
    assert f"Give those of another uid to uid {uid}, and give uid {uid} back" in (
        warning
    )


@pytest.mark.parametrize(
    ("unreadable", "unwritable", "expected"),
    [
        pytest.param(
            [("jwt_secret_key.txt", init_cmd.IMAGE_UID, True)],
            [init_cmd.UnwritableDir(Path("/data/uploads"), 1001, True)],
            {
                "chown -R": ["/data/uploads"],
                "chmod u+r": ["/srv/home/.runtime/secrets/jwt_secret_key.txt"],
            },
            id="own-secret-other-filestore",
        ),
        pytest.param(
            [("postgres_password.txt", 1001, False)],
            [
                init_cmd.UnwritableDir(
                    Path("/srv/home/.runtime/env/default/logs"), init_cmd.IMAGE_UID
                )
            ],
            {
                "chown": ["/srv/home/.runtime/secrets/postgres_password.txt"],
                "chmod u+rwx": ["/srv/home/.runtime/env/default/logs"],
            },
            id="other-secret-own-dirs",
        ),
    ],
)
def test_a_warning_with_one_kind_of_each_owner_names_both_advices(
    fix_commands, warning_fix, unreadable, unwritable, expected
):
    # Only the secrets, or only the directories, are another uid's: the
    # advice still asks for both the chown and the missing bits.
    uid = init_cmd.IMAGE_UID
    secrets_dir = Path("/srv/home/.runtime/secrets")

    warning = init_cmd.image_owner_warning(secrets_dir, unreadable, unwritable)

    assert fix_commands(warning_fix(warning)) == expected
    assert f"Give those of another uid to uid {uid}, and give uid {uid} back" in (
        warning
    )
    assert "Give their owner back the missing bits" not in warning
    assert "Give them to that uid" not in warning


# --- a path of another uid whose own owner bits are closed too ---
#
# A chown leaves the bits as they are, so such a path needs both the chown
# and the chmod. The tests play the chown by making the image's uid the
# runner's, as a real one would make the runner's file the image's.


def _apply_fix(fix, fix_commands, monkeypatch):
    """
    Do to the files what ``fix`` says, without root: its chmods on the paths
    named, its chowns by making the image's uid the owner's, the runner's.
    Every path a test hands it is the runner's, so a chown of some is a chown
    of all.
    """
    commands = fix_commands(fix)
    for path in commands.get("chmod u+r", []):
        Path(path).chmod(stat.S_IMODE(Path(path).stat().st_mode) | stat.S_IRUSR)
    for path in commands.get("chmod u+rwx", []):
        Path(path).chmod(stat.S_IMODE(Path(path).stat().st_mode) | stat.S_IRWXU)
    if "chown" in commands or "chown -R" in commands:
        monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid())


@linux_only
def test_a_closed_directory_of_another_uid_is_given_its_bits_in_one_run(
    tmp_path, monkeypatch, image_is_another_user, fix_commands
):
    logs = tmp_path / WRITTEN_DIRS[0]
    logs.mkdir(parents=True)
    logs.chmod(0o555)
    try:
        unwritable = init_cmd.dirs_unwritable_by_image(tmp_path)
        assert unwritable == [init_cmd.UnwritableDir(logs, os.getuid(), False, True)]
        fix = init_cmd.image_owner_fix_for(tmp_path, [], unwritable)

        assert fix_commands(fix) == {"chown": [str(logs)], "chmod u+rwx": [str(logs)]}
        assert fix.index("chown") < fix.index("chmod")
        _apply_fix(fix, fix_commands, monkeypatch)
        assert init_cmd.dirs_unwritable_by_image(tmp_path) == []
    finally:
        logs.chmod(0o755)


@linux_only
def test_a_closed_secret_of_another_uid_is_given_its_bits_in_one_run(
    tmp_path, monkeypatch, image_is_another_user, fix_commands
):
    secret = tmp_path / "postgres_password.txt"
    secret.write_text("x\n")
    secret.chmod(0o200)

    unreadable = init_cmd.secrets_unreadable_by_image(tmp_path)
    assert unreadable == [("postgres_password.txt", os.getuid(), True)]
    fix = init_cmd.image_owner_fix_for(tmp_path, unreadable, [])

    assert fix_commands(fix) == {"chown": [str(secret)], "chmod u+r": [str(secret)]}
    assert fix.index("chown") < fix.index("chmod")
    _apply_fix(fix, fix_commands, monkeypatch)
    assert init_cmd.secrets_unreadable_by_image(tmp_path) == []


@linux_only
def test_a_closed_filestore_of_another_uid_gets_a_chmod_of_its_directory(
    tmp_path, monkeypatch, image_is_another_user, fix_commands
):
    store = tmp_path / FILESTORE
    store.mkdir(parents=True)
    store.chmod(0o555)
    try:
        unwritable = init_cmd.dirs_unwritable_by_image(tmp_path)
        fix = init_cmd.image_owner_fix_for(tmp_path, [], unwritable)

        # The chown takes in the uploads, the chmod the directory alone.
        assert fix_commands(fix) == {
            "chown -R": [str(store)],
            "chmod u+rwx": [str(store)],
        }
        assert fix.index("chown -R") < fix.index("chmod")
        _apply_fix(fix, fix_commands, monkeypatch)
        assert init_cmd.dirs_unwritable_by_image(tmp_path) == []
    finally:
        store.chmod(0o755)


@linux_only
@pytest.mark.parametrize("closed", [False, True])
def test_a_chown_alone_leaves_a_closed_path_flagged(
    tmp_path, monkeypatch, image_is_another_user, fix_commands, split_fix, closed
):
    # Full owner bits: the chown alone, as before, and it is enough. Closed
    # ones: a chown alone would leave the path flagged for a second run.
    logs = tmp_path / WRITTEN_DIRS[0]
    logs.mkdir(parents=True)
    logs.chmod(0o555 if closed else 0o755)
    try:
        unwritable = init_cmd.dirs_unwritable_by_image(tmp_path)
        fix = init_cmd.image_owner_fix_for(tmp_path, [], unwritable)
        chown_alone = f"sudo chown {init_cmd.IMAGE_UID} {logs}"

        if not closed:
            assert split_fix(fix) == ([str(logs)], [])
            assert fix == chown_alone
        _apply_fix(chown_alone, fix_commands, monkeypatch)
        flagged = init_cmd.dirs_unwritable_by_image(tmp_path)
    finally:
        logs.chmod(0o755)

    assert flagged == (
        [init_cmd.UnwritableDir(logs, os.getuid(), False, True)] if closed else []
    )


def test_a_warning_on_closed_paths_of_another_uid_names_their_bits(
    fix_commands, warning_fix
):
    # Only paths of another uid, some closed by their own bits too: the
    # advice does not read as a chown alone, and names the closed paths.
    secrets_dir = Path("/srv/home/.runtime/secrets")
    unreadable = [
        ("postgres_password.txt", 1001, True),
        ("jwt_secret_key.txt", 1001, False),
    ]
    unwritable = [
        init_cmd.UnwritableDir(Path("/data/uploads"), 1001, True, True),
        init_cmd.UnwritableDir(Path("/srv/home/.runtime/env/default/logs"), 1001),
    ]

    warning = init_cmd.image_owner_warning(secrets_dir, unreadable, unwritable)

    assert fix_commands(warning_fix(warning)) == {
        "chown": [
            "/srv/home/.runtime/secrets/postgres_password.txt",
            "/srv/home/.runtime/secrets/jwt_secret_key.txt",
            "/srv/home/.runtime/env/default/logs",
        ],
        "chown -R": ["/data/uploads"],
        "chmod u+r": ["/srv/home/.runtime/secrets/postgres_password.txt"],
        "chmod u+rwx": ["/data/uploads"],
    }
    assert (
        "The own permission bits of postgres_password.txt withhold the read from "
        "their owner too, which a chown leaves as they are."
    ) in warning
    assert (
        "The own permission bits of /data/uploads withhold the write from their "
        "owner too, which a chown leaves as they are."
    ) in warning
    assert "Give them to that uid and give it back the missing bits (sudo" in warning
    assert "Give them to that uid (" not in warning


def test_a_warning_on_a_closed_secret_of_another_uid_alone_names_its_bits(
    fix_commands, warning_fix
):
    # Another uid's secret closed by its own bits, and no closed directory:
    # the advice still does not read as a chown alone.
    secrets_dir = Path("/srv/home/.runtime/secrets")
    unreadable = [("postgres_password.txt", 1001, True)]
    unwritable = [init_cmd.UnwritableDir(Path("/srv/b"), 1001)]

    warning = init_cmd.image_owner_warning(secrets_dir, unreadable, unwritable)

    assert fix_commands(warning_fix(warning)) == {
        "chown": ["/srv/home/.runtime/secrets/postgres_password.txt", "/srv/b"],
        "chmod u+r": ["/srv/home/.runtime/secrets/postgres_password.txt"],
    }
    assert (
        "The own permission bits of postgres_password.txt withhold the read from "
        "their owner too, which a chown leaves as they are."
    ) in warning
    assert "Give them to that uid and give it back the missing bits (sudo" in warning
    assert "Give them to that uid (" not in warning


def test_a_warning_on_closed_paths_of_both_owners_names_their_bits(
    fix_commands, warning_fix
):
    uid = init_cmd.IMAGE_UID
    secrets_dir = Path("/srv/home/.runtime/secrets")
    unreadable = [("jwt_secret_key.txt", uid, True)]
    unwritable = [init_cmd.UnwritableDir(Path("/srv/b"), 1001, False, True)]

    warning = init_cmd.image_owner_warning(secrets_dir, unreadable, unwritable)

    assert fix_commands(warning_fix(warning)) == {
        "chown": ["/srv/b"],
        "chmod u+r": ["/srv/home/.runtime/secrets/jwt_secret_key.txt"],
        "chmod u+rwx": ["/srv/b"],
    }
    assert (
        f"Give those of another uid to uid {uid}, and give uid {uid} back the "
        "missing bits on its own and on those that lack them (sudo"
    ) in warning
    assert "on its own (sudo" not in warning


@linux_only
def test_the_fix_quotes_a_home_with_a_space(
    cli_runner, tmp_path, image_is_another_user, open_umask, fix_operands
):
    home = (tmp_path / "my home; rm -rf x").resolve()

    result = _init(cli_runner, home)

    plain, recursive = fix_operands(result.stderr)
    assert plain == [str(_secrets(home) / name) for name in IMAGE_READ_SECRETS] + [
        str(home / d) for d in WRITTEN_DIRS
    ]
    assert recursive == [str(home / FILESTORE)]
    # Never the Postgres data directory, which the postgres image's user owns,
    # nor the transfer directory, nor anything recursive over the home.
    for path in plain + recursive:
        assert not path.startswith(str(home / ".runtime" / "database" / "prod"))
        assert not path.startswith(str(home / ".runtime" / "database" / "transfer"))
        assert path not in (str(home), str(home / ".runtime"))


@linux_only
@pytest.mark.parametrize(
    ("mode", "same_group", "writable"),
    [
        (0o775, True, True),  # the image's group may write to it
        (0o755, True, False),  # its group may not
        (0o765, True, False),  # write without search takes no new file
        (0o757, False, True),  # anyone may write to it
        (0o776, False, False),  # nor without the others' search bit
        (0o775, False, False),  # another group's directory
    ],
)
def test_a_directory_of_another_owner_is_written_by_group_or_others(
    tmp_path, monkeypatch, mode, same_group, writable
):
    monkeypatch.setattr(init_cmd, "IMAGE_UID", os.getuid() + 1)
    monkeypatch.setattr(
        init_cmd, "IMAGE_GID", os.getgid() if same_group else os.getgid() + 1
    )
    logs = tmp_path / WRITTEN_DIRS[0]
    logs.mkdir(parents=True)
    logs.chmod(mode)

    unwritable = init_cmd.dirs_unwritable_by_image(tmp_path)

    assert unwritable == (
        [] if writable else [init_cmd.UnwritableDir(logs, os.getuid(), False)]
    )


@linux_only
@pytest.mark.parametrize(
    ("mode", "writable"), [(0o300, True), (0o577, False), (0o277, False)]
)
def test_the_owners_bits_decide_for_a_directorys_owner(
    tmp_path, image_is_this_user, mode, writable
):
    backups = tmp_path / WRITTEN_DIRS[1]
    backups.mkdir(parents=True)
    backups.chmod(mode)
    try:
        unwritable = init_cmd.dirs_unwritable_by_image(tmp_path)
    finally:
        backups.chmod(0o700)

    assert unwritable == (
        [] if writable else [init_cmd.UnwritableDir(backups, os.getuid(), False, True)]
    )


@linux_only
def test_a_symlinked_filestore_is_checked_where_it_is(tmp_path, image_is_another_user):
    # A filestore on a data volume: the link's own bits say nothing.
    volume = tmp_path / "volume" / "store"
    volume.mkdir(parents=True)
    volume.chmod(0o755)
    link = tmp_path / "home" / FILESTORE
    link.parent.mkdir(parents=True)
    link.symlink_to(volume)

    unwritable = init_cmd.dirs_unwritable_by_image(tmp_path / "home")

    assert unwritable == [init_cmd.UnwritableDir(volume, os.getuid(), True)]


@linux_only
def test_a_filestore_of_its_own_is_checked_and_not_the_envs(
    tmp_path, image_is_another_user
):
    own = tmp_path / "store"
    own.mkdir()
    own.chmod(0o755)
    env_store = tmp_path / "home" / ".runtime" / "env" / "site" / "filestore"
    env_store.mkdir(parents=True)
    env_store.chmod(0o755)
    logs = env_store.parent / "logs"
    logs.mkdir()
    logs.chmod(0o755)

    unwritable = init_cmd.dirs_unwritable_by_image(tmp_path / "home", "site", own)

    assert unwritable == [
        init_cmd.UnwritableDir(own, os.getuid(), True),
        init_cmd.UnwritableDir(logs, os.getuid(), False),
    ]


@linux_only
def test_a_missing_directory_is_not_reported(tmp_path, image_is_another_user):
    assert init_cmd.dirs_unwritable_by_image(tmp_path) == []


@linux_only
def test_a_missing_filestore_of_its_own_is_reported_missing(
    tmp_path, image_is_this_user
):
    # Never made by the CLI: it may be a volume not mounted yet. Docker would
    # create it owned by root, so it is named, with a fix that makes it.
    store = tmp_path / "volume" / "store"

    unwritable = init_cmd.dirs_unwritable_by_image(tmp_path / "home", "site", store)

    assert unwritable == [init_cmd.UnwritableDir(store, 0, True, missing=True)]
    assert not store.exists()


@linux_only
def test_a_dangling_filestore_link_is_a_path_of_its_own(tmp_path, image_is_this_user):
    # The env's filestore linked to a data volume that is not mounted.
    volume = tmp_path / "volume" / "store"
    link = tmp_path / "home" / FILESTORE
    link.parent.mkdir(parents=True)
    link.symlink_to(volume)

    assert init_cmd.filestore_is_the_envs(tmp_path / "home", "default", link) is False
    assert init_cmd.dirs_unwritable_by_image(tmp_path / "home", "default", link) == [
        init_cmd.UnwritableDir(volume, 0, True, missing=True)
    ]


@linux_only
def test_a_missing_filestore_of_the_envs_own_is_not_reported(
    tmp_path, image_is_this_user
):
    # `prod up` makes that one before compose starts.
    home = tmp_path / "home"
    store = home / ".runtime" / "env" / "site" / "filestore"

    assert init_cmd.filestore_is_the_envs(home, "site", store) is True
    assert init_cmd.dirs_unwritable_by_image(home, "site", store) == []


def test_the_fix_makes_a_missing_filestore_and_gives_it_to_the_image(
    fix_commands,
):
    store = Path("/data/up loads")
    missing = init_cmd.UnwritableDir(store, 0, True, missing=True)

    fix = init_cmd.image_owner_fix([], [missing])

    assert fix.startswith("sudo mkdir -p ")
    assert fix_commands(fix) == {"mkdir -p": [str(store)], "chown": [str(store)]}


def test_the_warning_names_a_missing_filestore(tmp_path, fix_commands, warning_fix):
    store = tmp_path / "up loads"
    missing = init_cmd.UnwritableDir(store, 0, True, missing=True)

    warning = init_cmd.image_owner_warning(tmp_path / "secrets", [], [missing])

    assert f"The filestore {store} does not exist" in warning
    assert "owned by root" in warning
    assert "mount the volume it belongs on" in warning
    assert fix_commands(warning_fix(warning)) == {
        "mkdir -p": [str(store)],
        "chown": [str(store)],
    }


def test_the_warning_names_a_missing_filestore_beside_other_paths(
    tmp_path, fix_commands, warning_fix
):
    store = tmp_path / "up loads"
    logs = tmp_path / "logs"
    found = [
        init_cmd.UnwritableDir(store, 0, True, missing=True),
        init_cmd.UnwritableDir(logs, 1001, False),
    ]

    warning = init_cmd.image_owner_warning(tmp_path / "secrets", [], found)

    assert f"The filestore {store} does not exist" in warning
    assert f"The directories {logs} belong to uid 1001" in warning
    assert "makes the missing filestore too" in warning
    assert fix_commands(warning_fix(warning)) == {
        "mkdir -p": [str(store)],
        "chown": [str(logs), str(store)],
    }


@linux_only
@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_directories_are_not_checked_off_linux(
    cli_runner, tmp_path, monkeypatch, image_is_another_user, open_umask, platform
):
    home = tmp_path / "home"
    _init(cli_runner, home)
    monkeypatch.setattr(init_cmd.sys, "platform", platform)

    assert init_cmd.dirs_unwritable_by_image(home) == []


@linux_only
def test_init_is_quiet_when_the_image_can_read_the_secrets(
    cli_runner, tmp_path, image_is_this_user
):
    result = _init(cli_runner, tmp_path / "home")

    assert result.exit_code == 0
    assert "WARNING" not in result.output
