"""SQLite-Speicher für eigene Termine und ToDos."""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    date       TEXT NOT NULL,          -- YYYY-MM-DD
    start_time TEXT NOT NULL DEFAULT '',
    end_time   TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    created    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS todos (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    text    TEXT NOT NULL,
    due     TEXT,                      -- YYYY-MM-DD oder NULL
    done    INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
"""


@contextmanager
def db():
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init():
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript(SCHEMA)


# ---------- Termine ----------
def _event(r):
    return {"id": r["id"], "title": r["title"], "date": r["date"],
            "from": r["start_time"], "to": r["end_time"], "note": r["note"]}


def list_events():
    with db() as con:
        return [_event(r) for r in con.execute("SELECT * FROM events ORDER BY date, start_time")]


def get_event(eid):
    with db() as con:
        r = con.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
        return _event(r) if r else None


def add_event(e):
    with db() as con:
        cur = con.execute(
            "INSERT INTO events (title, date, start_time, end_time, note, created) VALUES (?,?,?,?,?,?)",
            (e["title"], e["date"], e["from"], e["to"], e["note"], time.time()))
        eid = cur.lastrowid
    return get_event(eid)


def update_event(eid, e):
    with db() as con:
        con.execute("UPDATE events SET title=?, date=?, start_time=?, end_time=?, note=? WHERE id=?",
                    (e["title"], e["date"], e["from"], e["to"], e["note"], eid))
    return get_event(eid)


def delete_event(eid):
    with db() as con:
        return con.execute("DELETE FROM events WHERE id = ?", (eid,)).rowcount > 0


# ---------- ToDos ----------
def _todo(r):
    return {"id": r["id"], "text": r["text"], "due": r["due"], "done": bool(r["done"])}


def list_todos():
    with db() as con:
        return [_todo(r) for r in con.execute("SELECT * FROM todos ORDER BY done, due IS NULL, due, id")]


def get_todo(tid):
    with db() as con:
        r = con.execute("SELECT * FROM todos WHERE id = ?", (tid,)).fetchone()
        return _todo(r) if r else None


def add_todo(text, due):
    with db() as con:
        cur = con.execute("INSERT INTO todos (text, due, done, created) VALUES (?,?,0,?)",
                          (text, due, time.time()))
        tid = cur.lastrowid
    return get_todo(tid)


def update_todo(tid, fields):
    allowed = {k: v for k, v in fields.items() if k in ("text", "due", "done")}
    if not allowed:
        return get_todo(tid)
    sets = ", ".join(f"{k} = ?" for k in allowed)
    with db() as con:
        con.execute(f"UPDATE todos SET {sets} WHERE id = ?", (*allowed.values(), tid))
    return get_todo(tid)


def delete_todo(tid):
    with db() as con:
        return con.execute("DELETE FROM todos WHERE id = ?", (tid,)).rowcount > 0
