"""Schul-Dashboard: Flask-Backend.

Holt Daten von WebUntis, Moodle und TSNmail, cached sie und liefert sie als JSON
an das Frontend in static/index.html. Eigene Termine und ToDos liegen in SQLite.

Start lokal:   python app.py           -> http://localhost:8000
Start Docker:  docker compose up -d
"""
import datetime as dt
import logging
import re
import threading
import time
from functools import wraps

import requests
from urllib.parse import quote
from flask import Flask, jsonify, request, session

import config
import store
import vault
from connectors import mail, mock, moodle, untis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dashboard")

app = Flask(__name__, static_folder="static", static_url_path="")
app.config.update(
    MAX_CONTENT_LENGTH=(config.MAX_UPLOAD_MB + 5) * 1024 * 1024,
    SECRET_KEY=config.SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=config.COOKIE_SECURE,
    PERMANENT_SESSION_LIFETIME=dt.timedelta(days=30),
)
store.init()

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^(\d{2}:\d{2})?$")


# =====================================================================
# Einrichtung und Login (Hauptpasswort entsperrt den verschlüsselten Speicher)
# =====================================================================
_failed: dict[str, list[float]] = {}


def _too_many_attempts() -> bool:
    ip = request.remote_addr or "?"
    recent = [t for t in _failed.get(ip, []) if time.time() - t < 600]
    _failed[ip] = recent
    return len(recent) >= 5


def _failed_attempt():
    _failed.setdefault(request.remote_addr or "?", []).append(time.time())
    time.sleep(0.5)


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("user") or not vault.unlocked():
            session.clear()
            return jsonify(error="Nicht angemeldet"), 401
        return f(*a, **kw)
    return wrapper


def _clear_caches():
    with _cache_lock:
        _cache.clear()
    _tt_cache.clear()


@app.get("/api/state")
def state():
    """Für das Frontend: Einrichtung nötig? Angemeldet? Vorschläge für die Formulare."""
    return jsonify(
        setup_done=vault.exists(),
        logged_in=bool(session.get("user")) and vault.unlocked(),
        name=vault.name() if vault.unlocked() else "",
        defaults={
            "untis_server": config.UNTIS_SERVER or "htl1-innsbruck.webuntis.com",
            "untis_school": config.UNTIS_SCHOOL or "htl1-innsbruck",
            "untis_user": config.UNTIS_USER,
            "tsn_user": config.IMAP_USER or config.MOODLE_USER,
            "moodle_url": config.MOODLE_URL or "https://moodle2.htlinn.ac.at",
            "imap_host": config.IMAP_HOST or "imap.tsn.at",
            "imap_port": config.IMAP_PORT or 993,
            # Passwörter aus .env werden nie ans Frontend geschickt, nur ob es sie gibt
            "env_untis_pw": bool(config.UNTIS_PASSWORD),
            "env_tsn_pw": bool(config.IMAP_PASSWORD or config.MOODLE_PASSWORD),
        },
    )


def _test_services(req: dict) -> tuple[dict, dict]:
    """Testet die angegebenen Dienste parallel. -> (ergebnisse, zu_speichernde_daten)"""
    results, store_data, jobs = {}, {}, {}

    u = req.get("untis") or {}
    if u.get("user"):
        server, school = untis.normalize_server(u.get("server")), (u.get("school") or "").strip()
        upw = u.get("password") or (config.UNTIS_PASSWORD if u["user"] == config.UNTIS_USER else "")
        def job_untis():
            msg = untis.test_login(server, school, u["user"].strip(), upw)
            store_data["untis"] = {"server": server, "school": school, "user": u["user"].strip(), "password": upw}
            return msg
        jobs["untis"] = job_untis

    t = req.get("tsn") or {}
    if t.get("user"):
        user = t["user"].strip().removesuffix("@tsn.at")
        env_user = (config.IMAP_USER or config.MOODLE_USER).removesuffix("@tsn.at")
        tpw = t.get("password") or ((config.IMAP_PASSWORD or config.MOODLE_PASSWORD) if user == env_user else "")
        murl = moodle.normalize_url(req.get("moodle_url") or "")
        host, port = (req.get("imap_host") or "").strip(), int(req.get("imap_port") or 993)
        if req.get("use_moodle", True) and murl:
            def job_moodle():
                token, msg = moodle.test_login(murl, user, tpw)
                store_data["moodle"] = {"url": murl, "user": user, "token": token}
                return msg
            jobs["moodle"] = job_moodle
        if req.get("use_mail", True) and host:
            smtp_host = (req.get("smtp_host") or "smtp.tsn.at").strip()
            smtp_port = int(req.get("smtp_port") or 465)
            address = (req.get("mail_address") or f"{user}@tsn.at").strip()
            display = (req.get("mail_name") or " ".join(p.capitalize() for p in re.split(r"[._]", user) if p)).strip()
            def job_mail():
                msg = mail.test_login(host, port, user, tpw)
                try:                       # Senden prüfen, aber Lesen funktioniert auch ohne
                    mail.smtp_test(smtp_host, smtp_port, user, tpw)
                    msg += ", Senden möglich"
                except Exception as e:
                    msg += f" (Senden nicht möglich: {e.__class__.__name__})"
                store_data["mail"] = {"host": host, "port": port, "user": user, "password": tpw,
                                      "smtp_host": smtp_host, "smtp_port": smtp_port,
                                      "address": address, "display_name": display}
                return msg
            jobs["mail"] = job_mail

    def run(name, fn):
        try:
            results[name] = {"ok": True, "msg": fn()}
        except Exception as e:
            results[name] = {"ok": False, "msg": friendly(name, e)}

    threads = [threading.Thread(target=run, args=(n, f)) for n, f in jobs.items()]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return results, store_data


