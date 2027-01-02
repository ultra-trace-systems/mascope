"""How the agent verifies the server's certificate: ``verify_tls``, ``ca_bundle``.

Hermetic but for a server on loopback, which the last tests put behind the
throwaway certificates in ``tests/tls``.
"""

import http.server
import os
import shutil
import ssl
import threading
import tomllib
from types import SimpleNamespace

import pytest
import requests

import mascope_sdk
from mascope_file_agent import Agent, AgentSettings, config, identity, main, wizard
from mascope_file_agent.status import StatusFollower
from mascope_sdk.exceptions import MascopeConnectionError, PermissionDeniedError


TLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tls")
#: Signed SERVER.
CA = os.path.join(TLS, "ca.pem")
#: Signed nothing.
OTHER_CA = os.path.join(TLS, "other-ca.pem")
SERVER = os.path.join(TLS, "localhost.pem")
SERVER_KEY = os.path.join(TLS, "localhost.key")
#: PEM, and no certificate.
CRL = os.path.join(TLS, "crl.pem")
#: When SERVER expires, the first of them, and the tests against a server
#: with it.
EXPIRY = "Nov 29 03:33:42 2126 GMT"

#: As requests has it, before conftest's ``no_network`` refuses every request.
SESSION_REQUEST = requests.sessions.Session.request


class Logger:
    def __init__(self):
        self.lines = []

    def __getattr__(self, level):
        return lambda message: self.lines.append((level, message))

    def warnings(self):
        return [message for level, message in self.lines if level == "warning"]


# --- every request ---


class Server:
    """Stands in for the server under every request, and keeps its ``verify``."""

    BODIES = {
        "version": (
            b'{"data": {"capabilities": {"files_listed_by_source_filename": true}}}'
        ),
        "auth/pairing/start": (
            b'{"user_code": "BCD-234", "device_code": "d", "expires_in": 600}'
        ),
        "auth/pairing/poll": b'{"status": "approved", "access_token": "paired"}',
        "auth/devices/token": b'{"data": {"access_token": "new", "expires_in": 60}}',
    }

    def __init__(self):
        self.asked = []

    def request(self, method, url, **kwargs):
        method, path = method.upper(), url.split("/api/")[1]
        self.asked.append((method, path, kwargs["verify"]))
        response = requests.Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response.headers["Location"] = "/api/sample/files/upload/tus/1"
        response.headers["Upload-Offset"] = "0"
        response._content = self.BODIES.get(path, b"{}")
        if method == "PATCH":
            # Lost once, so that the offset is asked for; then refused, so
            # that the abandoned upload is deleted.
            if [asked[0] for asked in self.asked].count("PATCH") == 1:
                raise requests.exceptions.ConnectionError("dropped")
            response.status_code = 403
        return response


@pytest.mark.parametrize(
    "verify_tls, ca_bundle, expected",
    [
        (True, CA, CA),
        (True, "", True),
        (False, "", False),
        # As the operator wrote: a bundle does not turn verification on.
        (False, CA, False),
    ],
)
def test_every_request_is_verified_as_the_settings_say(
    monkeypatch, tmp_path, make_settings, verify_tls, ca_bundle, expected
):
    server = Server()
    monkeypatch.setattr(
        requests.sessions.Session,
        "request",
        lambda self, method, url, **kwargs: server.request(method, url, **kwargs),
    )
    monkeypatch.setattr(wizard.time, "sleep", lambda seconds: None)
    settings = make_settings(verify_tls=verify_tls, ca_bundle=ca_bundle)
    identity(verify_tls=settings.verify_tls, ca_bundle=settings.ca_bundle)
    agent = Agent(settings, logger=Logger())
    sample = tmp_path / "x.raw"
    sample.write_bytes(b"data")
    rounds = iter([False, True])

    agent.server.ask()
    agent.status_follower.follow("x.raw")
    agent.status_follower._followed["x.raw"].due = 0
    agent.status_follower.poll_due()
    agent.credentials.check_at_start()
    assert agent.credentials._pair() == "paired"
    agent.credentials.renewal_loop(SimpleNamespace(wait=lambda delay: next(rounds)))
    with pytest.raises(PermissionDeniedError):
        agent.uploader.upload_sample_file(str(sample))

    upload = "sample/files/upload/tus/"
    assert [(method, path) for method, path, _ in server.asked] == [
        ("GET", "version"),
        ("GET", "sample/files"),  # what became of the upload
        ("GET", "sample/files"),  # whether the credential is accepted
        ("POST", "auth/pairing/start"),
        ("POST", "auth/pairing/poll"),
        ("POST", "auth/devices/token"),
        ("POST", upload),
        ("PATCH", upload + "1"),
        ("HEAD", upload + "1"),
        ("PATCH", upload + "1"),
        ("DELETE", upload + "1"),
    ]
    assert {verify for _, _, verify in server.asked} == {expected}


