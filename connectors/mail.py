"""TSNmail über IMAP (SSL, Port 993).

Holt die Mails der letzten Tage aus dem Posteingang: Absender, Betreff, Datum,
gelesen/ungelesen und eine kurze Textvorschau. Lädt keine Anhänge.
"""
import datetime as dt
import email
import html
import imaplib
import re
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

import config

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class MailError(Exception):
    pass


def configured() -> bool:
    return all((config.IMAP_HOST, config.IMAP_USER, config.IMAP_PASSWORD))


def _connect(host=None, port=None, user=None, password=None) -> imaplib.IMAP4_SSL:
    host, port = host or config.IMAP_HOST, int(port or config.IMAP_PORT)
    try:
        m = imaplib.IMAP4_SSL(host, port, timeout=20)
    except OSError as e:
        raise MailError(f"Mailserver {host}:{port} nicht erreichbar ({e.__class__.__name__})")
    try:
        m.login(user or config.IMAP_USER, password or config.IMAP_PASSWORD)
    except imaplib.IMAP4.error as e:
        msg = e.args[0].decode(errors="replace") if e.args and isinstance(e.args[0], bytes) else str(e)
        raise MailError(f"Mail-Login fehlgeschlagen: {msg} (TSN-Passwort abgelaufen?)")
    return m


def test_login(host, port, user, password) -> str:
    """Für die Einrichtung: prüft die Zugangsdaten."""
    m = _connect(host, port, user, password)
    try:
        typ, data = m.select(config.IMAP_FOLDER, readonly=True)
        count = int(data[0]) if typ == "OK" and data and data[0] else 0
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return f"angemeldet, {count} Mails im Posteingang"


def _dec(value) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def _preview(raw: bytes, limit=220) -> str:
    """Erster Textteil der Mail, auch wenn der Text abgeschnitten geladen wurde."""
    try:
        msg = email.message_from_bytes(raw)
        text, fallback = "", ""
        for part in msg.walk():
            if part.get_content_maintype() == "multipart" or part.get_filename():
                continue
            ctype = part.get_content_type()
            if ctype not in ("text/plain", "text/html"):
                continue
            try:
                payload = part.get_payload(decode=True) or b""
            except Exception:
                continue
            s = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            if ctype == "text/plain":
                text = s
                break
            if not fallback:
                fallback = html.unescape(re.sub(r"(?s)<(style|script).*?</\1>|<[^>]+>", " ", s))
        s = re.sub(r"\s+", " ", text or fallback).strip()
        return s[:limit] + ("…" if len(s) > limit else "")
    except Exception:
        return ""


def fetch_recent(days: int, limit: int = 40) -> list[dict]:
    since = dt.date.today() - dt.timedelta(days=days)
    crit = f"{since.day:02d}-{MONTHS[since.month - 1]}-{since.year}"
    m = _connect()
    try:
        typ, _ = m.select(config.IMAP_FOLDER, readonly=True)   # readonly: nichts wird als gelesen markiert
        if typ != "OK":
            raise MailError(f"Ordner {config.IMAP_FOLDER} nicht gefunden")
        typ, data = m.uid("SEARCH", None, "SINCE", crit)
        uids = (data[0] or b"").split()[-limit:]
        out = []
        for uid in reversed(uids):
            typ, resp = m.uid("FETCH", uid, "(FLAGS BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.8000>)")
            if typ != "OK" or not resp:
                continue
            header, text, flags = b"", b"", ()
            for part in resp:
                meta = part[0] if isinstance(part, tuple) else part
                if not isinstance(meta, bytes):
                    continue
                if b"FLAGS" in meta:
                    flags = imaplib.ParseFlags(meta)
                if isinstance(part, tuple):
                    if b"BODY[HEADER]" in meta:
                        header = part[1]
                    elif b"BODY[TEXT]" in meta:
                        text = part[1]
            msg = email.message_from_bytes(header)
            name, addr = parseaddr(_dec(msg.get("From")))
            try:
                ts = parsedate_to_datetime(msg.get("Date")).timestamp()
            except Exception:
                ts = 0
            out.append({
                "uid": uid.decode(),
                "from": name or addr or "(unbekannt)",
                "from_addr": addr,
                "subject": _dec(msg.get("Subject")) or "(kein Betreff)",
                "date": int(ts),
                "seen": b"\\Seen" in flags,
                "preview": _preview(header + text),
            })
        return out
    finally:
        try:
            m.logout()
        except Exception:
            pass


def mark_seen(uid: str):
    m = _connect()
    try:
        m.select(config.IMAP_FOLDER)
        typ, _ = m.uid("STORE", uid, "+FLAGS", "(\\Seen)")
        if typ != "OK":
            raise MailError("Konnte Mail nicht als gelesen markieren")
    finally:
        try:
            m.logout()
        except Exception:
            pass


# =====================================================================
# Ganze Mail lesen
# =====================================================================
import email.policy
import smtplib
import time as _time
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid


def _addr_list(value) -> list[dict]:
    return [{"name": _dec(n), "addr": a} for n, a in getaddresses([_dec(value)] if value else []) if a]


