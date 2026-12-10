"""Demo-Daten für Dienste, die (noch) nicht in .env eingerichtet sind.
Gleiches Format wie die echten Connectoren."""
import datetime as dt
import time

SLOTS = [("08:00", "08:50"), ("08:50", "09:40"), ("09:55", "10:45"), ("10:45", "11:35"),
         ("11:45", "12:35"), ("12:35", "13:25"), ("14:20", "15:10"), ("15:10", "16:00")]
WEEK = {  # Wochentag (Mo=0) -> (Slot, Fach, Lehrer, Raum)
    0: [(0, "AM", "HUB", "204"), (1, "AM", "HUB", "204"), (2, "D", "MAI", "204"), (3, "E", "STE", "112"),
        (4, "SEW", "PIC", "EDV 2"), (5, "SEW", "PIC", "EDV 2")],
    1: [(0, "HWE", "WIE", "Labor 3"), (1, "HWE", "WIE", "Labor 3"), (2, "HWE", "WIE", "Labor 3"),
        (4, "NW", "LEI", "210"), (5, "GGP", "ORT", "204"), (6, "BSP", "MAR", "Halle"), (7, "BSP", "MAR", "Halle")],
    2: [(0, "D", "MAI", "204"), (1, "E", "STE", "112"), (2, "AM", "HUB", "204"), (3, "FSST", "KOF", "EDV 1"),
        (4, "FSST", "KOF", "EDV 1")],
    3: [(0, "AM", "HUB", "204"), (1, "AM", "HUB", "204"), (2, "D", "MAI", "204"), (3, "E", "STE", "112"),
        (4, "HWE", "WIE", "Labor 3"), (5, "HWE", "WIE", "Labor 3"), (6, "SEW", "PIC", "EDV 2")],
    4: [(0, "NW", "LEI", "210"), (1, "SEW", "PIC", "EDV 2"), (2, "SEW", "PIC", "EDV 2"), (3, "RK", "PFA", "204"),
        (4, "D", "MAI", "204")],
}


def _today():
    return dt.date.today()


def _school_day(n):
    d, c = _today(), -1
    while True:
        if d.weekday() < 5:
            c += 1
        if c >= n:
            return d
        d += dt.timedelta(days=1)


def _exams():
    return {_school_day(3): {0: "1. Schularbeit", 1: "1. Schularbeit"}, _school_day(9): {3: "Test"}}


def _changes():
    return {
        _school_day(1): {2: ("cancelled", ""), 3: ("irregular", "Vertretung statt STE")},
        _school_day(4): {0: ("cancelled", ""), 1: ("cancelled", "")},
        _school_day(7): {4: ("irregular", "Raum statt Labor 3")},
    }


def timetable(start: dt.date, end: dt.date):
    ch, ex, out, d = _changes(), _exams(), [], start
    while d <= end:
        for slot, su, te, ro in WEEK.get(d.weekday(), []):
            code, info = ch.get(d, {}).get(slot, (None, ""))
            name = ex.get(d, {}).get(slot, "")
            name = f"{name} {su}" if name else ""
            out.append({"date": d.isoformat(), "start": SLOTS[slot][0], "end": SLOTS[slot][1],
                        "subject": su, "teacher": te, "room": ro, "code": code, "info": info,
                        "exam": bool(name), "exam_name": name})
        d += dt.timedelta(days=1)
    return out


def _ts(day_offset, h, m=0):
    d = _today() + dt.timedelta(days=day_offset)
    return int(time.mktime((d.year, d.month, d.day, h, m, 0, 0, 0, -1)))


def mails():
    data = [
        (0, 21, 12, "Mag. Huber", "Änderung Prüfungstermin AM", False, "Die Schularbeit wird um eine Woche verschoben."),
        (0, 14, 3, "Sekretariat HTL", "Elternsprechtag – Anmeldung", False, "Bitte bis Freitag einen Termin reservieren."),
        (0, 10, 47, "DI Wieser", "Laborprotokolle bis Freitag", False, "Protokolle bitte als PDF in Moodle hochladen."),
        (-1, 18, 30, "Moodle HTL", "Neue Bewertung: SEW Übung 7", True, "Deine Abgabe wurde bewertet: 18/20 Punkte."),
        (-1, 9, 15, "Klassenvorstand", "Info Wintersportwoche", True, "Anbei Packliste und Zeitplan."),
        (-2, 16, 40, "Prof. Pichler", "Projektgruppen SEW", True, "Die Gruppeneinteilung ist online."),
        (-4, 8, 0, "Moodle HTL", "Erinnerung: Quiz Kapitel 4", True, "Das Quiz schließt bald."),
    ]
    return [{"uid": str(i + 1), "from": f, "from_addr": "", "subject": s, "date": _ts(o, h, m),
             "seen": seen, "preview": p} for i, (o, h, m, f, s, seen, p) in enumerate(data)]


def moodle():
    data = [(0, 23, 59, "Übung 8 – Rekursion", "SEW"), (0, 23, 59, "Laborprotokoll OPV", "HWE"),
            (1, 12, 0, "Quiz Kapitel 4", "AM"), (3, 23, 59, "Essay Digitalisierung", "D"),
            (6, 18, 0, "Projektbericht IR-Distanz", "HWE"), (10, 23, 59, "Übung 9 – Listen", "SEW")]
    return [{"id": i + 1, "name": n, "course": c, "course_short": c, "due": _ts(o, h, m), "url": "",
             "type": "assign", "overdue": False} for i, (o, h, m, n, c) in enumerate(data)]


def exams():
    return []      # Tests kommen im Demo-Modus aus dem Stundenplan


def full_mail(uid):
    m = next((x for x in mails() if x["uid"] == str(uid)), mails()[0])
    return {"uid": m["uid"], "subject": m["subject"], "from": [{"name": m["from"], "addr": "lehrer@tsn.at"}],
            "to": [{"name": "Michael Gassner", "addr": "michael.gassner@tsn.at"}], "cc": [], "reply_to": [],
            "date": m["date"], "message_id": f"<demo{uid}@tsn.at>", "references": "",
            "text": m["preview"] + "\n\nLiebe Grüße\n" + m["from"], "html": "", "attachments": []}
