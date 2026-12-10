"""Konfiguration aus der .env-Datei (optional).

Zugangsdaten für WebUntis/Moodle/TSNmail werden normalerweise in der App eingerichtet
und verschlüsselt gespeichert (vault.py). Werte hier dienen nur als Vorschlag für die
Einrichtung und für test_connection.py.
"""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ---------- App ----------
SECRET_KEY = env("SECRET_KEY") or secrets.token_hex(32)  # ohne festen Key: nach Neustart neu anmelden
COOKIE_SECURE = env("COOKIE_SECURE", "0") == "1"          # auf 1 setzen, sobald HTTPS läuft
DB_PATH = env("DB_PATH", str(BASE / "data" / "dashboard.db"))
REFRESH_MINUTES = int(env("REFRESH_MINUTES", "5") or 5)
MAIL_DAYS = int(env("MAIL_DAYS", "14") or 14)
MAIL_LIMIT = int(env("MAIL_LIMIT", "40") or 40)
MOODLE_DAYS = int(env("MOODLE_DAYS", "30") or 30)
EXAM_DAYS = int(env("EXAM_DAYS", "60") or 60)

# ---------- WebUntis ----------
_srv = env("UNTIS_SERVER").removeprefix("https://").removeprefix("http://").split("/")[0]
if _srv and "." not in _srv:          # "xyz" -> "xyz.webuntis.com"
    _srv += ".webuntis.com"
UNTIS_SERVER = _srv
UNTIS_SCHOOL = env("UNTIS_SCHOOL")
UNTIS_USER = env("UNTIS_USER")
UNTIS_PASSWORD = env("UNTIS_PASSWORD")

# ---------- Moodle ----------
MOODLE_URL = env("MOODLE_URL").rstrip("/")
MOODLE_USER = env("MOODLE_USER")
MOODLE_PASSWORD = env("MOODLE_PASSWORD")
MOODLE_TOKEN = env("MOODLE_TOKEN")     # alternativ direkt ein Token (z. B. bei SSO)

# ---------- TSNmail (IMAP) ----------
IMAP_HOST = env("IMAP_HOST")
IMAP_PORT = int(env("IMAP_PORT", "993") or 993)
IMAP_USER = env("IMAP_USER")
IMAP_PASSWORD = env("IMAP_PASSWORD")
IMAP_FOLDER = env("IMAP_FOLDER", "INBOX")
SMTP_HOST = env("SMTP_HOST", "smtp.tsn.at")
SMTP_PORT = int(env("SMTP_PORT", "465") or 465)
MAIL_ADDRESS = env("MAIL_ADDRESS")      # Absender, Standard: <IMAP_USER>@tsn.at
MAIL_NAME = env("MAIL_NAME")            # Anzeigename beim Senden
MAX_UPLOAD_MB = int(env("MAX_UPLOAD_MB", "20") or 20)