def _fetch_raw(uid: str) -> bytes:
    m = _connect()
    try:
        m.select(config.IMAP_FOLDER, readonly=True)
        typ, resp = m.uid("FETCH", uid, "(BODY.PEEK[])")
        for part in resp or []:
            if isinstance(part, tuple) and b"BODY[]" in part[0]:
                return part[1]
        raise MailError("Mail nicht gefunden (evtl. gelöscht oder verschoben)")
    finally:
        try:
            m.logout()
        except Exception:
            pass


def fetch_full(uid: str) -> dict:
    msg = email.message_from_bytes(_fetch_raw(uid), policy=email.policy.default)
    text = html_body = ""
    try:
        part = msg.get_body(preferencelist=("plain",))
        if part:
            text = part.get_content()
    except Exception:
        pass
    try:
        part = msg.get_body(preferencelist=("html",))
        if part:
            html_body = part.get_content()
    except Exception:
        pass
    if not text and not html_body and not msg.is_multipart():
        try:
            text = msg.get_content()
        except Exception:
            text = ""
    attachments = []
    for i, att in enumerate(msg.iter_attachments()):
        try:
            size = len(att.get_payload(decode=True) or b"")
        except Exception:
            size = 0
        attachments.append({"index": i, "name": att.get_filename() or f"anhang-{i + 1}",
                            "type": att.get_content_type(), "size": size})
    try:
        ts = int(parsedate_to_datetime(msg.get("Date")).timestamp())
    except Exception:
        ts = 0
    return {
        "uid": uid,
        "subject": _dec(msg.get("Subject")) or "(kein Betreff)",
        "from": _addr_list(msg.get("From")),
        "to": _addr_list(msg.get("To")),
        "cc": _addr_list(msg.get("Cc")),
        "reply_to": _addr_list(msg.get("Reply-To")),
        "date": ts,
        "message_id": (msg.get("Message-ID") or "").strip(),
        "references": (msg.get("References") or "").strip(),
        "text": text,
        "html": html_body,
        "attachments": attachments,
    }


def attachment(uid: str, index: int) -> tuple[str, str, bytes]:
    msg = email.message_from_bytes(_fetch_raw(uid), policy=email.policy.default)
    for i, att in enumerate(msg.iter_attachments()):
        if i == index:
            return (att.get_filename() or f"anhang-{i + 1}", att.get_content_type(),
                    att.get_payload(decode=True) or b"")
    raise MailError("Anhang nicht gefunden")


# =====================================================================
# Senden (SMTP) und im Gesendet-Ordner ablegen
# =====================================================================
def smtp_test(host, port, user, password) -> None:
    with smtplib.SMTP_SSL(host, int(port), timeout=20) as s:
        s.login(user, password)


def _sent_folder(m) -> str | None:
    typ, folders = m.list()
    names = []
    for raw in folders or []:
        line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
        mm = re.match(r'\((?P<flags>[^)]*)\) "?(?P<sep>[^"]*)"? (?P<name>.+)', line)
        if not mm:
            continue
        name = mm.group("name").strip()
        if "\\Sent" in mm.group("flags"):
            return name
        names.append(name)
    for cand in ("Sent", "Gesendet", "Gesendete Elemente", "Sent Items", "Gesendete Objekte", "INBOX.Sent"):
        for n in names:
            if n.strip('"').lower() == cand.lower():
                return n
    return None


def send(to: list[str], cc: list[str], subject: str, body: str,
         attachments: list[tuple[str, str, bytes]] = (), in_reply_to: str = "", references: str = "") -> str:
    """Schickt eine Mail. Gibt zurück, ob sie im Gesendet-Ordner abgelegt wurde."""
    sender = config.MAIL_ADDRESS or f"{config.IMAP_USER}@tsn.at"
    msg = EmailMessage()
    msg["From"] = f"{config.MAIL_NAME} <{sender}>" if config.MAIL_NAME else sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = (references + " " + in_reply_to).strip()
    msg.set_content(body or "")
    for name, ctype, data in attachments:
        maintype, _, subtype = (ctype or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)

    try:
        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
            s.login(config.IMAP_USER, config.IMAP_PASSWORD)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise MailError("Senden fehlgeschlagen: SMTP-Login abgelehnt (TSN-Passwort abgelaufen?)")
    except smtplib.SMTPRecipientsRefused as e:
        raise MailError(f"Empfänger abgelehnt: {', '.join(e.recipients)}")
    except (OSError, smtplib.SMTPException) as e:
        raise MailError(f"Senden fehlgeschlagen: {e}")

    # Kopie in "Gesendet" – wenn das scheitert, ist die Mail trotzdem verschickt
    try:
        m = _connect()
        try:
            folder = _sent_folder(m)
            if folder:
                m.append(folder, "(\\Seen)", imaplib.Time2Internaldate(_time.time()), msg.as_bytes())
                return "gesendet"
        finally:
            m.logout()
    except Exception:
        pass
    return "gesendet (Kopie im Gesendet-Ordner nicht möglich)"
