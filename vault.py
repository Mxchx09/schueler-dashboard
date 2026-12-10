"""Verschlüsselter Speicher für die Zugangsdaten (data/vault.json).

Der Schlüssel wird mit scrypt aus dem Hauptpasswort abgeleitet und existiert nur im
Arbeitsspeicher, solange die App läuft. Auf der Platte liegt nur verschlüsselter Text
(Fernet = AES-128-CBC + HMAC-SHA256). Ohne Hauptpasswort kann niemand die
Schul-Zugangsdaten lesen, auch nicht mit Zugriff auf den data-Ordner.

Nach einem Neustart ist der Speicher gesperrt, bis sich jemand mit dem
Hauptpasswort anmeldet. Bis dahin ruht auch die Hintergrund-Aktualisierung.

Inhalt (entschlüsselt):
  {"name": "Michael",
   "untis":  {"server", "school", "user", "password"},
   "moodle": {"url", "user", "token"},          # Token statt Passwort
   "mail":   {"host", "port", "user", "password"}}
"""
import base64
import hashlib
import json
import os
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

import config
from connectors import moodle, untis

PATH = Path(config.DB_PATH).parent / "vault.json"
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}

_lock = threading.RLock()
_key: bytes | None = None
_salt: bytes | None = None
_data: dict | None = None


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    raw = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)
    return base64.urlsafe_b64encode(raw)


def exists() -> bool:
    return PATH.exists()


def unlocked() -> bool:
    return _data is not None


def _save():
    blob = Fernet(_key).encrypt(json.dumps(_data).encode()).decode()
    doc = {"version": 1, "kdf": "scrypt", **SCRYPT, "salt": base64.b64encode(_salt).decode(), "data": blob}
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=1))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, PATH)        # atomar: nie halb geschriebene Datei


def create(password: str, data: dict):
    global _key, _salt, _data
    with _lock:
        if exists():
            raise RuntimeError("Speicher existiert bereits")
        _salt = os.urandom(16)
        _key = _derive(password, _salt, **SCRYPT)
        _data = data
        _save()
        apply()


def unlock(password: str) -> bool:
    global _key, _salt, _data
    with _lock:
        doc = json.loads(PATH.read_text())
        salt = base64.b64decode(doc["salt"])
        key = _derive(password, salt, doc["n"], doc["r"], doc["p"])
        try:
            data = json.loads(Fernet(key).decrypt(doc["data"].encode()))
        except InvalidToken:
            return False
        _key, _salt, _data = key, salt, data
        apply()
        return True


def check_password(password: str) -> bool:
    with _lock:
        doc = json.loads(PATH.read_text())
        key = _derive(password, base64.b64decode(doc["salt"]), doc["n"], doc["r"], doc["p"])
        try:
            Fernet(key).decrypt(doc["data"].encode())
            return True
        except InvalidToken:
            return False


def change_password(new_password: str):
    global _key, _salt
    with _lock:
        _salt = os.urandom(16)
        _key = _derive(new_password, _salt, **SCRYPT)
        _save()


def get(service: str) -> dict | None:
    return (_data or {}).get(service)


def name() -> str:
    return (_data or {}).get("name") or ""


def set_service(service: str, creds: dict | None):
    with _lock:
        if creds is None:
            _data.pop(service, None)
        else:
            _data[service] = creds
        _save()
        apply()


def apply():
    """Zugangsdaten an die Connectoren übergeben (überschreibt Werte aus .env)."""
    u, m, ml = get("untis") or {}, get("moodle") or {}, get("mail") or {}
    config.UNTIS_SERVER, config.UNTIS_SCHOOL = u.get("server", ""), u.get("school", "")
    config.UNTIS_USER, config.UNTIS_PASSWORD = u.get("user", ""), u.get("password", "")
    config.MOODLE_URL, config.MOODLE_TOKEN = m.get("url", ""), m.get("token", "")
    config.MOODLE_USER, config.MOODLE_PASSWORD = "", ""
    config.IMAP_HOST, config.IMAP_PORT = ml.get("host", ""), int(ml.get("port") or 993)
    config.IMAP_USER, config.IMAP_PASSWORD = ml.get("user", ""), ml.get("password", "")
    config.SMTP_HOST, config.SMTP_PORT = ml.get("smtp_host") or "smtp.tsn.at", int(ml.get("smtp_port") or 465)
    config.MAIL_ADDRESS = ml.get("address") or (f"{ml['user']}@tsn.at" if ml.get("user") else "")
    config.MAIL_NAME = ml.get("display_name", "")
    untis.reset()
    moodle.reset()


def summary() -> dict:
    """Was ist verbunden? (ohne Passwörter/Token)"""
    u, m, ml = get("untis"), get("moodle"), get("mail")
    return {
        "untis": {"connected": bool(u), "server": (u or {}).get("server", ""), "school": (u or {}).get("school", ""),
                  "user": (u or {}).get("user", "")},
        "moodle": {"connected": bool(m), "url": (m or {}).get("url", ""), "user": (m or {}).get("user", "")},
        "mail": {"connected": bool(ml), "host": (ml or {}).get("host", ""), "port": (ml or {}).get("port", 993),
                 "user": (ml or {}).get("user", ""),
                 "address": (ml or {}).get("address") or (f"{ml['user']}@tsn.at" if ml else ""),
                 "display_name": (ml or {}).get("display_name", ""),
                 "smtp_host": (ml or {}).get("smtp_host") or "smtp.tsn.at"},
    }


def reset():
    """Alles löschen (Neu-Einrichtung)."""
    global _key, _salt, _data
    with _lock:
        if exists():
            PATH.unlink()
        _key = _salt = _data = None