def test_a_follower_on_its_own_asks_the_server_as_it_was_told():
    """Given nothing to ask what the server can do, it makes its own."""
    follower = StatusFollower("https://h", lambda: "tok", Logger(), verify=CA)

    assert follower._server._verify == CA


# --- identity() ---


def test_identity_without_a_bundle_is_what_it_was():
    """A control program that embeds the agent passes ``verify_tls`` alone."""
    identity("instrument-agent", version="6.0.0", verify_tls=True)
    assert mascope_sdk.VERIFY_TLS is True

    identity("instrument-agent", version="6.0.0", verify_tls=False)
    assert mascope_sdk.VERIFY_TLS is False


def test_identity_takes_the_bundle_and_every_call_sets_it():
    identity(ca_bundle=CA)
    assert mascope_sdk.VERIFY_TLS == CA

    identity(verify_tls=False, ca_bundle=CA)
    assert mascope_sdk.VERIFY_TLS is False

    identity()
    assert mascope_sdk.VERIFY_TLS is True


def _tls_warnings(monkeypatch, settings):
    """What an agent's start warns of, but for a timezone it cannot name."""
    agent = Agent(settings, logger=Logger())
    monkeypatch.setattr(agent.watcher, "start", lambda: None)
    monkeypatch.setattr(agent.uploader, "start", lambda: None)
    agent._begin()
    return [line for line in agent.logger.warnings() if "timezone" not in line]


def test_an_agent_says_when_its_bundle_is_not_the_process_s(monkeypatch, make_settings):
    identity()

    (warning,) = _tls_warnings(monkeypatch, make_settings(ca_bundle=CA))

    assert f"settings come to verify_tls=true with ca_bundle={CA}" in warning
    assert "was told verify_tls=true with no ca_bundle" in warning
    assert "uploads follow identity()" in warning


def test_an_agent_that_verifies_as_the_process_was_told_warns_of_nothing(
    monkeypatch, make_settings
):
    identity(ca_bundle=CA)
    assert _tls_warnings(monkeypatch, make_settings(ca_bundle=CA)) == []

    identity()
    assert _tls_warnings(monkeypatch, make_settings()) == []


# --- verification off ---


def test_an_agent_says_once_that_the_certificate_is_not_checked(
    monkeypatch, make_settings
):
    identity(verify_tls=False)

    (warning,) = _tls_warnings(monkeypatch, make_settings(verify_tls=False))

    assert "certificate is not checked: 'verify_tls' is false." in warning
    assert "ca_bundle" not in warning


def test_an_agent_says_that_verification_off_leaves_the_bundle_unused(
    monkeypatch, make_settings
):
    identity(verify_tls=False, ca_bundle=CA)

    (warning,) = _tls_warnings(
        monkeypatch, make_settings(verify_tls=False, ca_bundle=CA)
    )

    assert "certificate is not checked: 'verify_tls' is false" in warning
    assert f"'ca_bundle' ({CA}) is not used" in warning


# --- a bundle that cannot be used ---


