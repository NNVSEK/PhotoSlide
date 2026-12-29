"""Self-updater decisions, tested against throw-away git repositories (never GitHub).

Each scenario copies the app into a temporary "server" clone of a temporary "GitHub" repo,
then asks that copy's updater what it would do.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
               GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid", GIT_TERMINAL_PROMPT="0")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True,
                          capture_output=True, text=True).stdout.strip()


def set_version(work, version):
    init = work / "app" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    import re
    init.write_text(re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', text), encoding="utf-8")


@pytest.fixture
def repos(tmp_path):
    """Returns (work, server): `work` pushes to a bare 'GitHub' repo that `server` was cloned from."""
    bare, work, server = tmp_path / "github.git", tmp_path / "work", tmp_path / "server"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    work.mkdir()
    for item in ("app", "static", "CHANGELOG.md", "requirements.txt"):
        src = ROOT / item
        (shutil.copytree if src.is_dir() else shutil.copy2)(src, work / item)
    for junk in work.rglob("__pycache__"):
        shutil.rmtree(junk, ignore_errors=True)
    (work / ".gitignore").write_text("data/\n__pycache__/\n", encoding="utf-8")
    set_version(work, "1.0.0")
    git(work, "init", "-q", "-b", "main")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "v1.0.0")
    git(work, "tag", "stable")
    git(work, "remote", "add", "origin", str(bare))
    git(work, "push", "-q", "origin", "main", "--tags")
    git(tmp_path, "clone", "-q", str(bare), str(server))
    return work, server


def check(server, channel):
    """Runs the server copy's updater.check() in its own process and data folder."""
    data = server / "data"
    script = ("import json; from app import db, updater; db.init(); "
              f"db.set_setting('update_channel', '{channel}'); print(json.dumps(updater.check()))")
    env = dict(GIT_ENV, PHOTOSLIDE_DATA_DIR=str(data))
    out = subprocess.run([sys.executable, "-c", script], cwd=server, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def push_new_version(work, version, promote=False):
    set_version(work, version)
    git(work, "commit", "-q", "-am", f"v{version}")
    git(work, "push", "-q", "origin", "main")
    if promote:
        git(work, "tag", "-f", "stable")
        git(work, "push", "-q", "-f", "origin", "refs/tags/stable")


def test_up_to_date(repos):
    _, server = repos
    for channel in ("testing", "stable"):
        info = check(server, channel)
        assert info["available"] is False and info["behind"] == 0


def test_testing_gets_every_push_stable_waits_for_promote(repos):
    work, server = repos
    push_new_version(work, "1.1.0")
    info = check(server, "testing")
    assert info["available"] and info["behind"] == 1 and info["remote_version"] == "1.1.0"
    assert check(server, "stable")["available"] is False, "not promoted yet"
    push_new_version(work, "1.2.0", promote=True)
    info = check(server, "stable")
    assert info["available"] and info["remote_version"] == "1.2.0"


def test_replaced_history_is_detected(repos):
    work, server = repos
    git(work, "checkout", "-q", "--orphan", "clean")
    set_version(work, "2.0.0")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "clean public history")
    git(work, "push", "-q", "-f", "origin", "clean:main")
    git(work, "tag", "-f", "stable")
    git(work, "push", "-q", "-f", "origin", "refs/tags/stable")
    for channel in ("testing", "stable"):
        info = check(server, channel)
        assert info["available"] and info.get("history_replaced"), channel
        assert info["remote_version"] == "2.0.0"


def test_not_a_git_clone(tmp_path):
    plain = tmp_path / "plain"
    shutil.copytree(ROOT / "app", plain / "app")
    script = "from app import db, updater; db.init(); updater.check()"
    env = dict(GIT_ENV, PHOTOSLIDE_DATA_DIR=str(plain / "data"))
    out = subprocess.run([sys.executable, "-c", script], cwd=plain, env=env, capture_output=True, text=True)
    assert out.returncode != 0 and "isn't a git clone" in out.stderr
