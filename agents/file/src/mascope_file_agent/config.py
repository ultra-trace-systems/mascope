"""Configuration handling for the bundled (production) File Agent.

The user edits exactly one file: ``config.toml`` at the root of the agent's
data directory (``%APPDATA%\\Mascope\\FileAgent``). On every start the agent
merges that file over built-in defaults and regenerates the runtime-format
config (``.runtime/env/prod/prod.mascope.toml``) that the mascope_runtime
config loader expects. The nested runtime file is an implementation detail;
users never need to touch it, and schema changes are absorbed by the merge
instead of requiring a config reset.
"""

import contextlib
import os
import re
import ssl
import tempfile
import time
import tomllib
from urllib.parse import urlsplit


CONFIG_FILENAME = "config.toml"

#: The service a File Agent pairs and uploads as, and the one a credential
#: paired before ``paired_as`` was recorded belongs to.
SERVICE_NAME = "file-agent"

#: What the server accepts as an instrument name: letters, digits and hyphens,
#: at most 64 of them. The name is the first underscore-separated segment of
#: an uploaded file name, so an underscore would end it early.
INSTRUMENT_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

#: Windows keeps a file locked while another process has it open, so the
#: atomic replace in write_user_config retries briefly before giving up.
_REPLACE_ATTEMPTS = 5
_REPLACE_RETRY_DELAY_S = 0.2

#: Settings the agent cannot run without.
REQUIRED_SETTINGS = ("host", "access_token", "source")

#: Built-in defaults for the optional settings.
DEFAULT_SETTINGS = {
    "mask": "*.raw",
    "timeout": 3,
    "recursive": False,
    # TLS verification is on by default; a self-signed or plain-HTTP dev
    # deployment turns it off. Kept as a real boolean so False survives the
    # merge (an empty string would fall back to the default).
    "verify_tls": True,
    # Full path of a PEM file of CA certificates. Set, the server's
    # certificate is verified against that file and nothing else. Empty means
    # the public authorities of the certifi bundle that requests ships.
    "ca_bundle": "",
    # IANA timezone of this instrument PC, sent with each upload so the
    # converter can resolve the acquisition time to UTC. Empty means
    # auto-detect from the operating system.
    "timezone": "",
    # Name of the instrument this machine watches, reported when pairing and
    # with each upload so the server can file uploads under it without
    # reading it from the file name. Empty means unset.
    "instrument": "",
    "filename_prefix": "",
    "filename_suffix": "",
    # The service the access token was paired as, written with every token
    # the agent saves: the server accepts the token under that name only.
    # Empty for a token saved before the name was recorded, which is a File
    # Agent's.
    "paired_as": "",
    # The catch-up at start: files that arrived while the agent was stopped
    # are uploaded if they are at most this many days old, at most this many
    # of them, the newest first. 0 for either turns the catch-up off.
    "catch_up_days": 7,
    "catch_up_files": 1000,
}

USER_CONFIG_HEADER = """\
# Mascope File Agent configuration
#
#   host         - Mascope server address, e.g. "mascope.example.com"
#   access_token - this machine's credential, obtained by pairing during
#                  setup and renewed automatically. Do not edit it by hand;
#                  to pair again (after revoking the machine, or if the
#                  credential expired while the agent was offline) just
#                  start the agent - it checks with the server and offers
#                  to pair when the credential is no longer accepted.
#   paired_as    - the service the credential was paired as, written with
#                  it; absent, it is "file-agent". Do not edit it by hand:
#                  the server accepts the credential under that name only
#   source       - full path of the folder to watch for new data files
#   mask         - pattern of the files to upload, e.g. "*.raw"
#   recursive    - true to also watch subfolders of source (the agent's own
#                  failed_uploads folder is always excluded)
#   verify_tls   - true to verify the server's TLS certificate (the default);
#                  set false only for a self-signed or plain-HTTP dev server:
#                  the agent then sends its credential and its files to
#                  whoever answers at the server's address
#   ca_bundle    - full path of a PEM file with your organisation's root CA
#                  certificate, when the server's certificate comes from its
#                  own certificate authority (CA). The file of an issuing CA
#                  alone does not work. Only the authorities in the file are
#                  then trusted. Leave empty for a server with a publicly
#                  trusted certificate. The agent does not read the Windows
#                  certificate store
#   timezone     - IANA timezone of this machine, e.g. "Europe/Helsinki",
#                  reported with each upload so acquisition times are stored
#                  in UTC correctly. Leave empty to detect it automatically;
#                  set it when detection is wrong, which happens because
#                  Windows names a group of zones rather than a city
#   instrument   - name of the instrument this machine watches, e.g.
#                  "Orbi-Lab2" (letters, digits and hyphens). Reported when
#                  pairing and with each upload, and the server files this
#                  machine's data under it. Required: the agent refuses to
#                  start without one rather than upload into whatever the
#                  file names spell
#   filename_prefix / filename_suffix
#                - optional text added to each file name on upload; the
#                  guided setup offers a prefix when the file names do not
#                  start with an instrument name the server can read
#   catch_up_days / catch_up_files
#                - at start, the agent uploads the files that arrived in
#                  the watched folder while it was stopped: those at most
#                  catch_up_days old (7), at most catch_up_files of them
#                  (1000), the newest first. 0 for either turns it off
#
# Restart the agent after changing this file. To re-run the guided setup,
# start the agent with the --setup flag.
"""


