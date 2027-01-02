"""The demo and dev stacks publish their ports on loopback unless asked.

The demo's login and secrets are public and the dev Redis has no password, and
a port Docker publishes bypasses ufw, so one published on every interface is
open to the whole network. The files read are the packaged copies, which
``test_package_data.py`` holds equal to the repository's.
"""

import re
import tomllib
from pathlib import Path

import pytest
import yaml

import mascope_cli


DATA_DIR = Path(mascope_cli.__file__).resolve().parent / "data"
PORTS = {
    ("docker-compose.demo.yaml", "frontend"): ("MASCOPE_HTTP_BIND", "8080:80"),
    ("docker-compose.dev.yaml", "postgres"): ("MASCOPE_DB_BIND", "5432:5432"),
    ("docker-compose.dev.yaml", "redis"): ("MASCOPE_REDIS_BIND", "6379:6379"),
}


def _published(name: str, env: dict[str, str]) -> dict[tuple[str, str], list[str]]:
    """Each service's published ports, with ``${VAR:-default}`` filled in."""
    compose = yaml.safe_load((DATA_DIR / name).read_text(encoding="utf-8"))
    return {
        (name, service): [
            re.sub(r"\$\{(\w+):-([^}]*)\}", lambda m: env.get(m[1]) or m[2], str(port))
            for port in spec["ports"]
        ]
        for service, spec in compose["services"].items()
        if spec.get("ports")
    }


@pytest.mark.parametrize("name", sorted({name for name, _ in PORTS}))
def test_every_published_port_is_on_loopback_by_default(name):
    assert _published(name, {}) == {
        key: [f"127.0.0.1:{port}"] for key, (_, port) in PORTS.items() if key[0] == name
    }


@pytest.mark.parametrize(("key", "expected"), PORTS.items())
def test_the_bind_variable_opens_its_own_port(key, expected):
    variable, port = expected
    published = _published(key[0], {variable: "0.0.0.0"})
    assert published.pop(key) == [f"0.0.0.0:{port}"]
    assert all(
        p.startswith("127.0.0.1:") for ports in published.values() for p in ports
    )


@pytest.mark.parametrize("section", ["database", "redis"])
def test_the_dev_app_connects_to_the_address_the_port_is_on(section):
    """Not ``localhost``: Windows tries ``::1`` first, where nothing listens."""
    config = tomllib.loads((DATA_DIR / "dev.mascope.toml").read_text(encoding="utf-8"))
    assert config["backend"][section]["host"] == "127.0.0.1"