def _display_name(data: dict) -> str:
    user = (data.get("mail") or data.get("moodle") or data.get("untis") or {}).get("user", "")
    first = re.split(r"[.\s_@-]", user)[0] if user else ""
    return first[:1].upper() + first[1:]


@app.post("/api/setup")
def setup():
    """Erst-Einrichtung: nur möglich, solange noch kein Speicher existiert."""
    if vault.exists():
        return jsonify(error="Bereits eingerichtet."), 409
    req = request.get_json(silent=True) or {}
    pw, pw2 = str(req.get("master", "")), str(req.get("master2", ""))
    if len(pw) < 8:
        return jsonify(error="Das Hauptpasswort braucht mindestens 8 Zeichen."), 400
    if pw != pw2:
        return jsonify(error="Die Hauptpasswörter stimmen nicht überein."), 400
    results, data = _test_services(req)
    if not results:
        return jsonify(error="Bitte mindestens einen Dienst eintragen."), 400
    if not all(r["ok"] for r in results.values()):
        return jsonify(ok=False, results=results,
                       error="Nicht alle Anmeldungen haben geklappt. Daten prüfen oder den Dienst leer lassen."), 400
    data["name"] = _display_name(data)
    vault.create(pw, data)
    _clear_caches()
    session.clear()
    session["user"] = data["name"] or "user"
    session.permanent = True
    return jsonify(ok=True, results=results, name=data["name"])


@app.post("/api/login")
def login():
    if not vault.exists():
        return jsonify(error="Noch nicht eingerichtet."), 409
    if _too_many_attempts():
        return jsonify(error="Zu viele Fehlversuche, bitte 10 Minuten warten."), 429
    pw = str((request.get_json(silent=True) or {}).get("password", ""))
    ok = vault.check_password(pw) if vault.unlocked() else vault.unlock(pw)
    if not ok:
        _failed_attempt()
        return jsonify(error="Hauptpasswort falsch."), 401
    _failed.pop(request.remote_addr or "?", None)
    session.clear()
    session["user"] = vault.name() or "user"
    session.permanent = True
    return jsonify(name=vault.name())


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
@login_required
def me():
    return jsonify(name=vault.name())


@app.get("/api/connections")
@login_required
def connections():
    return jsonify(vault.summary())


@app.post("/api/connections")
@login_required
def connections_update():
    """Einen oder mehrere Dienste neu verbinden (gleiche Felder wie bei der Einrichtung)."""
    req = request.get_json(silent=True) or {}
    results, data = _test_services(req)
    if not results:
        return jsonify(error="Nichts zum Verbinden angegeben."), 400
    for name, creds in data.items():
        vault.set_service(name, creds)
    _clear_caches()
    return jsonify(ok=all(r["ok"] for r in results.values()), results=results, connections=vault.summary())


@app.delete("/api/connections/<service>")
@login_required
def connections_remove(service):
    if service not in ("untis", "moodle", "mail"):
        return jsonify(error="unbekannter Dienst"), 404
    vault.set_service(service, None)
    _clear_caches()
    return jsonify(connections=vault.summary())


