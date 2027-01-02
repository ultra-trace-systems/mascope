"""
Tests for the step of build-release-images.yaml that publishes the manifest.

The workflow runs only when a release is published, so nothing else shows that
a change broke the step. It runs here as the runner runs it (``bash -e``), with
stubs on PATH: ``docker`` reports the digests a test gives it, ``uv`` runs the
real ``mascope prod manifest`` on a fixed Alembic head, and ``gh`` keeps the
file it is asked to upload. Skipped where there is no bash (CI runs these on
Ubuntu).
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


WORKFLOW = (
    Path(__file__).resolve().parents[3]
    / ".github"
    / "workflows"
    / "build-release-images.yaml"
)
BASH = None if sys.platform == "win32" else shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash on a POSIX host")

_TAG = "v1.19.0"
_BACKEND = "ghcr.io/ultra-trace-systems/mascope/backend"
_FRONTEND = "ghcr.io/ultra-trace-systems/mascope/frontend"
_PUSHED = {_BACKEND: f"sha256:{'b' * 64}", _FRONTEND: f"sha256:{'f' * 64}"}
_ONE_EACH = {name: [f"{name}@{digest}"] for name, digest in _PUSHED.items()}

_STUBS = {
    # The template is held to the one whose output was read off real dockers of
    # both image stores. An image the test leaves out is not there: exit 1.
    "docker": """
import json, os, sys
*command, template, image = sys.argv[1:]
assert command == ["image", "inspect", "--format"]
assert template == '{{join .RepoDigests " "}}'
name, _, tag = image.rpartition(":")
assert tag == os.environ["TAG"]
print(" ".join(json.loads(os.environ["REPO_DIGESTS"])[name]))
""",
    "uv": """
import importlib, sys
main = importlib.import_module("mascope_cli.cmd.prod.main")
main.release_manifest.read_alembic_head = lambda backend_path: "abc123def456"
assert sys.argv[1:4] == ["run", "mascope", "prod"]
main.prod_app(sys.argv[4:])
""",
    "gh": """
import os, shutil, sys
assert sys.argv[1:4] == ["release", "upload", os.environ["TAG"]]
shutil.copy(sys.argv[4], os.environ["PUBLISHED"])
""",
}


@pytest.fixture
def publish(tmp_path, mascope_home):
    """Run the step on the given RepoDigests: its result, and what it uploaded."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    (step,) = [
        step
        for step in workflow["jobs"]["build-images"]["steps"]
        if step.get("name") == "Publish the release manifest"
    ]
    script = tmp_path / "step.sh"
    script.write_text(
        step["run"].replace("${{ github.repository }}", "ultra-trace-systems/mascope"),
        encoding="utf-8",
    )
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in _STUBS.items():
        (stubs / name).write_text(f"#!{sys.executable}{body}", encoding="utf-8")
        (stubs / name).chmod(0o755)
    published = tmp_path / "published.json"

    def run(repo_digests):
        env = {
            **os.environ,
            "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
            "TAG": _TAG,
            "GITHUB_WORKSPACE": str(mascope_home),
            "RUNNER_TEMP": str(tmp_path),
            "REPO_DIGESTS": json.dumps(repo_digests),
            "PUBLISHED": str(published),
        }
        result = subprocess.run(
            [BASH, "-e", str(script)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        manifest = json.loads(published.read_text()) if published.exists() else None
        return result, manifest

    return run


def test_the_manifest_names_the_digest_of_each_pushed_image(publish):
    result, manifest = publish(_ONE_EACH)

    assert result.returncode == 0, result.stdout + result.stderr
    assert manifest["app_version"] == _TAG
    assert manifest["images"] == _PUSHED


@pytest.mark.parametrize(
    "repo_digests",
    [
        pytest.param({_BACKEND: [], _FRONTEND: []}, id="neither-has-one"),
        pytest.param({**_ONE_EACH, _FRONTEND: []}, id="one-has-none"),
        pytest.param(
            {
                **_ONE_EACH,
                _BACKEND: [*_ONE_EACH[_BACKEND], f"{_BACKEND}@sha256:{'e' * 64}"],
            },
            id="one-has-two",
        ),
        pytest.param({**_ONE_EACH, _BACKEND: [f"{_BACKEND}@sha256:b"]}, id="malformed"),
        pytest.param({_BACKEND: _ONE_EACH[_BACKEND]}, id="no-such-image"),
    ],
)
def test_nothing_is_published_without_one_digest_for_each_image(publish, repo_digests):
    result, manifest = publish(repo_digests)

    assert result.returncode != 0, result.stdout + result.stderr
    assert manifest is None