class ConfigError(Exception):
    """A configuration problem the user must fix; message is user-facing."""


def toml_str(value: str) -> str:
    """Format a Python string as a TOML string value.

    Prefers literal (single-quoted) strings so Windows paths need no
    escaping; falls back to a basic string with escapes when the value
    contains a single quote or control characters.

    :param value: The string to format
    :type value: str
    :return: A TOML representation including quotes
    :rtype: str
    """
    if "'" not in value and not any(ord(c) < 32 for c in value):
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    for char, escape in (("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t")):
        escaped = escaped.replace(char, escape)
    return f'"{escaped}"'


def is_valid_instrument(value: str) -> bool:
    """Whether ``value`` is an instrument name the server will accept.

    :param value: The candidate name
    :type value: str
    :return: True for letters, digits and hyphens only, up to 64 characters
    :rtype: bool
    """
    return bool(INSTRUMENT_RE.match(value))


def normalize_host(raw: str) -> str:
    """Normalize a user-entered server address.

    Accepts bare hostnames, full URLs and addresses with trailing slashes
    or paths. An explicit ``http://`` scheme is preserved (for plain-HTTP
    servers); ``https://`` is stripped since it is the production default.

    :param raw: The address as typed by the user
    :type raw: str
    :return: A normalized host, e.g. ``mascope.example.com``
    :rtype: str
    """
    host = raw.strip()
    if not host:
        return ""
    if "://" in host:
        parts = urlsplit(host)
        if parts.scheme.lower() == "http":
            return f"http://{parts.netloc}"
        return parts.netloc
    return host.split("/")[0].rstrip()


def base_url(host: str) -> str:
    """Build the server base URL from a configured host.

    :param host: Configured host, with or without an explicit scheme
    :type host: str
    :return: Base URL, defaulting to https when no scheme is given
    :rtype: str
    """
    if host.startswith(("http://", "https://")):
        return host
    return f"https://{host}"


def merge_settings(user_settings: dict) -> dict:
    """Overlay user settings on the built-in defaults.

    Unknown keys are dropped, so removed settings never break an upgrade;
    missing keys fall back to defaults, so new settings never require a
    config reset.

    :param user_settings: The ``[file-agent]`` section of the user config
    :type user_settings: dict
    :return: Complete settings dict
    :rtype: dict
    """
    settings = dict(DEFAULT_SETTINGS)
    for key in (*REQUIRED_SETTINGS, *DEFAULT_SETTINGS):
        value = user_settings.get(key)
        if value not in (None, ""):
            settings[key] = value
    for key in REQUIRED_SETTINGS:
        settings.setdefault(key, "")
    return settings


def validate_catch_up(settings: dict) -> None:
    """Refuse catch-up bounds that are not numbers of zero or more.

    :param settings: Settings dict as returned by :func:`merge_settings`
    :type settings: dict
    :raises ConfigError: When ``catch_up_days`` is not a number of zero or
        more, or ``catch_up_files`` is not a whole number of zero or more
    """
    days = settings.get("catch_up_days", DEFAULT_SETTINGS["catch_up_days"])
    files = settings.get("catch_up_files", DEFAULT_SETTINGS["catch_up_files"])
    # bool is an int to Python, and true is no number of days.
    if isinstance(days, bool) or not isinstance(days, (int, float)) or days < 0:
        raise ConfigError(
            f"'catch_up_days' must be a number of days, 0 or more: {days!r}. "
            "0 turns the catch-up at start off."
        )
    if isinstance(files, bool) or not isinstance(files, int) or files < 0:
        raise ConfigError(
            f"'catch_up_files' must be a whole number, 0 or more: {files!r}. "
            "0 turns the catch-up at start off."
        )