@app.post("/api/master-password")
@login_required
def master_password():
    req = request.get_json(silent=True) or {}
    if not vault.check_password(str(req.get("old", ""))):
        return jsonify(error="Altes Hauptpasswort falsch."), 400
    new, new2 = str(req.get("new", "")), str(req.get("new2", ""))
    if len(new) < 8:
        return jsonify(error="Mindestens 8 Zeichen."), 400
    if new != new2:
        return jsonify(error="Neue Passwörter stimmen nicht überein."), 400
    vault.change_password(new)
    return jsonify(ok=True)


@app.post("/api/reset")
@login_required
def reset_all():
    """Zugangsdaten löschen und neu einrichten (Termine und ToDos bleiben)."""
    req = request.get_json(silent=True) or {}
    if not vault.check_password(str(req.get("password", ""))):
        return jsonify(error="Hauptpasswort falsch."), 400
    vault.reset()
    _clear_caches()
    session.clear()
    return jsonify(ok=True)


# =====================================================================
# Cache für Mails, Moodle-Abgaben und Tests
# =====================================================================
def _today():
    return dt.date.today()


SOURCES = {
    # name: (eingerichtet?, echte Abfrage, Demo-Daten)
    "mails": (mail.configured,
              lambda: mail.fetch_recent(config.MAIL_DAYS, config.MAIL_LIMIT),
              mock.mails),
    "moodle": (moodle.configured,
               lambda: moodle.fetch_deadlines(config.MOODLE_DAYS),
               mock.moodle),
    "exams": (untis.configured,
              lambda: untis.client().exams(_today(), _today() + dt.timedelta(days=config.EXAM_DAYS)),
              mock.exams),
}

LABELS = {"mails": "TSNmail", "moodle": "Moodle", "exams": "WebUntis", "timetable": "WebUntis"}


def friendly(name: str, e: Exception) -> str:
    """Technische Fehler in eine lesbare Meldung übersetzen."""
    label = LABELS.get(name, name)
    if isinstance(e, requests.exceptions.Timeout):
        return f"{label} antwortet nicht (Zeitüberschreitung)"
    if isinstance(e, requests.exceptions.ConnectionError):
        return f"{label} nicht erreichbar – Adresse in .env prüfen"
    if isinstance(e, requests.exceptions.HTTPError):
        return f"{label}: HTTP-Fehler {e.response.status_code if e.response is not None else ''}".strip()
    if isinstance(e, ValueError) and "JSON" in str(e):
        return f"{label}: unerwartete Antwort (keine JSON-Daten) – Adresse in .env prüfen"
    return str(e)


_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()
_refresh_lock = threading.Lock()


def refresh_source(name: str):
    configured, fetch, fake = SOURCES[name]
    old = _cache.get(name, {})
    if not configured() and vault.exists():
        result = {"items": [], "error": None, "demo": False, "disconnected": True, "updated": None}
    elif not configured():
        result = {"items": fake(), "error": None, "demo": True, "updated": time.time()}
    else:
        try:
            result = {"items": fetch(), "error": None, "demo": False, "updated": time.time()}
        except Exception as e:  # eine Quelle darf die anderen nicht mitreißen
            log.warning("%s: %s", name, e)
            result = {"items": old.get("items", []), "error": friendly(name, e), "demo": False,
                      "updated": old.get("updated")}
    result["checked"] = time.time()
    with _cache_lock:
        _cache[name] = result


def refresh_all():
    with _refresh_lock:
        threads = [threading.Thread(target=refresh_source, args=(n,)) for n in SOURCES]
        for t in threads:
            t.start()
        for t in threads:
            t.join()


_bg_started = False


def _start_background():
    global _bg_started
    if _bg_started:
        return
    _bg_started = True

    def loop():
        while True:
            time.sleep(config.REFRESH_MINUTES * 60)
            if not vault.unlocked():      # nach Neustart gesperrt: warten auf Login
                continue
            try:
                refresh_all()
            except Exception:
                log.exception("Hintergrund-Aktualisierung fehlgeschlagen")

    threading.Thread(target=loop, daemon=True, name="refresher").start()


@app.get("/api/dashboard")
@login_required
def dashboard():
    if not _cache:
        refresh_all()
    _start_background()
    with _cache_lock:
        return jsonify({n: _cache.get(n, {"items": []}) for n in SOURCES})


