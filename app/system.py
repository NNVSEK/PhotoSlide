"""Host diagnostics for the admin console: clock/NTP, OS firewall, network profile.

PhotoSlide's own allowlist decides WHO may use each console. The OS firewall only has to let the
two ports through; this module checks that and (on Windows, when running as SYSTEM/admin) repairs it.
"""
import datetime
import json
import platform
import shutil
import subprocess
import sys
import time

from .config import CONFIG

IS_WINDOWS = sys.platform.startswith("win")
RULES = (("PhotoSlide Slideshow", "slideshow_port"), ("PhotoSlide Admin", "admin_port"))
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW


def _run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "command not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def _ps(script, timeout=20):
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)


def clock_info():
    now = time.time()
    local = datetime.datetime.now().astimezone()
    info = {
        "server_epoch": now,
        "server_utc": datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "server_local": local.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": local.tzname(),
        "ntp_synced": None,
        "ntp_detail": "",
    }
    if IS_WINDOWS:
        code, out = _run(["w32tm", "/query", "/status"])
        info["ntp_detail"] = out.strip()[:600]
        if code == 0:
            info["ntp_synced"] = "Local CMOS Clock" not in out and "Free-running" not in out
        _, tz = _ps("(Get-TimeZone).Id")
        if tz.strip():
            info["timezone"] = tz.strip()
    elif shutil.which("timedatectl"):
        code, out = _run(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "Timezone"])
        vals = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        info["ntp_synced"] = vals.get("NTPSynchronized") == "yes"
        info["timezone"] = vals.get("Timezone", info["timezone"])
    return info


def firewall_info():
    ports = {k: CONFIG[k] for _, k in RULES}
    if IS_WINDOWS:
        rules = []
        for name, key in RULES:
            code, out = _run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"])
            ok = code == 0 and "No rules match" not in out
            port_ok = ok and str(CONFIG[key]) in out
            prof = ""
            for line in out.splitlines():
                if line.strip().lower().startswith("profiles:"):
                    prof = line.split(":", 1)[1].strip()
            rules.append({"name": name, "port": CONFIG[key], "exists": ok, "port_matches": port_ok,
                          "profiles": prof, "healthy": port_ok and prof.lower() in ("domain,private,public", "any")})
        _, prof_json = _ps("Get-NetConnectionProfile | Select-Object InterfaceAlias,@{n='Category';e={[string]$_.NetworkCategory}} | ConvertTo-Json -Compress")
        try:
            profiles = json.loads(prof_json) if prof_json.strip() else []
            profiles = profiles if isinstance(profiles, list) else [profiles]
        except Exception:
            profiles = []
        return {"os": "windows", "ports": ports, "rules": rules, "network_profiles": profiles,
                "can_repair": True,
                "hint": "Rules should apply to all profiles (Domain, Private, Public). PhotoSlide's own allowlist does the IP filtering."}
    hint = ("On Linux, run:  sudo ufw allow %d/tcp && sudo ufw allow %d/tcp   (only if ufw is active)"
            % (CONFIG["slideshow_port"], CONFIG["admin_port"]))
    status = None
    if shutil.which("ufw"):
        code, out = _run(["ufw", "status"])
        status = out.strip()[:400] if code == 0 else "needs root to read (run: sudo ufw status)"
    return {"os": "linux", "ports": ports, "ufw": status, "can_repair": False, "hint": hint}


def repair_windows_firewall():
    """Recreate both inbound rules for all network profiles. Needs SYSTEM/administrator rights."""
    if not IS_WINDOWS:
        return {"ok": False, "error": "Only available on Windows"}
    log = []
    for name, key in RULES:
        _run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"])
        code, out = _run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in",
                          "action=allow", "protocol=TCP", f"localport={CONFIG[key]}", "profile=any"])
        log.append(f"{name}: {'OK' if code == 0 else out.strip()}")
        if code != 0:
            return {"ok": False, "error": " | ".join(log) + "  (PhotoSlide must run as SYSTEM or administrator)"}
    return {"ok": True, "detail": " | ".join(log)}


DISCOVERY_RULE = "PhotoSlide TV discovery"  # added by 2.0.x TV casting (removed in 2.1.0)


def remove_discovery_firewall():
    """Windows: delete the TV-discovery firewall rule older versions added. Harmless when it isn't there."""
    if not IS_WINDOWS:
        return
    code, out = _run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={DISCOVERY_RULE}"])
    if code == 0:
        print(f"[cleanup] removed Windows firewall rule '{DISCOVERY_RULE}'", flush=True)


def resync_clock():
    if IS_WINDOWS:
        _run(["net", "start", "w32time"])
        _run(["w32tm", "/config", "/manualpeerlist:time.windows.com,0x9 pool.ntp.org,0x9",
              "/syncfromflags:manual", "/update"])
        code, out = _run(["w32tm", "/resync", "/force"], timeout=30)
        return {"ok": code == 0, "detail": out.strip()[:400]}
    return {"ok": False, "detail": "On Linux run: sudo timedatectl set-ntp true"}


def summary():
    return {"platform": f"{platform.system()} {platform.release()}", "python": platform.python_version(),
            "hostname": platform.node()}
