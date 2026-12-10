"""Testet die Verbindung zu WebUntis, Moodle und TSNmail – ohne die Web-App.

    python test_connection.py            # alle drei
    python test_connection.py untis      # nur einer: untis | moodle | mail

Für die Fehlersuche ohne Web-App. Nimmt Werte aus .env, fehlende werden abgefragt
(Passwörter verdeckt). Die App selbst braucht die .env dafür nicht mehr.
Die Ausgabe enthält keine Passwörter und keine Mailinhalte – du kannst sie
gefahrlos weitergeben, wenn etwas nicht klappt.
"""
import datetime as dt
import getpass
import sys
import traceback

import config


def ask(attr, prompt, secret=False):
    if getattr(config, attr):
        return
    val = getpass.getpass(f"{prompt}: ") if secret else input(f"{prompt}: ").strip()
    if attr == "UNTIS_SERVER":
        val = val.removeprefix("https://").split("/")[0]
        if val and "." not in val:
            val += ".webuntis.com"
    if attr == "MOODLE_URL":
        val = val.rstrip("/")
    setattr(config, attr, val)


def head(t):
    print("\n" + "=" * 60 + f"\n{t}\n" + "=" * 60)


def test_untis():
    head("WebUntis")
    ask("UNTIS_SERVER", "Untis-Server (z. B. xyz.webuntis.com)")
    ask("UNTIS_SCHOOL", "Schulname (aus der URL, nach school=)")
    ask("UNTIS_USER", "Untis-Benutzername")
    ask("UNTIS_PASSWORD", "Untis-Passwort", secret=True)
    from connectors import untis
    c = untis.Untis()
    p = c.login()
    print(f"[OK] Login. personType={p['type']} personId={'ja' if p['id'] else 'nein'} klasseId={'ja' if p['klasse'] else 'nein'}")
    start = dt.date.today()
    tt = c.timetable(start, start + dt.timedelta(days=13))
    days = sorted({x['date'] for x in tt})
    print(f"[OK] Stundenplan nächste 2 Wochen: {len(tt)} Stunden an {len(days)} Tagen")
    codes = {}
    for x in tt:
        codes[x["code"] or "normal"] = codes.get(x["code"] or "normal", 0) + 1
    print(f"     Codes: {codes}")
    print(f"     Fächer: {sorted({x['subject'] for x in tt})}")
    print(f"     Lehrer sichtbar: {'ja' if any(x['teacher'] for x in tt) else 'nein'} · "
          f"Räume sichtbar: {'ja' if any(x['room'] for x in tt) else 'nein'}")
    if tt:
        print(f"     Beispiel: {tt[0]}")
    exams_tt = [x for x in tt if x["exam"]]
    print(f"[OK] Tests/Schularbeiten im Stundenplan (gelb): {len(exams_tt)} Stunden")
    print(f"     Wochen-Endpoint der Web-Oberfläche: "
          f"{'funktioniert' if c.weekly_ok else 'nicht verfügbar – ' + c.weekly_error}")
    for x in exams_tt[:5]:
        print(f"     {x['date']} {x['start']} {x['subject']:6} {x['exam_name']}")
    ex = c.exams(start, start + dt.timedelta(days=60))
    print(f"[{'--' if c.exams_denied else 'OK'}] getExams: "
          f"{'für Schüler gesperrt (kein Problem)' if c.exams_denied else f'{len(ex)} Tests in 60 Tagen'}")
    c.logout()


def test_moodle():
    head("Moodle")
    ask("MOODLE_URL", "Moodle-Adresse (z. B. https://moodle.schule.at)")
    if not config.MOODLE_TOKEN:
        ask("MOODLE_USER", "Moodle-Benutzername")
        ask("MOODLE_PASSWORD", "Moodle-Passwort", secret=True)
    from connectors import moodle
    info = moodle.call("core_webservice_get_site_info")
    print(f"[OK] Token gültig. Moodle-Version {info.get('release', '?')}, "
          f"{len(info.get('functions', []))} Funktionen freigegeben")
    names = {f["name"] for f in info.get("functions", [])}
    fn = "core_calendar_get_action_events_by_timesort"
    print(f"     {fn}: {'freigegeben' if fn in names or not names else 'NICHT freigegeben'}")
    ev = moodle.fetch_deadlines(30)
    print(f"[OK] Fällige Aktivitäten nächste 30 Tage: {len(ev)}")
    for e in ev[:5]:
        print(f"     {dt.datetime.fromtimestamp(e['due']):%d.%m. %H:%M}  {e['type']:8} {e['course_short']}")


def test_mail():
    head("TSNmail (IMAP)")
    ask("IMAP_HOST", "IMAP-Server (z. B. imap.….at)")
    ask("IMAP_USER", "Mail-Benutzername (meist die volle Adresse)")
    ask("IMAP_PASSWORD", "Mail-Passwort", secret=True)
    from connectors import mail
    m = mail._connect()
    print(f"[OK] Login bei {config.IMAP_HOST}:{config.IMAP_PORT}")
    typ, folders = m.list()
    print(f"     Ordner: {len(folders or [])}")
    m.logout()
    items = mail.fetch_recent(14, 40)
    unread = sum(not x["seen"] for x in items)
    print(f"[OK] Mails der letzten 14 Tage: {len(items)}, davon ungelesen: {unread}")
    print(f"     Mit Vorschautext: {sum(bool(x['preview']) for x in items)}")


TESTS = {"untis": test_untis, "moodle": test_moodle, "mail": test_mail}

if __name__ == "__main__":
    which = sys.argv[1:] or list(TESTS)
    for name in which:
        try:
            TESTS[name]()
        except KeyError:
            print(f"Unbekannt: {name} (untis | moodle | mail)")
        except Exception as e:
            print(f"[FEHLER] {type(e).__name__}: {e}")
            if "-v" in sys.argv:
                traceback.print_exc()