@pytest.fixture(params=["missing", "a folder", "not PEM", "empty", "no certificate"])
def unusable(request, tmp_path):
    """The path of a bundle nothing can be verified against."""
    if request.param == "no certificate":
        return CRL
    path = tmp_path / "bundle.pem"
    if request.param == "a folder":
        path.mkdir()
    elif request.param == "not PEM":
        path.write_bytes(b"\x30\x82\x01\x0a as a certificate in DER form starts")
    elif request.param == "empty":
        path.write_bytes(b"")
    return str(path)


@pytest.mark.parametrize("verify_tls", [True, False])
def test_an_unusable_bundle_builds_no_agent(make_settings, unusable, verify_tls):
    with pytest.raises(config.ConfigError) as refused:
        Agent(make_settings(ca_bundle=unusable, verify_tls=verify_tls))

    assert unusable in str(refused.value)


def test_an_unusable_bundle_stops_the_program_at_start(monkeypatch, capsys, unusable):
    """With the path at the console, and in the log a headless install reads."""
    runtime = SimpleNamespace(
        logger=Logger(),
        config=SimpleNamespace(instrument="Orbi-Lab2", ca_bundle=unusable),
    )
    monkeypatch.setattr(main, "Runtime", lambda *a, **k: runtime)

    with pytest.raises(SystemExit) as exit_:
        main.run()

    assert exit_.value.code == 1
    assert unusable in capsys.readouterr().out
    ((level, message),) = runtime.logger.lines
    assert level == "error"
    assert unusable in message


@pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0,
    reason="needs a file this account may not read",
)
def test_a_bundle_that_cannot_be_read_says_so(tmp_path):
    path = tmp_path / "bundle.pem"
    path.write_bytes(b"")
    path.chmod(0)

    with pytest.raises(config.ConfigError, match="could not be read") as refused:
        config.validate_ca_bundle(str(path))

    assert str(path) in str(refused.value)


def test_a_bundle_that_is_no_path_is_refused_as_the_file_is_read(tmp_path):
    """Before both files are written from it, and before the guided setup."""
    path = tmp_path / config.CONFIG_FILENAME
    path.write_text("[file-agent]\nca_bundle = true\n", encoding="utf-8")

    with pytest.raises(config.ConfigError, match="'ca_bundle' must be") as refused:
        AgentSettings.from_file(str(path))

    assert str(path) in str(refused.value)


def test_a_program_that_gives_a_bundle_that_is_no_path_is_refused(make_settings):
    with pytest.raises(config.ConfigError, match="'ca_bundle' must be"):
        Agent(make_settings(ca_bundle=True))


# --- the two files ---


def _settings(tmp_path, **overrides):
    return config.merge_settings(
        {
            "host": "mascope.example.com",
            "access_token": "tok",
            "source": str(tmp_path),
            "instrument": "Orbi-Lab2",
            **overrides,
        }
    )


def test_the_bundle_reaches_the_runtime_through_both_files(tmp_path):
    """The runtime's model has the key, or it would drop it in silence."""
    from mascope_runtime.config import FileAgentConfig

    path = tmp_path / config.CONFIG_FILENAME
    config.write_user_config(str(path), _settings(tmp_path, ca_bundle=CA))
    reread = config.load_user_config(str(path))
    assert reread["ca_bundle"] == CA

    config.write_runtime_config(str(tmp_path), reread, str(tmp_path))
    with open(tmp_path / "prod.mascope.toml", "rb") as handle:
        generated = tomllib.load(handle)["file-agent"]
    assert FileAgentConfig(name="file-agent", **generated).ca_bundle == CA


def test_no_bundle_is_written_as_a_comment(tmp_path):
    path = tmp_path / config.CONFIG_FILENAME
    config.write_user_config(str(path), _settings(tmp_path))

    assert "\n# ca_bundle = ''\n" in path.read_text(encoding="utf-8")
    assert config.load_user_config(str(path))["ca_bundle"] == ""


