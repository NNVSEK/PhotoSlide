"""Time zone: read from the host; if the host is still on a factory default (UTC), suggest one from a single
geo-IP lookup (decided 2026-11-30). Never changed without the admin clicking Apply.

2FA codes use UTC, so the time zone only affects how times are displayed on the server side.
"""
import json
import subprocess
import sys
import time
import urllib.request

from . import db

IS_WINDOWS = sys.platform.startswith("win")
_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
DEFAULTS = {"utc", "etc/utc", "etc/universal", "universal", "zulu", "etc/zulu", "gmt", "etc/gmt", "utc+00", "coordinated universal time"}

# IANA -> Windows time-zone IDs (CLDR windowsZones, common zones)
IANA_TO_WINDOWS = {
    "America/Toronto": "Eastern Standard Time", "America/New_York": "Eastern Standard Time", "America/Montreal": "Eastern Standard Time",
    "America/Detroit": "Eastern Standard Time", "America/Chicago": "Central Standard Time", "America/Winnipeg": "Central Standard Time",
    "America/Denver": "Mountain Standard Time", "America/Edmonton": "Mountain Standard Time", "America/Phoenix": "US Mountain Standard Time",
    "America/Los_Angeles": "Pacific Standard Time", "America/Vancouver": "Pacific Standard Time", "America/Anchorage": "Alaskan Standard Time",
    "Pacific/Honolulu": "Hawaiian Standard Time", "America/Halifax": "Atlantic Standard Time", "America/St_Johns": "Newfoundland Standard Time",
    "America/Regina": "Canada Central Standard Time", "America/Mexico_City": "Central Standard Time (Mexico)", "America/Sao_Paulo": "E. South America Standard Time",
    "America/Bogota": "SA Pacific Standard Time", "America/Argentina/Buenos_Aires": "Argentina Standard Time",
    "Europe/London": "GMT Standard Time", "Europe/Dublin": "GMT Standard Time", "Europe/Lisbon": "GMT Standard Time",
    "Europe/Paris": "Romance Standard Time", "Europe/Brussels": "Romance Standard Time", "Europe/Madrid": "Romance Standard Time",
    "Europe/Berlin": "W. Europe Standard Time", "Europe/Amsterdam": "W. Europe Standard Time", "Europe/Rome": "W. Europe Standard Time",
    "Europe/Zurich": "W. Europe Standard Time", "Europe/Vienna": "W. Europe Standard Time", "Europe/Stockholm": "W. Europe Standard Time",
    "Europe/Warsaw": "Central European Standard Time", "Europe/Prague": "Central Europe Standard Time", "Europe/Athens": "GTB Standard Time",
    "Europe/Helsinki": "FLE Standard Time", "Europe/Kiev": "FLE Standard Time", "Europe/Kyiv": "FLE Standard Time", "Europe/Istanbul": "Turkey Standard Time",
    "Europe/Moscow": "Russian Standard Time", "Africa/Cairo": "Egypt Standard Time", "Africa/Johannesburg": "South Africa Standard Time",
    "Africa/Lagos": "W. Central Africa Standard Time", "Africa/Nairobi": "E. Africa Standard Time",
    "Asia/Dubai": "Arabian Standard Time", "Asia/Riyadh": "Arab Standard Time", "Asia/Karachi": "Pakistan Standard Time",
    "Asia/Kolkata": "India Standard Time", "Asia/Calcutta": "India Standard Time", "Asia/Kathmandu": "Nepal Standard Time",
    "Asia/Dhaka": "Bangladesh Standard Time", "Asia/Colombo": "Sri Lanka Standard Time", "Asia/Bangkok": "SE Asia Standard Time",
    "Asia/Jakarta": "SE Asia Standard Time", "Asia/Singapore": "Singapore Standard Time", "Asia/Kuala_Lumpur": "Singapore Standard Time",
    "Asia/Manila": "Singapore Standard Time", "Asia/Shanghai": "China Standard Time", "Asia/Hong_Kong": "China Standard Time",
    "Asia/Taipei": "Taipei Standard Time", "Asia/Seoul": "Korea Standard Time", "Asia/Tokyo": "Tokyo Standard Time",
    "Australia/Perth": "W. Australia Standard Time", "Australia/Adelaide": "Cen. Australia Standard Time",
    "Australia/Brisbane": "E. Australia Standard Time", "Australia/Sydney": "AUS Eastern Standard Time",
    "Australia/Melbourne": "AUS Eastern Standard Time", "Pacific/Auckland": "New Zealand Standard Time", "UTC": "UTC",
}


