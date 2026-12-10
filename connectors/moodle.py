"""Moodle über die Web-Service-REST-API (dieselbe, die die Moodle-App nutzt).

Token:  POST <moodle>/login/token.php  (username, password, service=moodle_mobile_app)
Aufruf: POST <moodle>/webservice/rest/server.php  (wstoken, wsfunction, moodlewsrestformat=json)

Bei der Einrichtung wird einmal ein Token erzeugt und (verschlüsselt) gespeichert.
Das Moodle-Passwort selbst wird nicht gespeichert.
"""
import html
import threading
import time

import requests

import config


class MoodleError(Exception):
    pass


_token = None
_lock = threading.Lock()


def configured() -> bool:
    return bool(config.MOODLE_URL and (config.MOODLE_TOKEN or (config.MOODLE_USER and config.MOODLE_PASSWORD)))


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    for suffix in ("/login/index.php", "/my", "/login"):
        url = url.removesuffix(suffix)
    if url and not url.startswith("http"):
        url = "https://" + url
    return url


def get_token(url: str, user: str, password: str) -> str:
    """Erzeugt einen Web-Service-Token mit Benutzername + Passwort."""
    r = requests.post(f"{url}/login/token.php",
                      data={"username": user, "password": password, "service": "moodle_mobile_app"},
                      timeout=20)
    r.raise_for_status()
    d = r.json()
    if "token" not in d:
        hint = d.get("error") or d.get("errorcode") or "unbekannter Fehler"
        raise MoodleError(f"Moodle-Login fehlgeschlagen: {hint}")
    return d["token"]


def _current_token(force=False) -> str:
    global _token
    with _lock:
        if config.MOODLE_TOKEN:
            return config.MOODLE_TOKEN
        if _token and not force:
            return _token
        _token = get_token(config.MOODLE_URL, config.MOODLE_USER, config.MOODLE_PASSWORD)
        return _token


def call(function: str, retry=True, url=None, token=None, **params):
    url = url or config.MOODLE_URL
    r = requests.post(f"{url}/webservice/rest/server.php",
                      data={"wstoken": token or _current_token(), "wsfunction": function,
                            "moodlewsrestformat": "json", **params}, timeout=20)
    r.raise_for_status()
    d = r.json()
    if isinstance(d, dict) and "exception" in d:
        if (d.get("errorcode") in ("invalidtoken", "accessexception") and retry and not token
                and not config.MOODLE_TOKEN):
            _current_token(force=True)
            return call(function, retry=False, **params)
        if d.get("errorcode") == "invalidtoken":
            raise MoodleError("Moodle-Token ungültig – unter „Verbindungen“ neu verbinden")
        raise MoodleError(f"Moodle {function}: {d.get('message')} ({d.get('errorcode')})")
    return d


def test_login(url: str, user: str, password: str) -> tuple[str, str]:
    """Für die Einrichtung: Token holen und prüfen. -> (token, Bestätigungstext)"""
    token = get_token(url, user, password)
    info = call("core_webservice_get_site_info", url=url, token=token)
    return token, f"angemeldet als {info.get('fullname') or user}"


def fetch_deadlines(days: int) -> list[dict]:
    """Fällige Aktivitäten (Aufgaben, Tests, …) von heute 0:00 bis in `days` Tagen."""
    lt = time.localtime()
    start = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    d = call("core_calendar_get_action_events_by_timesort",
             timesortfrom=start, timesortto=start + days * 86400, limitnum=50)
    out = []
    for e in d.get("events", []):
        course = e.get("course") or {}
        action = e.get("action") or {}
        out.append({
            "id": e.get("id"),
            "name": html.unescape(e.get("activityname") or e.get("name") or ""),
            "course": html.unescape(course.get("fullname") or ""),
            "course_short": html.unescape(course.get("shortname") or ""),
            "due": e.get("timesort"),
            "url": e.get("url") or action.get("url") or "",
            "type": e.get("modulename") or "",
            "overdue": bool(e.get("overdue")),
        })
    return out


def reset():
    global _token
    with _lock:
        _token = None