def test_the_program_runs_on_the_configured_bundle(monkeypatch, tmp_path):
    runtime = SimpleNamespace(
        mode="prod",
        logger=Logger(),
        config=SimpleNamespace(**_settings(tmp_path, ca_bundle=CA)),
    )
    monkeypatch.setattr(main, "initialize", lambda: (runtime, None, None))
    ran = []
    monkeypatch.setattr(Agent, "run_until_complete", lambda self: ran.append(self))

    main.run()

    assert ran[0].settings.ca_bundle == CA
    assert mascope_sdk.VERIFY_TLS == CA


# --- the guided setup ---


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """Run the guided setup; its settings, what it asked, how it verified."""

    def run(tls_answers, **settings):
        source = tmp_path / "watched"
        source.mkdir(exist_ok=True)
        answers = iter(
            ["mascope.example.com", *tls_answers, str(source), "", "", "Orbi-Lab2", ""]
        )
        asked, verified = [], []

        def answer(prompt):
            asked.append(prompt)
            return next(answers)

        def run_pairing(host, verify=True, instrument=None):
            verified.append(verify)
            return "paired-token"

        def verify_connection(host, token, verify=True):
            verified.append(verify)
            return True, ""

        monkeypatch.setattr("builtins.input", answer)
        monkeypatch.setattr(wizard, "run_pairing", run_pairing)
        monkeypatch.setattr(wizard, "verify_connection", verify_connection)
        result = wizard.run_setup_wizard(config.merge_settings(settings))
        assert next(answers, None) is None
        return SimpleNamespace(settings=result, asked=asked, verified=verified)

    return run


def test_the_setup_pairs_against_the_bundle_it_was_given(setup, tmp_path):
    done = setup(["y", CA])

    # Pairing, and the check of the connection after it.
    assert done.verified == [CA, CA]
    path = tmp_path / config.CONFIG_FILENAME
    config.write_user_config(str(path), done.settings)
    config.write_runtime_config(str(tmp_path), done.settings, str(tmp_path))
    for file in (path, tmp_path / "prod.mascope.toml"):
        written = tomllib.loads(file.read_text(encoding="utf-8"))["file-agent"]
        assert written["ca_bundle"] == CA


def test_pairing_again_in_the_setup_is_verified_the_same_way(monkeypatch, tmp_path):
    """After the server refused the token, and after another address."""
    answers = iter(
        ["h", "y", CA, str(tmp_path), "", "", "Orbi-Lab2", "a", "s", "other", ""]
    )
    verified = []
    accepted = iter([False, False, True])

    def run_pairing(host, verify=True, instrument=None):
        verified.append(verify)
        return "paired-token"

    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(wizard, "run_pairing", run_pairing)
    monkeypatch.setattr(
        wizard, "verify_connection", lambda *a, **k: (next(accepted), "refused")
    )

    wizard.run_setup_wizard(config.merge_settings({}))

    assert verified == [CA, CA, CA]


def test_the_setup_asks_again_for_a_bundle_it_cannot_use(setup, tmp_path, capsys):
    missing = str(tmp_path / "gone.pem")

    done = setup(["y", missing, CRL, CA])

    assert done.settings["ca_bundle"] == CA
    printed = capsys.readouterr().out
    assert f"does not exist, or is not a file: {missing}" in printed
    assert f"no certificate in PEM form: {CRL}" in printed


def test_the_setup_writes_the_bundle_s_full_path(setup, monkeypatch):
    """The agent is next started from another folder."""
    monkeypatch.chdir(TLS)

    assert setup(["y", "ca.pem"]).settings["ca_bundle"] == CA


def test_the_setup_reads_the_variables_in_a_bundle_s_path(setup, monkeypatch):
    for name in ("MASCOPE_TEST_TLS", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, TLS)

    for folder in ("$MASCOPE_TEST_TLS", "~"):
        done = setup(["y", os.path.join(folder, "ca.pem")])
        assert done.settings["ca_bundle"] == CA