def validate_ca_bundle(ca_bundle: str) -> None:
    """Refuse a CA bundle the server's certificate cannot be verified against.

    Loaded here as every request will load it, so that a bundle that is
    missing or damaged stops the agent where someone is looking, rather than
    failing each upload.

    :param ca_bundle: The ``ca_bundle`` setting; empty when none is set
    :type ca_bundle: str
    :raises ConfigError: When a bundle is set and is not a file, cannot be
        read, or holds no PEM certificate; the message names the path
    """
    if not isinstance(ca_bundle, str):
        raise ConfigError(
            f"'ca_bundle' must be the path of a PEM file, in quotes: {ca_bundle!r}"
        )
    if not ca_bundle:
        return
    if not os.path.isfile(ca_bundle):
        raise ConfigError(
            f"The CA bundle does not exist, or is not a file: {ca_bundle}\n"
            "Set 'ca_bundle' to the full path of a PEM file of CA certificates."
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile=ca_bundle)
        # A file of revocation lists alone loads without an error.
        holds_certificate = context.cert_store_stats()["x509"] > 0
    except ssl.SSLError:  # an OSError too, so ahead of it
        holds_certificate = False
    except OSError as e:
        raise ConfigError(
            f"The CA bundle could not be read: {ca_bundle}\nDetails: {e}"
        ) from e
    if not holds_certificate:
        raise ConfigError(
            f"The CA bundle holds no certificate in PEM form: {ca_bundle}\n"
            "A PEM file is text with a line 'BEGIN CERTIFICATE'. When exporting "
            "a certificate from Windows, choose 'Base-64 encoded X.509 (.CER)'."
        )


def request_verify(verify_tls: bool, ca_bundle: str | None) -> bool | str:
    """What ``requests`` takes as ``verify`` for the two TLS settings.

    A path makes the file the whole trust: ``requests`` then reads neither the
    ``certifi`` bundle nor ``REQUESTS_CA_BUNDLE``. Verification that is off
    stays off, whatever bundle is set.

    :param verify_tls: The ``verify_tls`` setting
    :type verify_tls: bool
    :param ca_bundle: The ``ca_bundle`` setting; empty or None when none is set
    :type ca_bundle: str | None
    :return: The bundle's path, or ``verify_tls`` as it is
    :rtype: bool | str
    """
    return ca_bundle if verify_tls and ca_bundle else verify_tls


def missing_settings(settings: dict) -> list[str]:
    """List the required settings that are absent or empty.

    :param settings: Settings dict as returned by :func:`merge_settings`
    :type settings: dict
    :return: Names of missing required settings
    :rtype: list[str]
    """
    return [key for key in REQUIRED_SETTINGS if not settings.get(key)]


def load_user_config(config_path: str) -> dict:
    """Load and merge the user-facing ``config.toml``.

    :param config_path: Full path of the user config file
    :type config_path: str
    :return: Complete settings dict
    :rtype: dict
    :raises ConfigError: If the file is not valid TOML, or ``ca_bundle`` in it
        is not a string
    """
    try:
        with open(config_path, "rb") as file:
            raw = tomllib.load(file)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(
            f"Could not read the configuration file:\n  {config_path}\n"
            f"TOML syntax error: {e}\n"
            "Fix the file, or delete it and restart the agent to run "
            "the guided setup again."
        ) from e
    settings = merge_settings(raw.get("file-agent", {}))
    # Here and not with the check of the file it names: both files written
    # from these settings, and the guided setup, take it for a string.
    if not isinstance(settings["ca_bundle"], str):
        raise ConfigError(
            "'ca_bundle' must be the path of a PEM file, in quotes: "
            f"{settings['ca_bundle']!r}\nUpdate it in {config_path}."
        )
    return settings


def load_legacy_config(env_path: str) -> dict | None:
    """Read settings from a pre-config.toml install, if one exists.

    Earlier agent versions had users edit
    ``.runtime/env/prod/prod.mascope.toml`` directly. If that file exists
    and was actually configured (a token was filled in), its settings are
    carried over so existing installs upgrade without re-entering anything.

    :param env_path: Path of the ``.runtime/env/prod`` directory
    :type env_path: str
    :return: Settings dict, or None if there is nothing to migrate
    :rtype: dict | None
    """
    legacy_path = os.path.join(env_path, "prod.mascope.toml")
    if not os.path.exists(legacy_path):
        return None
    try:
        with open(legacy_path, "rb") as file:
            raw = tomllib.load(file)
    except tomllib.TOMLDecodeError:
        return None
    section = raw.get("file-agent", {})
    if not section.get("access_token"):
        return None  # never configured; just an initialized template
    return merge_settings(section)


