"""WebUntis über die JSON-RPC-Schnittstelle.

Endpoint: https://<server>/WebUntis/jsonrpc.do?school=<schule>
Ablauf:   authenticate -> Session-Cookie (JSESSIONID) -> getTimetable / getExams

Tests/Schularbeiten (in WebUntis gelb) werden auf drei Wegen erkannt, weil Schulen
das unterschiedlich pflegen:
  1. lstype == "ex" in getTimetable
  2. Wochen-Endpoint der Web-Oberfläche (api/public/timetable/weekly/data):
     is.exam / cellState "EXAM" – das ist die Quelle der gelben Felder
  3. Abgleich mit getExams (falls für Schüler freigegeben)
"""
import base64
import datetime as dt
import re
import threading

import requests

import config


class UntisError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


ERRORS = {
    -8504: "Benutzername oder Passwort falsch",
    -8509: "keine Berechtigung",
    -8520: "nicht angemeldet / Session abgelaufen",
    -8998: "Benutzer gesperrt",
    -32601: "Methode nicht gefunden",
}
EXAM_WORDS = re.compile(r"(Schularbeit|Prüfung|Pruefung|\bSA\b|\bTest\b)", re.I)


def configured() -> bool:
    return all((config.UNTIS_SERVER, config.UNTIS_SCHOOL, config.UNTIS_USER, config.UNTIS_PASSWORD))


def normalize_server(s: str) -> str:
    s = (s or "").strip().removeprefix("https://").removeprefix("http://").split("/")[0]
    if s and "." not in s:
        s += ".webuntis.com"
    return s