@pytest.mark.parametrize(
    "before, answer, after",
    [("", "", ""), (CA, "", CA), (CA, "-", ""), (CA, OTHER_CA, OTHER_CA)],
)
def test_an_empty_answer_keeps_the_bundle(setup, before, answer, after):
    done = setup(["y", answer], ca_bundle=before)

    assert done.settings["ca_bundle"] == after
    assert done.verified == [after or True] * 2


def test_the_setup_asks_for_no_bundle_when_verification_is_off(setup):
    done = setup(["n"])

    assert not any("CA certificate" in prompt for prompt in done.asked)
    assert done.verified == [False, False]


def test_turning_verification_off_in_the_setup_keeps_the_bundle(setup):
    """For whoever turns it on again."""
    done = setup(["n"], ca_bundle=CA)

    assert done.settings["verify_tls"] is False
    assert done.settings["ca_bundle"] == CA
    assert done.verified == [False, False]


def test_turning_verification_off_drops_a_bundle_the_agent_would_refuse(
    setup, unusable, capsys
):
    """Kept, it would stop the agent at its first start after the setup."""
    done = setup(["n"], ca_bundle=unusable)

    assert done.settings["ca_bundle"] == ""
    AgentSettings.from_mapping(done.settings).validate()
    printed = capsys.readouterr().out
    assert unusable in printed
    assert "'ca_bundle' is removed from the configuration" in printed


# --- against a server ---


@pytest.fixture
def https_server(monkeypatch):
    """An HTTPS server on loopback with SERVER's certificate; its base URL."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            path = self.path.split("/api/")[1].split("?")[0]
            body = Server.BODIES.get(path, b"{}")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    class QuietServer(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass  # a client that refused the certificate hung up

    # The real thing, for this server alone; and straight to it, past any
    # proxy or bundle the machine running the suite has in its environment.
    monkeypatch.setattr(requests.sessions.Session, "request", SESSION_REQUEST)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "localhost")
    for name in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(SERVER, SERVER_KEY)
    server = QuietServer(("127.0.0.1", 0), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    yield f"https://localhost:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def trusts(make_settings, https_server):
    """Whether an agent on these settings trusts the server, by both ways it
    asks: a request of its own, and one of the SDK's."""

    def trusts(**settings):
        settings = make_settings(host=https_server, **settings)
        identity(verify_tls=settings.verify_tls, ca_bundle=settings.ca_bundle)
        agent = Agent(settings, logger=Logger())
        outcome, message = wizard.check_credential(
            agent.url, "tok", verify=agent.credentials.verify_tls
        )
        try:
            mascope_sdk.api_renew_agent_token(agent.url, "tok")
        except MascopeConnectionError as e:
            assert isinstance(e.__cause__, requests.exceptions.SSLError)
            assert outcome != wizard.CREDENTIAL_OK
            assert "CERTIFICATE_VERIFY_FAILED" in message
            return False
        assert outcome == wizard.CREDENTIAL_OK
        return True

    return trusts


# The last of the four is not verified, which is what it says.
@pytest.mark.filterwarnings("ignore:Unverified HTTPS request")
def test_only_the_ca_that_signed_the_server_s_certificate_is_trusted(trusts):
    assert not trusts()
    assert trusts(ca_bundle=CA)
    assert not trusts(ca_bundle=OTHER_CA)
    assert trusts(ca_bundle=OTHER_CA, verify_tls=False)


def test_the_setup_checks_the_connection_against_the_bundle(https_server):
    assert wizard.verify_connection(https_server, "tok", verify=CA) == (True, "")

    for other in (OTHER_CA, True):
        ok, message = wizard.verify_connection(https_server, "tok", verify=other)
        assert not ok
        assert "CERTIFICATE_VERIFY_FAILED" in message


def test_the_environment_s_bundle_does_not_replace_the_configured_one(
    monkeypatch, trusts
):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", CA)
    # What an agent with no bundle of its own goes by, as it always did.
    assert trusts()
    assert not trusts(ca_bundle=OTHER_CA)

    monkeypatch.setenv("REQUESTS_CA_BUNDLE", OTHER_CA)
    assert trusts(ca_bundle=CA)