@app.post("/api/refresh")
@login_required
def refresh():
    refresh_all()
    _tt_cache.clear()
    with _cache_lock:
        return jsonify({n: _cache.get(n, {"items": []}) for n in SOURCES})


# =====================================================================
# Stundenplan (auf Abruf, kurz gecached)
# =====================================================================
_tt_cache: dict[tuple, tuple[float, dict]] = {}
TT_TTL = 600


@app.get("/api/timetable")
@login_required
def timetable():
    f, t = request.args.get("from", ""), request.args.get("to", "")
    if not (DATE_RE.match(f) and DATE_RE.match(t)):
        return jsonify(error="from/to als YYYY-MM-DD angeben"), 400
    start, end = dt.date.fromisoformat(f), dt.date.fromisoformat(t)
    if end < start or (end - start).days > 62:
        return jsonify(error="Zeitraum max. 62 Tage"), 400

    key = (f, t)
    hit = _tt_cache.get(key)
    if hit and time.time() - hit[0] < TT_TTL:
        return jsonify(hit[1])

    if not untis.configured() and vault.exists():
        return jsonify(items=[], error=None, demo=False, disconnected=True, updated=None)
    if not untis.configured():
        res = {"items": mock.timetable(start, end), "error": None, "demo": True, "updated": time.time()}
    else:
        try:
            res = {"items": untis.client().timetable(start, end), "error": None, "demo": False,
                   "updated": time.time()}
        except Exception as e:
            log.warning("timetable: %s", e)
            return jsonify(items=[], error=friendly("timetable", e), demo=False, updated=None)
    if len(_tt_cache) > 50:
        _tt_cache.clear()
    _tt_cache[key] = (time.time(), res)
    return jsonify(res)


# =====================================================================
# Mail als gelesen markieren
# =====================================================================
@app.post("/api/mail/<uid>/seen")
@login_required
def mail_seen(uid):
    if not uid.isdigit():
        return jsonify(error="ungültige UID"), 400
    with _cache_lock:
        for m in _cache.get("mails", {}).get("items", []):
            if str(m.get("uid")) == uid:
                m["seen"] = True
    if mail.configured():
        try:
            mail.mark_seen(uid)
        except Exception as e:
            return jsonify(error=str(e)), 502
    return jsonify(ok=True)


# Ganze Mail, Anhänge, Senden
EMAIL_RE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


@app.get("/api/mail/<uid>")
@login_required
def mail_full(uid):
    if not uid.isdigit():
        return jsonify(error="ungültige UID"), 400
    if not mail.configured():
        return jsonify(mock.full_mail(uid))
    try:
        return jsonify(mail.fetch_full(uid))
    except Exception as e:
        return jsonify(error=friendly("mails", e)), 502


@app.get("/api/mail/<uid>/attachment/<int:idx>")
@login_required
def mail_attachment(uid, idx):
    if not uid.isdigit() or not mail.configured():
        return jsonify(error="nicht verfügbar"), 404
    try:
        name, ctype, data = mail.attachment(uid, idx)
    except Exception as e:
        return jsonify(error=friendly("mails", e)), 502
    resp = app.response_class(data, mimetype="application/octet-stream")
    safe = re.sub(r'[\r\n"\\]', "_", name)
    resp.headers["Content-Disposition"] = f"attachment; filename=\"{safe.encode('ascii', 'replace').decode()}\"; filename*=UTF-8''{quote(name)}"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _addresses(value: str) -> list[str]:
    return [a.strip() for a in re.split(r"[,;\n]", value or "") if a.strip()]


@app.post("/api/mail/send")
@login_required
def mail_send():
    f = request.form
    to, cc = _addresses(f.get("to", "")), _addresses(f.get("cc", ""))
    if not to:
        return jsonify(error="Bitte mindestens einen Empfänger angeben."), 400
    bad = [a for a in to + cc if not EMAIL_RE.match(a)]
    if bad:
        return jsonify(error=f"Ungültige Adresse: {', '.join(bad)}"), 400
    if len(to + cc) > 50:
        return jsonify(error="Höchstens 50 Empfänger."), 400
    files, total = [], 0
    for up in request.files.getlist("attachments"):
        data = up.read()
        total += len(data)
        if total > config.MAX_UPLOAD_MB * 1024 * 1024:
            return jsonify(error=f"Anhänge zusammen max. {config.MAX_UPLOAD_MB} MB."), 400
        files.append((up.filename or "anhang", up.mimetype or "application/octet-stream", data))
    if not mail.configured():
        return jsonify(ok=True, msg="Demo: nicht wirklich gesendet")
    try:
        msg = mail.send(to, cc, f.get("subject", "").strip(), f.get("body", ""), files,
                        f.get("in_reply_to", "").strip(), f.get("references", "").strip())
    except Exception as e:
        return jsonify(error=friendly("mails", e)), 502
    return jsonify(ok=True, msg=msg)