def write_user_config(config_path: str, settings: dict) -> None:
    """Write the user-facing ``config.toml``.

    :param config_path: Full path of the user config file
    :type config_path: str
    :param settings: Complete settings dict
    :type settings: dict
    """
    lines = [
        USER_CONFIG_HEADER,
        "[file-agent]",
        f"host = {toml_str(settings['host'])}",
        f"access_token = {toml_str(settings['access_token'])}",
    ]
    # Beside the credential it belongs to, and with no commented-out line
    # when there is none: it is written with the token, not set by hand.
    if settings.get("paired_as"):
        lines.append(f"paired_as = {toml_str(settings['paired_as'])}")
    lines += [
        f"source = {toml_str(settings['source'])}",
        f"mask = {toml_str(settings['mask'])}",
        f"recursive = {'true' if settings['recursive'] else 'false'}",
        f"verify_tls = {'true' if settings.get('verify_tls', True) else 'false'}",
        f"timeout = {settings['timeout']}",
    ]
    for key in (
        "ca_bundle",
        "instrument",
        "timezone",
        "filename_prefix",
        "filename_suffix",
    ):
        if settings.get(key):
            lines.append(f"{key} = {toml_str(settings[key])}")
        else:
            lines.append(f"# {key} = ''")
    # Written only when set away from the default, so that a later release
    # can change the default for every install that never chose one.
    for key in ("catch_up_days", "catch_up_files"):
        value = settings.get(key, DEFAULT_SETTINGS[key])
        if value != DEFAULT_SETTINGS[key]:
            lines.append(f"{key} = {value}")
        else:
            lines.append(f"# {key} = {DEFAULT_SETTINGS[key]}")

    # Written to a temporary file and moved into place, so an interrupted write
    # cannot leave a truncated config. Token renewal rewrites this file
    # unattended on a running instrument PC, where a power cut mid-write would
    # otherwise cost the machine its credential and its settings, and the agent
    # would come back up needing a full on-site re-pair. os.replace is atomic
    # within a directory on both POSIX and Windows.
    directory = os.path.dirname(os.path.abspath(config_path)) or "."
    os.makedirs(directory, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(
        dir=directory, prefix=".config.", suffix=".toml.tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
            file.flush()
            os.fsync(file.fileno())
        # On Windows the replace fails while anything else holds the file open -
        # an editor, an indexer, a virus scanner mid-scan - and those handles are
        # transient. Retrying briefly turns "the rotated token was not saved"
        # into a pause, which matters because the unsaved token is what the
        # agent needs at its next restart.
        for attempt in range(_REPLACE_ATTEMPTS):
            try:
                os.replace(temp_path, config_path)
                break
            except PermissionError:
                if attempt == _REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(_REPLACE_RETRY_DELAY_S)
    except BaseException:
        # Leave the existing config untouched and take the partial file with us.
        with contextlib.suppress(OSError):
            os.unlink(temp_path)
        raise


def write_runtime_config(env_path: str, settings: dict, mascope_path: str) -> None:
    """Generate the runtime-format config consumed by mascope_runtime.

    Regenerated on every start from ``config.toml``; never edited by hand.
    Paths are written absolute so nothing resolves into the nested runtime
    env directory (logs land in ``<mascope_path>/logs``, visible next to
    the user config).

    :param env_path: Path of the ``.runtime/env/prod`` directory
    :type env_path: str
    :param settings: Complete settings dict
    :type settings: dict
    :param mascope_path: The agent's data directory (MASCOPE_PATH)
    :type mascope_path: str
    """
    log_path = os.path.join(mascope_path, "logs")
    lines = [
        "# GENERATED FILE - DO NOT EDIT",
        f"# Regenerated on every agent start from {CONFIG_FILENAME} in",
        f"# {mascope_path}",
        "",
        "[meta]",
        "log_level = 'info'",
        "description = 'Mascope File Agent'",
        "",
        "[file-agent]",
        "log_level = 'info'",
        f"log_path = {toml_str(log_path)}",
        "color = 'purple'",
        f"mask = {toml_str(settings['mask'])}",
        f"timeout = {settings['timeout']}",
        f"source = {toml_str(settings['source'])}",
        f"recursive = {'true' if settings['recursive'] else 'false'}",
        f"verify_tls = {'true' if settings.get('verify_tls', True) else 'false'}",
        f"host = {toml_str(settings['host'])}",
        f"access_token = {toml_str(settings['access_token'])}",
    ]
    # The agent reads its settings from this generated file, not from
    # config.toml, so anything the user can set has to be carried across here
    # too - a key written to config.toml but missing from this list is silently
    # inert.
    for key in (
        "ca_bundle",
        "instrument",
        "timezone",
        "filename_prefix",
        "filename_suffix",
    ):
        if settings.get(key):
            lines.append(f"{key} = {toml_str(settings[key])}")
    for key in ("catch_up_days", "catch_up_files"):
        lines.append(f"{key} = {settings.get(key, DEFAULT_SETTINGS[key])}")
    runtime_config_path = os.path.join(env_path, "prod.mascope.toml")
    with open(runtime_config_path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