# --- a bundle that goes missing while the agent runs ---


@pytest.fixture
def bundle(tmp_path):
    """A bundle that can be taken away, as when the share it is on drops."""
    path = tmp_path / "share" / "ca.pem"
    path.parent.mkdir()
    shutil.copy(CA, path)
    return path


@pytest.fixture
def without_bundle(https_server, make_settings, bundle):
    """An agent that started with its bundle, which has gone since."""
    settings = make_settings(host=https_server, ca_bundle=str(bundle))
    identity(ca_bundle=settings.ca_bundle)
    agent = Agent(settings, logger=Logger())
    bundle.unlink()
    return agent


def test_an_upload_waits_for_a_bundle_that_is_gone(
    monkeypatch, tmp_path, bundle, without_bundle
):
    """As for a server out of reach: the file is not at fault."""
    uploader = without_bundle.uploader
    sample = tmp_path / "x.raw"
    sample.write_bytes(b"data")
    waits = []

    def wait(filepath, delay, outage):
        waits.append(outage)
        return len(waits) == 12  # as when the agent is stopped

    monkeypatch.setattr(uploader, "_wait_to_retry", wait)

    uploader.process_file_upload(str(sample), max_retries=10)

    assert waits == [True] * 12
    assert not (tmp_path / "failed_uploads").exists()
    waiting = without_bundle.logger.warnings()[0]
    assert waiting.startswith("x.raw: the server cannot be reached")
    assert str(bundle) in waiting


@pytest.mark.parametrize("ca_bundle", ["", CA])
def test_a_sample_file_that_cannot_be_read_is_not_waited_for(
    monkeypatch, tmp_path, make_settings, ca_bundle
):
    """An OSError too, and the file's own trouble."""
    identity(ca_bundle=ca_bundle)
    uploader = Agent(make_settings(ca_bundle=ca_bundle), logger=Logger()).uploader
    sample = tmp_path / "x.raw"
    sample.write_bytes(b"data")
    waits = []

    def upload(filepath):
        raise PermissionError(13, "Permission denied", filepath)

    def wait(filepath, delay, outage):
        waits.append(outage)
        return len(waits) == 5  # an outage would have no end

    monkeypatch.setattr(uploader, "upload_sample_file", upload)
    monkeypatch.setattr(uploader, "_wait_to_retry", wait)

    uploader.process_file_upload(str(sample), max_retries=3)

    assert waits == [False, False]


def test_the_agent_s_own_requests_go_unanswered_without_the_bundle(
    without_bundle, bundle
):
    agent, follower = without_bundle, without_bundle.status_follower
    follower.follow("x.raw")

    assert agent.server.ask() is None
    assert follower._ask(follower._followed["x.raw"]) == (False, None)
    outcome, message = wizard.check_credential(agent.url, "tok", verify=str(bundle))
    assert outcome not in (wizard.CREDENTIAL_OK, wizard.CREDENTIAL_REJECTED)
    assert str(bundle) in message
    assert wizard.start_pairing(agent.url, verify=str(bundle)) is None


def test_a_pairing_outlasts_a_bundle_that_is_gone_for_a_while(
    monkeypatch, without_bundle, bundle
):
    """The code is still good, and may have been approved meanwhile."""
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            shutil.copy(CA, bundle)

    monkeypatch.setattr(wizard.time, "sleep", sleep)

    assert wizard._await_approval(without_bundle.url, str(bundle), "d", 1) == "paired"
    assert len(slept) == 3


def test_the_test_certificates_last_until_the_date_named_here():
    """After it, the tests against a server need new ones (``tests/tls``)."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for file in (CA, OTHER_CA, SERVER):
        context.load_verify_locations(cafile=file)
    expiries = [found["notAfter"] for found in context.get_ca_certs()]

    # The two CAs: get_ca_certs() leaves out a certificate that is no CA's.
    assert len(expiries) == 2
    assert min(map(ssl.cert_time_to_seconds, expiries)) > ssl.cert_time_to_seconds(
        EXPIRY
    )
