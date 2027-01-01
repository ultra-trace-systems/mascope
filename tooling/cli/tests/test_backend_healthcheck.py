"""The backend's compose healthcheck asks the readiness route, not the socket.

A probe that only connected to the backend's port kept a backend whose
Postgres and Redis were stopped ``healthy``, and everything that reads the
stack's health reads this probe: ``mascope prod update`` waits on it, and
``mascope prod doctor`` reports it (#3470). The probe now requests
``GET /ready``, which answers 200 only while the backend reaches both.

The probe is run here as compose would run it, against a stub server on a
free port, so what it accepts is tested rather than read off its text. A 200
passes, and nothing else does. A 503, the route's own not ready, fails, and so
does a 404: every release these files deploy since v1.17.0 has the route, so a
404 means the backend is not the one they expect (#3517). Any other answer, or
none, fails as well. The compose files tested are the packaged copies,
which ``test_package_data.py`` holds equal to the repository's.

The frontend's check is pinned at the end, in both copies of the prod file:
without it an update has nothing to wait for, and took a stack whose web server
never started for a healthy one (#4242).
"""

import http.server
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml

import mascope_cli


REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(mascope_cli.__file__).resolve().parent / "data"
COMPOSE_FILES = ["docker-compose.yaml", "docker-compose.demo.yaml"]


def _backend_healthcheck(name: str) -> dict:
    compose = yaml.safe_load((DATA_DIR / name).read_text(encoding="utf-8"))
    return compose["services"]["backend"]["healthcheck"]


def _probe_command(name: str, port: int) -> str:
    """The backend's probe as a shell command, pointed at ``port``."""
    kind, command = _backend_healthcheck(name)["test"]
    assert kind == "CMD-SHELL"
    assert "8090" in command and "/ready" in command
    return command.replace("8090", str(port)).replace(
        "python -c", f'"{sys.executable}" -c', 1
    )


class _Stub(http.server.BaseHTTPRequestHandler):
    """Answers every request with the class's status, and records its path."""

    status = 200
    paths: list[str] = []

    def do_GET(self):  # noqa: N802 - the handler's name is http.server's
        type(self).paths.append(self.path)
        self.send_response(self.status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def stub():
    """A server on a free port whose answer each test sets."""
    _Stub.status, _Stub.paths = 200, []
    server = http.server.ThreadingHTTPServer(("localhost", 0), _Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _run(command: str) -> int:
    return subprocess.run(["sh", "-c", command], timeout=30).returncode


@pytest.mark.skipif(sys.platform == "win32", reason="compose runs the probe in sh")
@pytest.mark.parametrize("name", COMPOSE_FILES)
@pytest.mark.parametrize(
    ("status", "passes"),
    [(200, True), (404, False), (503, False), (204, False), (500, False)],
)
def test_the_probe_passes_on_ready_alone(stub, name, status, passes):
    _Stub.status = status

    code = _run(_probe_command(name, stub.server_address[1]))

    assert (code == 0) is passes
    assert _Stub.paths == ["/ready"]


@pytest.mark.skipif(sys.platform == "win32", reason="compose runs the probe in sh")
@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_the_probe_fails_while_nothing_listens(name):
    with socket.socket() as s:
        s.bind(("localhost", 0))
        port = s.getsockname()[1]
    # Closed again: nothing listens on the port now.

    assert _run(_probe_command(name, port)) != 0


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_the_probe_timings_are_the_ones_the_update_waits_for(name):
    """The readiness route changed what the probe asks, not when: the 360 s
    ``wait_healthy`` waits is the start period and five probes ten seconds
    apart (``test_prod_auto.py``), and each probe has 5 s to answer."""
    check = _backend_healthcheck(name)

    assert (
        check["interval"],
        check["timeout"],
        check["retries"],
        check["start_period"],
    ) == ("10s", "5s", 5, "300s")


@pytest.mark.parametrize("name", COMPOSE_FILES)
def test_the_file_converter_still_switches_the_inherited_check_off(name):
    compose = yaml.safe_load((DATA_DIR / name).read_text(encoding="utf-8"))

    assert compose["services"]["file_converter"]["healthcheck"] == {}


@pytest.mark.parametrize("directory", [REPO_ROOT, DATA_DIR], ids=["repo", "packaged"])
def test_the_frontend_has_a_healthcheck_on_the_port_both_modes_listen_on(directory):
    """Port 80 is the one listener nginx.conf and nginx.http.conf share. The
    probe opens a connection and sends nothing: with TLS on, :80 redirects to
    the public address, and a request would follow it off the host."""
    compose = yaml.safe_load(
        (directory / "docker-compose.yaml").read_text(encoding="utf-8")
    )
    services = compose["services"]
    check = services["frontend"]["healthcheck"]

    assert check["test"] == ["CMD", "nc", "-z", "127.0.0.1", "80"]
    for timing in ("interval", "timeout", "retries"):
        assert check[timing] == services["backend"]["healthcheck"][timing]


@pytest.mark.parametrize("name", ["nginx.conf", "nginx.http.conf"])
def test_both_nginx_configs_listen_where_the_frontend_probe_connects(name):
    config = (REPO_ROOT / "server" / "frontend" / name).read_text(encoding="utf-8")

    assert re.search(r"^\s*listen 80\b", config, re.MULTILINE)