# =====================================================================
# Eigene Termine
# =====================================================================
def _event_from_request():
    d = request.get_json(silent=True) or {}
    e = {"title": str(d.get("title", "")).strip()[:200],
         "date": str(d.get("date", "")),
         "from": str(d.get("from", "") or ""),
         "to": str(d.get("to", "") or ""),
         "note": str(d.get("note", "") or "").strip()[:500]}
    if not e["title"]:
        return None, "Titel fehlt"
    if not DATE_RE.match(e["date"]):
        return None, "Datum fehlt oder ungültig"
    if not (TIME_RE.match(e["from"]) and TIME_RE.match(e["to"])):
        return None, "Zeit im Format HH:MM"
    if e["to"] and not e["from"]:
        return None, "„Bis“ braucht eine Startzeit"
    if e["from"] and e["to"] and e["to"] <= e["from"]:
        return None, "„Bis“ muss nach „Von“ liegen"
    return e, None


@app.get("/api/events")
@login_required
def events_list():
    return jsonify(store.list_events())


@app.post("/api/events")
@login_required
def events_add():
    e, err = _event_from_request()
    if err:
        return jsonify(error=err), 400
    return jsonify(store.add_event(e)), 201


@app.put("/api/events/<int:eid>")
@login_required
def events_update(eid):
    if not store.get_event(eid):
        return jsonify(error="nicht gefunden"), 404
    e, err = _event_from_request()
    if err:
        return jsonify(error=err), 400
    return jsonify(store.update_event(eid, e))


@app.delete("/api/events/<int:eid>")
@login_required
def events_delete(eid):
    if not store.delete_event(eid):
        return jsonify(error="nicht gefunden"), 404
    return jsonify(ok=True)


# =====================================================================
# ToDos
# =====================================================================
@app.get("/api/todos")
@login_required
def todos_list():
    return jsonify(store.list_todos())


@app.post("/api/todos")
@login_required
def todos_add():
    d = request.get_json(silent=True) or {}
    text = str(d.get("text", "")).strip()[:300]
    due = d.get("due") or None
    if not text:
        return jsonify(error="Text fehlt"), 400
    if due is not None and not DATE_RE.match(str(due)):
        return jsonify(error="Datum ungültig"), 400
    return jsonify(store.add_todo(text, due)), 201


@app.put("/api/todos/<int:tid>")
@login_required
def todos_update(tid):
    if not store.get_todo(tid):
        return jsonify(error="nicht gefunden"), 404
    d = request.get_json(silent=True) or {}
    fields = {}
    if "done" in d:
        fields["done"] = 1 if d["done"] else 0
    if "text" in d:
        text = str(d["text"]).strip()[:300]
        if not text:
            return jsonify(error="Text fehlt"), 400
        fields["text"] = text
    if "due" in d:
        due = d["due"] or None
        if due is not None and not DATE_RE.match(str(due)):
            return jsonify(error="Datum ungültig"), 400
        fields["due"] = due
    return jsonify(store.update_todo(tid, fields))


@app.delete("/api/todos/<int:tid>")
@login_required
def todos_delete(tid):
    if not store.delete_todo(tid):
        return jsonify(error="nicht gefunden"), 404
    return jsonify(ok=True)


# =====================================================================
@app.get("/")
def index():
    resp = app.send_static_file("index.html")
    # Nie aus dem Browser-Cache: sonst sieht man nach einem Update die alte Seite
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.after_request
def no_cache_api(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/status")
@login_required
def status():
    """Welche Dienste sind eingerichtet? (hilft beim Einrichten)"""
    return jsonify(untis=untis.configured(), moodle=moodle.configured(), mail=mail.configured())


if __name__ == "__main__":
    print("Schul-Dashboard auf http://localhost:8000")
    print("  " + ("Gespeicherte Zugangsdaten gefunden – Anmeldung mit dem Hauptpasswort."
                  if vault.exists() else "Noch nicht eingerichtet – Einrichtung im Browser öffnen."))
    app.run(host="0.0.0.0", port=8000, debug=False)
