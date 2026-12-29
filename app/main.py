"""Start both servers in one process:  python -m app.main"""
import asyncio
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback

import uvicorn

from . import __version__, checkout, db, logs, security, sources, updater
from .config import BASE_DIR, CONFIG, DATA_DIR

_servers = []
_restart = threading.Event()


def build_servers():
    from .admin_app import create_app as admin_app
    from .slideshow_app import create_app as slideshow_app

    host = CONFIG["bind_host"]
    common = dict(host=host, log_level="info", proxy_headers=False, server_header=False, access_log=False,
                  timeout_graceful_shutdown=3)  # an open browser connection must not block a restart (BUG-008)
    show = uvicorn.Config(slideshow_app(), port=CONFIG["slideshow_port"], **common)
    admin_kwargs = dict(common)
    if CONFIG["admin_https"]:
        crt, key = security.ensure_cert()
        admin_kwargs.update(ssl_certfile=crt, ssl_keyfile=key)
    adm = uvicorn.Config(admin_app(), port=CONFIG["admin_port"], **admin_kwargs)
    return uvicorn.Server(show), uvicorn.Server(adm)


def _stop_servers():
    for s in _servers:
        s.should_exit = True


def request_restart():
    """Called by the updater: stop serving, then main() re-launches the (new) code."""
    _restart.set()
    _stop_servers()

    def _watchdog():  # BUG-008: if the servers haven't finished shutting down by now, restart anyway
        time.sleep(15)
        print("[main] servers still shutting down after 15 s - restarting anyway", flush=True)
        relaunch()
    threading.Thread(target=_watchdog, daemon=True, name="restart-watchdog").start()


async def _health_watch():
    # mark an update healthy once both servers have been up for a few seconds
    for _ in range(120):
        await asyncio.sleep(1)
        if _servers and all(s.started for s in _servers):
            await asyncio.sleep(8)
            if all(s.started and not s.should_exit for s in _servers):
                updater.mark_healthy()
            return


def _quiet_disconnects(loop, context):
    """Windows: a browser closing its connection makes asyncio log a harmless ConnectionResetError traceback
    (WinError 10054) from _call_connection_lost. Drop those; log everything else as usual."""
    exc = context.get("exception")
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return
    loop.default_exception_handler(context)


async def run():
    asyncio.get_running_loop().set_exception_handler(_quiet_disconnects)
    show, adm = build_servers()
    _servers[:] = [show, adm]
    for s in (show, adm):
        s.install_signal_handlers = lambda: None
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop_servers)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: _stop_servers())
    health = asyncio.ensure_future(_health_watch())
    await asyncio.gather(show.serve(), adm.serve())
    health.cancel()
    if not _restart.is_set() and not all(s.started for s in (show, adm)):
        raise RuntimeError("a server failed to start (is the port already in use?)")


def _wait_for_ports(timeout=60):
    """After a restart the old process may still hold the ports for a moment."""
    deadline = time.time() + timeout
    for port in (CONFIG["slideshow_port"], CONFIG["admin_port"]):
        while True:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if sys.platform != "win32":
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    s.bind((CONFIG["bind_host"], port))
                    break
                except OSError:
                    if time.time() > deadline:
                        return
                    time.sleep(1)


def _restart_via_windows_task():
    """Windows: hand the restart to Task Scheduler. A process started by the PhotoSlide task is ended by
    Windows when the task's main process exits (BUG-007), so we start a separate one-shot task that
    waits for us to exit and then starts the PhotoSlide task again."""
    import base64
    q = subprocess.run(["schtasks", "/Query", "/TN", "PhotoSlide"], capture_output=True, creationflags=0x08000000)
    if q.returncode != 0:
        return False
    script_path = BASE_DIR / "tools" / "restart.ps1"
    ps = (
        "$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "
        f"'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"{script_path}\"';"
        "$p = New-ScheduledTaskPrincipal -UserId SYSTEM -LogonType ServiceAccount -RunLevel Highest;"
        "Register-ScheduledTask -TaskName 'PhotoSlide Restart' -Action $a -Principal $p -Force | Out-Null;"
        "Start-ScheduledTask -TaskName 'PhotoSlide Restart'"
    )
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                       capture_output=True, text=True, timeout=60, creationflags=0x08000000)
    print(f"[main] restart via Task Scheduler: {'ok' if r.returncode == 0 else r.stderr.strip()[:300]}", flush=True)
    return r.returncode == 0


_relaunch_lock = threading.Lock()


def relaunch():
    """Start the code now on disk, then leave. Safe to call from any thread; only the first call acts."""
    if not _relaunch_lock.acquire(blocking=False):
        time.sleep(3600)  # another thread is already relaunching; it ends this process
    try:
        db.close()
    except Exception:
        pass
    print("[main] restarting…", flush=True)
    args = [sys.executable, "-m", "app.main"]
    if sys.platform == "win32":
        if _restart_via_windows_task():
            os._exit(0)
        # not running under the PhotoSlide task (e.g. started with start.ps1): launch a detached copy
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
        subprocess.Popen(args, cwd=BASE_DIR, creationflags=flags, close_fds=True)
        os._exit(0)
    os.chdir(BASE_DIR)
    sys.stdout.flush()
    os.execv(sys.executable, args)


def main():
    logs.setup()
    if updater.startup_guard():  # crashed twice after an update -> rolled back
        relaunch()
    db.init()
    scheme = "https" if CONFIG["admin_https"] else "http"
    if not db.query_one("SELECT 1 AS x FROM admins"):
        code = security.setup_code()
        print("\n" + "=" * 64)
        print("  FIRST-RUN SETUP: open the admin console and enter this code:")
        print(f"      {code}")
        print(f"  (also saved in {DATA_DIR / 'SETUP-CODE.txt'}, deleted after setup)")
        print("=" * 64 + "\n")
    print(f"Photo Slide {__version__}  data: {DATA_DIR}", flush=True)
    for ip in security.local_ips():
        if ":" in ip:
            continue
        print(f"  Slideshow : http://{ip}:{CONFIG['slideshow_port']}/")
        print(f"  Admin     : {scheme}://{ip}:{CONFIG['admin_port']}/")
    updater.restart_callback = request_restart
    sources.start_scheduler()
    threading.Thread(target=updater.auto_check_loop, args=(threading.Event(),), daemon=True,
                     name="update-check").start()
    def _lean():
        try:
            print(f"[checkout] lean server checkout: {checkout.apply()}", flush=True)
        except Exception as exc:
            print(f"[checkout] could not apply: {exc}", flush=True)
    threading.Timer(20, _lean).start()
    _wait_for_ports()
    try:
        asyncio.run(run())
    except Exception as exc:
        traceback.print_exc()
        pend = updater.pending()
        if pend:  # new version broke on start: undo it now instead of crash-looping
            db.close()
            updater.rollback(pend, f"start-up error: {exc}")
            relaunch()
        raise
    if _restart.is_set():
        relaunch()


if __name__ == "__main__":
    main()