def _run(cmd, timeout=20):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
    return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()


def _ps(script, timeout=30):
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)


def current():
    tz, display = "", ""
    if IS_WINDOWS:
        code, out, _ = _ps("$t=Get-TimeZone; $t.Id; $t.DisplayName")
        if code == 0 and out:
            lines = out.splitlines()
            tz, display = lines[0].strip(), (lines[1].strip() if len(lines) > 1 else "")
    else:
        try:
            code, out, _ = _run(["timedatectl", "show", "-p", "Timezone", "--value"])
            tz = out if code == 0 else ""
        except FileNotFoundError:
            pass
        if not tz:
            try:
                import os
                link = os.path.realpath("/etc/localtime")
                tz = link.split("zoneinfo/", 1)[1] if "zoneinfo/" in link else ""
            except Exception:
                tz = ""
        display = tz
    tz = tz or "UTC"
    is_default = tz.lower() in DEFAULTS or display.lower().startswith("(utc) coordinated universal time")
    return {"id": tz, "display": display or tz, "is_default": is_default, "os": "windows" if IS_WINDOWS else "linux"}


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoSlide"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode())


def suggest(force=False):
    """One geo-IP lookup (cached 7 days). Returns {"iana", "id", "where"} or {"error"}."""
    cached = db.get_setting("tz_suggestion")
    if cached and not force:
        try:
            c = json.loads(cached)
            if time.time() - c.get("time", 0) < 7 * 86400:
                return c
        except Exception:
            pass
    iana, where, err = "", "", ""
    for url, pick in (("https://ipapi.co/json/", lambda j: (j.get("timezone"), ", ".join(x for x in (j.get("city"), j.get("country_name")) if x))),
                      ("https://ipwho.is/", lambda j: ((j.get("timezone") or {}).get("id"), ", ".join(x for x in (j.get("city"), j.get("country")) if x)))):
        try:
            iana, where = pick(_fetch(url))
            if iana:
                break
        except Exception as exc:
            err = str(exc)[:200]
    if not iana:
        print(f"[timezone] location lookup failed: {err or 'no answer'}")
        return {"error": "Couldn't reach the location lookup service (no internet access?)"}
    res = {"iana": iana, "where": where, "time": time.time(),
           "id": IANA_TO_WINDOWS.get(iana, "") if IS_WINDOWS else iana}
    if IS_WINDOWS and not res["id"]:
        res["note"] = f"No automatic Windows match for {iana}; pick it from the list."
    db.set_setting("tz_suggestion", json.dumps(res))
    return res


def available():
    if IS_WINDOWS:
        code, out, _ = _ps("Get-TimeZone -ListAvailable | ForEach-Object { $_.Id + '|' + $_.DisplayName }", timeout=40)
        return [{"id": l.split("|", 1)[0], "label": l.split("|", 1)[-1]} for l in out.splitlines() if "|" in l]
    try:
        import zoneinfo
        return [{"id": z, "label": z} for z in sorted(zoneinfo.available_timezones()) if "/" in z or z == "UTC"]
    except Exception:
        return []


def apply(tz_id):
    ids = {z["id"] for z in available()}
    if ids and tz_id not in ids:
        raise ValueError("Unknown time zone")
    if IS_WINDOWS:
        code, out, err = _ps(f"Set-TimeZone -Id '{tz_id.replace(chr(39), '')}'")
    else:
        try:
            code, out, err = _run(["timedatectl", "set-timezone", tz_id])
        except FileNotFoundError:
            code, err = 1, "timedatectl not found"
        if code != 0:
            err = (err or "permission denied") + f" - on the server run:  sudo timedatectl set-timezone {tz_id}"
    if code != 0:
        raise RuntimeError(err[:400])
    time.tzset() if hasattr(time, "tzset") else None
    return current()
