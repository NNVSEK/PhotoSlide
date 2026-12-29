"""Lean server checkout: a server keeps only the files it runs (git sparse-checkout).

Patterns live in deploy/sparse-<os>.txt so new releases can change them. Applied by the installers, by the
updater after every update, and once at start-up on servers installed before this existed. Never applied on
a development PC (only when running as a service: SYSTEM on Windows, systemd on Linux) unless forced.
"""
import os
import sys

from .config import BASE_DIR

OS_NAME = "windows" if sys.platform.startswith("win") else "linux"


def patterns_file():
    return BASE_DIR / "deploy" / f"sparse-{OS_NAME}.txt"


def running_as_service():
    if OS_NAME == "windows":
        return os.environ.get("USERNAME", "").endswith("$")        # SYSTEM runs as COMPUTERNAME$
    return bool(os.environ.get("INVOCATION_ID"))                    # set by systemd


def apply(patterns_text=None, force=False):
    """Returns a short status string. Safe to call repeatedly."""
    from . import updater

    if not (BASE_DIR / ".git").exists() or not updater.git_available():
        return "not a git clone"
    if not force and not running_as_service():
        return "skipped (not running as a service)"
    if patterns_text is None:
        pf = patterns_file()
        if not pf.exists():
            return "no pattern file"
        patterns_text = pf.read_text(encoding="utf-8")
    patterns_text = patterns_text.replace("\r\n", "\n")  # git needs LF patterns (the file may be CRLF on Windows)
    git_dir = BASE_DIR / ".git"
    sparse = git_dir / "info" / "sparse-checkout"
    sparse.parent.mkdir(parents=True, exist_ok=True)
    current = sparse.read_bytes().decode("utf-8", "replace") if sparse.exists() else ""
    enabled = updater._git("config", "--get", "core.sparseCheckout", timeout=20) if _has_cfg() else ""
    if current == patterns_text and enabled.strip() == "true":
        return "already lean"
    sparse.write_bytes(patterns_text.encode("utf-8"))
    updater._git("config", "core.sparseCheckout", "true", timeout=20)
    updater._git("read-tree", "-mu", "HEAD", timeout=120)
    return "applied"


def _has_cfg():
    from . import updater
    try:
        updater._git("config", "--get", "core.sparseCheckout", timeout=20)
        return True
    except Exception:
        return False