def _ymd(d: dt.date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _iso(n) -> str:
    s = str(n)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _hm(n) -> str:
    s = str(n).zfill(4)
    return f"{s[:2]}:{s[2:]}"


def _names(items) -> str:
    return ", ".join(i.get("name") or i.get("longname") or "" for i in items or [] if i).strip(", ")


def _orig(items) -> str:
    return ", ".join(i.get("orgname", "") for i in items or [] if i and i.get("orgname"))


class Untis:
    def __init__(self, server=None, school=None, user=None, password=None):
        self.server = normalize_server(server or config.UNTIS_SERVER)
        self.school = school or config.UNTIS_SCHOOL
        self.user = user or config.UNTIS_USER
        self.password = password or config.UNTIS_PASSWORD
        self.url = f"https://{self.server}/WebUntis/jsonrpc.do"
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "schul-dashboard/1.0"
        self.person = None
        self.subjects = None
        self.weekly_ok = None          # None = noch nicht probiert, True/False danach
        self.weekly_error = ""
        self.exams_denied = False      # getExams ist für Schüler oft gesperrt
        self.lock = threading.RLock()

    # ---------- Basis ----------
    def _rpc(self, method, params=None, retry=True):
        r = self.s.post(self.url, params={"school": self.school},
                        json={"id": "1", "method": method, "params": params or {}, "jsonrpc": "2.0"},
                        timeout=20)
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            code = data["error"].get("code")
            if code == -8520 and retry and method != "authenticate":
                self.login()
                return self._rpc(method, params, retry=False)
            msg = ERRORS.get(code) or data["error"].get("message", "unbekannter Fehler")
            raise UntisError(f"WebUntis {method}: {msg} ({code})", code)
        return data.get("result")

    def login(self):
        with self.lock:
            self.s.cookies.clear()
            res = self._rpc("authenticate", {"user": self.user, "password": self.password,
                                             "client": "schul-dashboard"}, retry=False)
            self.person = {"type": res.get("personType"), "id": res.get("personId"),
                           "klasse": res.get("klasseId")}
            # Die Web-Oberfläche erwartet zusätzlich dieses Cookie
            school_b64 = base64.b64encode(self.school.encode()).decode()
            self.s.cookies.set("schoolname", f'"_{school_b64}"', domain=self.server, path="/WebUntis")
            return self.person

    def _ensure(self):
        if self.person is None:
            self.login()

    def _element(self):
        p = self.person
        if p.get("id") and p.get("type") in (1, 2, 3, 4, 5):
            return {"id": p["id"], "type": p["type"]}      # 5 = Schüler
        if p.get("klasse"):
            return {"id": p["klasse"], "type": 1}           # Fallback: Klassen-Stundenplan
        raise UntisError("WebUntis: weder Personen- noch Klassen-ID erhalten")

    # ---------- Stundenplan ----------
    def timetable(self, start: dt.date, end: dt.date) -> list[dict]:
        with self.lock:
            self._ensure()
            opts = {
                "element": self._element(),
                "startDate": _ymd(start), "endDate": _ymd(end),
                "showInfo": True, "showSubstText": True, "showLsText": True,
                "klasseFields": ["id", "name"],
                "subjectFields": ["id", "name", "longname"],
                "teacherFields": ["id", "name"],
                "roomFields": ["id", "name"],
            }
            raw = self._rpc("getTimetable", {"options": opts}) or []
            weekly = self._weekly_exams(start, end)
            try:
                exams = self.exams(start, end)
            except Exception:
                exams = []
        out = [self._period(p) for p in raw]
        self._mark_exams(out, weekly, exams)
        out.sort(key=lambda p: (p["date"], p["start"], p["subject"]))
        return out

    @staticmethod
    def _period(p: dict) -> dict:
        code = p.get("code")                    # None | "cancelled" | "irregular"
        info = []
        if _orig(p.get("te")):
            info.append(f"Vertretung statt {_orig(p.get('te'))}")
        if _orig(p.get("ro")):
            info.append(f"Raum statt {_orig(p.get('ro'))}")
        for k in ("substText", "info", "lstext"):
            if p.get(k):
                info.append(str(p[k]).strip())
        if (_orig(p.get("te")) or _orig(p.get("ro"))) and not code:
            code = "irregular"
        info_s = " · ".join(dict.fromkeys(i for i in info if i))
        exam = p.get("lstype") == "ex" or bool(EXAM_WORDS.search(info_s))
        return {
            "date": _iso(p["date"]),
            "start": _hm(p["startTime"]),
            "end": _hm(p["endTime"]),
            "subject": _names(p.get("su")) or p.get("lstext") or "—",
            "teacher": _names(p.get("te")),
            "room": _names(p.get("ro")),
            "code": code,
            "info": info_s,
            "exam": exam,
            "exam_name": "",
        }

    @staticmethod
    def _mark_exams(periods, weekly: dict, exams: list):
        for p in periods:
            hit = weekly.get((p["date"], p["start"]))
            if hit is not None:
                p["exam"] = True
                p["exam_name"] = hit or p["exam_name"]
        for e in exams:
            for p in periods:
                if p["date"] != e["date"]:
                    continue
                if (e.get("start") and p["start"] == e["start"]) or (e.get("subject") and p["subject"] == e["subject"]):
                    p["exam"] = True
                    p["exam_name"] = p["exam_name"] or e.get("name", "")

    def _weekly_exams(self, start: dt.date, end: dt.date) -> dict:
        """{(datum, start): name} aller Prüfungs-Stunden laut Web-Oberfläche. Fehler -> {}."""
        if self.weekly_ok is False:
            return {}
        out = {}
        el = self._element()
        monday = start - dt.timedelta(days=start.weekday())
        try:
            d = monday
            while d <= end:
                r = self.s.get(f"https://{self.server}/WebUntis/api/public/timetable/weekly/data",
                               params={"elementType": el["type"], "elementId": el["id"],
                                       "date": d.isoformat(), "formatId": 1}, timeout=20)
                r.raise_for_status()
                data = r.json()["data"]["result"]["data"]
                names = {(e.get("type"), e.get("id")): e.get("name") or "" for e in data.get("elements", [])}
                for p in data.get("elementPeriods", {}).get(str(el["id"]), []):
                    flags = p.get("is") or {}
                    exam_obj = p.get("exam") if isinstance(p.get("exam"), dict) else {}
                    if flags.get("exam") or p.get("cellState") == "EXAM" or exam_obj:
                        subj = next((names.get((3, e.get("id"))) for e in p.get("elements", [])
                                     if e.get("type") == 3), "")
                        name = exam_obj.get("name") or (f"{exam_obj.get('examtype', 'Test')} {subj}".strip()
                                                        if exam_obj else "")
                        out[(_iso(p["date"]), _hm(p["startTime"]))] = name or (f"Test {subj}" if subj else "Test")
                d += dt.timedelta(days=7)
            self.weekly_ok = True
        except Exception as e:     # Endpoint nicht verfügbar -> nur die anderen Wege nutzen
            self.weekly_ok = False
            self.weekly_error = f"{type(e).__name__}: {e}"[:200]
        return out

    # ---------- Prüfungen ----------
    def _subject_names(self) -> dict:
        if self.subjects is None:
            try:
                self.subjects = {s["id"]: s.get("name", "") for s in self._rpc("getSubjects") or []}
            except UntisError:
                self.subjects = {}
        return self.subjects

    def exams(self, start: dt.date, end: dt.date) -> list[dict]:
        """Prüfungen laut getExams. Ist das gesperrt, kommt [] zurück – die Tests
        stehen dann trotzdem im Stundenplan (exam=True)."""
        if self.exams_denied:
            return []
        with self.lock:
            self._ensure()
            try:
                raw = self._rpc("getExams", {"examTypeId": 0, "startDate": _ymd(start),
                                             "endDate": _ymd(end)}) or []
            except UntisError as e:
                if e.code in (-8509, -32601):
                    self.exams_denied = True
                    return []
                raise
            names = self._subject_names()
        out = []
        for e in raw:
            subj = e.get("subject")
            subj = names.get(subj, "") if isinstance(subj, int) else (subj or "")
            out.append({"date": _iso(e["date"]), "subject": subj,
                        "name": e.get("name") or (f"Test {subj}" if subj else "Test"),
                        "start": _hm(e["startTime"]) if e.get("startTime") else ""})
        return sorted(out, key=lambda x: x["date"])

    def logout(self):
        try:
            self._rpc("logout", retry=False)
        except Exception:
            pass


def test_login(server, school, user, password) -> str:
    """Für die Einrichtung: prüft die Zugangsdaten. Gibt eine kurze Bestätigung zurück."""
    c = Untis(server, school, user, password)
    p = c.login()
    c.logout()
    return "angemeldet" + (" (Schüler)" if p.get("type") == 5 else "")


_client = None
_client_lock = threading.Lock()


def client() -> Untis:
    global _client
    with _client_lock:
        if _client is None:
            _client = Untis()
        return _client


def reset():
    global _client
    with _client_lock:
        _client = None
