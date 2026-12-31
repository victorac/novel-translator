"""Novel translator. Run this, then open the address it prints.

  python app.py

Only this computer can open it. To allow your home network too, set NOVEL_HOST
to 0.0.0.0.

Your books are kept in a NovelTranslator folder in your home folder. To use
another place, set NOVEL_DATA. Keep it out of any synced folder.
"""

import base64
import ipaddress
import json
import os
import queue
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

import books
import people
import research
from engine import JAPANESE, TEXT_BEFORE, Engine, EngineError, Stopped, latest, occurring, plain, user_setting
from knowledge import load_entries, pairs

HERE = Path(__file__).resolve().parent
DATA = Path(user_setting("NOVEL_DATA") or Path.home() / "NovelTranslator")
PORT = int(os.environ.get("NOVEL_PORT", "8765"))
HOST = user_setting("NOVEL_HOST") or "127.0.0.1"
LARGEST_UPLOAD = 200 * 1024 * 1024
PAGE = HERE / "static"  # built from page/ with npm run build
FILE_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2"}

TABLES = """
CREATE TABLE IF NOT EXISTS book (id INTEGER PRIMARY KEY, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS chapter (id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES book ON DELETE CASCADE,
  position INTEGER NOT NULL, title TEXT NOT NULL, title_en TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS line (id INTEGER PRIMARY KEY, chapter_id INTEGER NOT NULL REFERENCES chapter ON DELETE CASCADE,
  position INTEGER NOT NULL, ja TEXT NOT NULL, en TEXT NOT NULL DEFAULT '', edited INTEGER NOT NULL DEFAULT 0,
  suggestion TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS entry (id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES book ON DELETE CASCADE,
  ja TEXT NOT NULL, en TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'term', gender TEXT NOT NULL DEFAULT 'unknown',
  note TEXT NOT NULL DEFAULT '', quote TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'proposed',
  from_chapter INTEGER NOT NULL DEFAULT 1, UNIQUE (book_id, ja));
CREATE TABLE IF NOT EXISTS fact (id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES entry ON DELETE CASCADE,
  text TEXT NOT NULL, quote TEXT NOT NULL DEFAULT '', found_chapter INTEGER NOT NULL DEFAULT 1,
  from_chapter INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'approved', UNIQUE (entry_id, text));
CREATE TABLE IF NOT EXISTS scene (id INTEGER PRIMARY KEY, chapter_id INTEGER NOT NULL REFERENCES chapter ON DELETE CASCADE,
  first INTEGER NOT NULL, last INTEGER NOT NULL, told TEXT);
CREATE TABLE IF NOT EXISTS suggestion (id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL REFERENCES book ON DELETE CASCADE,
  kind TEXT NOT NULL, ja TEXT NOT NULL, value TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', chapter INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'open', UNIQUE (book_id, kind, ja, value));
CREATE TABLE IF NOT EXISTS undo (chapter_id INTEGER NOT NULL REFERENCES chapter ON DELETE CASCADE, what TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (chapter_id, what));
CREATE TABLE IF NOT EXISTS relation (id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES entry ON DELETE CASCADE,
  other_id INTEGER NOT NULL REFERENCES entry ON DELETE CASCADE, text TEXT NOT NULL, from_chapter INTEGER NOT NULL DEFAULT 1, UNIQUE (entry_id, other_id, text));
CREATE TABLE IF NOT EXISTS joined (id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL REFERENCES entry ON DELETE CASCADE, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS scene_chapter ON scene (chapter_id, first);
CREATE INDEX IF NOT EXISTS line_chapter ON line (chapter_id, position);
CREATE INDEX IF NOT EXISTS chapter_book ON chapter (book_id, position);
"""
# relation: the user says who somebody is to another: entry_id is other_id's text, Kaoru is Kashiwagi's apprentice. joined: the card that
# became a part of entry_id, to get it back.
# fact: the user's own lines about a name. scene: what PLaMo was told when it translated these lines. undo: what a reset
# removed, until the next one. suggestion: what follows from a correction (spelling, gender, note), or two names that may be
# one person (link).

NEW_COLUMNS = {  # added to a library that was made without them
    # reader: the model that finds the names. wanted: no longer used
    "book": {"wanted": "TEXT NOT NULL DEFAULT ''", "reader": "TEXT NOT NULL DEFAULT 'Gemma'"},
    "chapter": {"names_before": "TEXT NOT NULL DEFAULT ''"},  # no longer used
    # problem: the user's comment on a line. comment: the same, kept after a version was chosen. reason: why Gemma suggests it.
    # before: the English that a new translation replaced. original: the Japanese before the user corrected it.
    # learned: the correction was used for the rest of the book. person: PLaMo's English, if a he or she in it was corrected
    "line": {"problem": "TEXT NOT NULL DEFAULT ''", "comment": "TEXT NOT NULL DEFAULT ''", "before": "TEXT NOT NULL DEFAULT ''",
             "original": "TEXT NOT NULL DEFAULT ''", "reason": "TEXT NOT NULL DEFAULT ''", "learned": "INTEGER NOT NULL DEFAULT 0",
             "person": "TEXT NOT NULL DEFAULT ''"},
    # main: which of the names is shown in lists, if not the first. seen: the last finding the user has seen
    "entry": {"found_chapter": "INTEGER NOT NULL DEFAULT 1", "aliases": "TEXT NOT NULL DEFAULT ''", "fixed": "INTEGER NOT NULL DEFAULT 1",
              "sorted": "INTEGER NOT NULL DEFAULT 0", "main": "TEXT NOT NULL DEFAULT ''",
              "who": "TEXT NOT NULL DEFAULT ''",  # one sentence on who or what it is
              "type": "TEXT NOT NULL DEFAULT ''",  # what Gemma says it is, more exactly than kind: a family, a skill, can't tell
              "guess": "INTEGER NOT NULL DEFAULT 0",  # the reading of the kanji isn't certain, and the English goes by it
              "choices": "TEXT NOT NULL DEFAULT ''",  # how else it can be read: [[reading, English]]
              "seen": "INTEGER NOT NULL DEFAULT 0"},
    # gemma: Gemma wrote it, on a card that was joined to this one. The first line it writes on a card is entry.who
    "fact": {"other": "INTEGER REFERENCES entry ON DELETE CASCADE", "until_chapter": "INTEGER", "gemma": "INTEGER NOT NULL DEFAULT 0",
             "mark": "TEXT NOT NULL DEFAULT ''"},  # to know a line again that came with a joined card. SQLite gives an id away again
}


class Problem(Exception):
    """Something the person can act on."""


@contextmanager
def database():
    db = sqlite3.connect(DATA / "library.db", timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.create_function("is_japanese", 1, lambda text: bool(JAPANESE.search(text or "")))
    try:
        with db:
            yield db
    finally:
        db.close()


def one(db, sql, *values):
    row = db.execute(sql, values).fetchone()
    if row is None:
        raise Problem("That item no longer exists. Reload the page.")
    return row


def columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def store_names_apart(db):
    """The names of one person were one text, ハナちゃん=Hana、花=Hana, which was cut wherever a name had a comma, a slash or a ＝ in it.
    Now each stands on its own."""
    def apart(text):
        if text.startswith("["):
            return text
        found = [part.partition("=") for part in re.split(r"[、,，/／]", text.replace("＝", "="))]
        return json.dumps([[ja.strip(), en.strip()] for ja, _, en in found if ja.strip()], ensure_ascii=False)
    for e in db.execute("SELECT id, aliases FROM entry WHERE aliases != ''").fetchall():
        db.execute("UPDATE entry SET aliases = ? WHERE id = ?", (apart(e["aliases"]), e["id"]))
    for u in db.execute("SELECT chapter_id, data FROM undo WHERE what = 'names'").fetchall():
        data = json.loads(u["data"])
        for name in data["names"]:
            name["aliases"] = apart(name["aliases"])
        db.execute("UPDATE undo SET data = ? WHERE chapter_id = ? AND what = 'names'", (json.dumps(data, ensure_ascii=False), u["chapter_id"]))


def prepare_database():
    with database() as db:
        old = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'fact'").fetchone() \
            and db.execute("PRAGMA user_version").fetchone()[0]
        if old is not None and old < 8:  # keep a copy from before
            copy = sqlite3.connect(DATA / f"library-before-{'scenes' if old < 7 else 'names'}.db")
            db.backup(copy)
            copy.close()
        db.executescript(TABLES)
        for table, wanted in NEW_COLUMNS.items():
            for name in wanted.keys() - columns(db, table):
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {wanted[name]}")
        if old is not None and old < 6:
            leave_profiles(db, old)
        if old is not None and old < 8:
            store_names_apart(db)
        db.execute("PRAGMA user_version = 8")


def leave_profiles(db, old):
    """Brings an earlier library up to date: profiles written by a model go. What stays: approved and rejected names, and the
    user's own notes. The notes on the book that the trial made are used on, in a copy."""
    if old < 3:
        db.execute("INSERT OR IGNORE INTO fact (entry_id, text, from_chapter, status) SELECT id, note, from_chapter, 'approved' FROM entry WHERE note != ''")
    made = " OR ".join(["status != 'approved'", "quote != ''", *(["kind != 'note'"] if "kind" in columns(db, "fact") else [])])
    db.execute(f"DELETE FROM fact WHERE {made}")  # own notes have no quote
    suggested = set()
    trial, kept = DATA / "trial.db", DATA / "research.db"
    if trial.exists() and not kept.exists():
        part = DATA / "research.part"
        source, copy = sqlite3.connect(trial), sqlite3.connect(part)
        source.backup(copy)
        source.close()
        for table in ("brief", "english", "run", "name"):
            copy.execute(f"DROP TABLE IF EXISTS {table}")
        if copy.execute("SELECT 1 FROM sqlite_master WHERE name = 'suggested'").fetchone():
            suggested = {tuple(r) for r in copy.execute("SELECT book, ja FROM suggested")}
        copy.commit()
        copy.close()
        part.replace(kept)
    for e in db.execute("SELECT id, book_id, ja FROM entry WHERE status = 'proposed' AND id NOT IN (SELECT entry_id FROM fact)").fetchall():
        if (e["book_id"], e["ja"]) not in suggested:  # an old sheet nobody looked at. Real names are suggested again
            db.execute("DELETE FROM entry WHERE id = ?", (e["id"],))
    for table in ("support", "evidence", "apart"):
        db.execute(f"DROP TABLE IF EXISTS {table}")


def chapter_lines(db, chapter_id):
    return [dict(r) for r in db.execute("SELECT * FROM line WHERE chapter_id = ? ORDER BY position", (chapter_id,))]


# ---------- background work, one job at a time ----------

class Worker:
    """Runs what the user clicked. Finding names gives way to translating, and goes on after it."""

    def __init__(self, engine):
        self.engine = engine
        self.waiting, self.current, self.paused = [], None, None
        self.news = threading.Condition()
        self.message, self.done, self.total, self.error, self.version = "", 0, 0, "", 0
        self.trail = []  # what the models did in this job, growing
        self.scene, self.began, self.expected = None, 0, None
        threading.Thread(target=self.run, daemon=True).start()

    def add(self, kind, job, *arguments, **about):
        with self.news:
            if any(j and j["kind"] == kind for j in (self.current, self.paused, *self.waiting)):
                raise Problem("That is still running. Wait for it, or stop it first.")
            self.error = ""
            self.waiting.append({"kind": kind, "job": job, "arguments": arguments, "about": about, "cancelled": False})
            self.version += 1
            self.news.notify()

    def stop(self, kind=None):
        with self.news:
            self.waiting = [j for j in self.waiting if kind and j["kind"] != kind]
            if self.paused and (not kind or self.paused["kind"] == kind):
                self.paused["cancelled"] = True
            if self.current and (not kind or self.current["kind"] == kind):
                self.engine.stop_requested.set()
            self.version += 1

    def doing(self, kind=None):
        jobs = [j for j in (self.current, self.paused, *self.waiting) if j]
        return any(not kind or j["kind"] == kind for j in jobs)

    def say(self, message, done=None, total=None):
        self.message = message
        if total is not None:
            self.done, self.total = done, total

    def changed(self):
        """Something was saved that the page should show."""
        self.version += 1

    def give_way(self):
        """Called between the parts of a job that can wait: does what the user wants sooner."""
        self.engine.check_stop()
        while True:
            with self.news:
                job = next((j for j in self.waiting if j["kind"] != "names"), None)
                if not job:
                    return
                self.waiting.remove(job)
                kept = (self.current, self.trail, self.scene, self.began, self.expected, self.done, self.total)
                self.paused = self.current
            self.do(job)
            with self.news:
                paused, self.paused = self.paused, None
                self.current, self.trail, self.scene, self.began, self.expected, self.done, self.total = kept
            if paused["cancelled"]:
                raise Stopped

    def do(self, job):
        with self.news:
            self.current, self.trail, self.scene, self.message, self.done, self.total = job, [], None, "", 0, 0
            self.began, self.expected = time.time(), None
            self.engine.stop_requested.clear()
            self.version += 1
        try:
            job["job"](self, *job["arguments"])
        except Stopped:
            pass
        except (EngineError, Problem) as error:
            self.error = str(error)
        except Exception as error:  # keep the app alive and show what happened
            traceback.print_exc()
            self.error = f"Unexpected problem: {error}"
        self.engine.stop_requested.clear()

    def run(self):
        while True:
            with self.news:
                while not self.waiting:
                    self.current = None
                    self.news.wait()
                job = self.waiting.pop(0)
            self.do(job)
            with self.news:
                self.current = None
                self.version += 1

    def state(self):
        show = lambda j: {"kind": j["kind"], **j["about"]}
        with self.news:
            current, paused, waiting = self.current, self.paused, list(self.waiting)
            live, left = dict(self.engine.live), None
            if current and self.expected:
                left = max(0, self.expected - (time.time() - self.began))
            return {"busy": bool(current), "current": show(current) if current else None, "waiting": [show(j) for j in ([paused] if paused else []) + waiting],
                    "message": self.message, "done": self.done, "total": self.total, "error": self.error, "version": self.version, "scene": self.scene,
                    "live": live if current else None, "trail": list(self.trail) if current else [], "left": left,
                    "elapsed": time.time() - self.began if current else 0}


def outdated(piece, told):
    """Whether PLaMo was told something else when it translated these lines. told = {(first, last): JSON}"""
    before = told.get((piece["lines"][0], piece["lines"][-1]))
    return bool(before) and any(json.loads(before)[k] != piece[k] for k in ("context", "terms"))


def missing(lines, told):
    """The Japanese lines that have no English yet. Not those that PLaMo was given and wrote nothing for: asked again, it would
    answer the same. If the user corrects the Japanese of such a line, it is missing again."""
    silent = {n: json.loads(t).get("silent", ()) for (first, last), t in told.items() for n in range(first, last + 1)}
    return [l for l in lines if JAPANESE.search(l["ja"]) and not l["en"] and l["ja"] not in silent.get(l["position"], ())]


def finished(db, chapter_id):
    """Whether nothing is left to translate in a chapter that has some English."""
    return not missing(chapter_lines(db, chapter_id), told_of(db, chapter_id))


def told_of(db, chapter_id):
    return {(r["first"], r["last"]): r["told"] for r in db.execute("SELECT * FROM scene WHERE chapter_id = ?", (chapter_id,)) if r["told"]}


def chapter_and_book(db, chapter_id):
    chapter = dict(one(db, "SELECT * FROM chapter WHERE id = ?", chapter_id))
    return chapter, dict(one(db, "SELECT * FROM book WHERE id = ?", chapter["book_id"]))


def scenes_of_chapter(chapter, book, text, lines, told, plan):
    """The scenes of a chapter as the page shows them, once they are known: first and last line, and how far each one is."""
    with research.store(DATA) as db:
        units = research.units_of(db, book["id"], text, chapter["id"])
    points = research.points_of(DATA, book["id"])
    by_line, parts, scenes = {l["position"]: l for l in lines}, {p["first"]: p for p in plan}, []
    for unit in units:
        first, last = unit[0]["line"], unit[-1]["line"]
        own = [by_line[n] for n in range(first, last + 1) if n in by_line and JAPANESE.search(by_line[n]["ja"])]
        part = parts.get(first)
        english, done = any(l["en"] for l in own), not missing(own, told)
        # The English is there, but something it rests on is different now.
        stale = bool((english or done) and part and (part["again"] or any(outdated(p, told) for p in part["pieces"])))
        scenes.append({"first": first, "last": last, "done": done, "started": english or done, "researched": bool(part and part["researched"]), "stale": stale,
                       "point": points.get(unit[0]["n"], "") if done else ""})
    return scenes


def find_names(worker, chapter_id, reader):
    with database() as db:
        chapter, book = chapter_and_book(db, chapter_id)
    text = research.copy_text(DATA, book["id"])
    if research.last_line(text, chapter_id) is None:
        raise Problem("This chapter has no Japanese.")
    research.list_names(worker, DATA, book["id"], text, chapter_id, reader, worker.trail, book["notes"].strip())


def ready(worker, chapter_id):
    """What a job on a chapter needs, as it is now: chapter, book, Japanese, decisions, its scenes and its plan."""
    with database() as db:
        chapter, book = chapter_and_book(db, chapter_id)
    story, text = book["notes"].strip(), research.copy_text(DATA, book["id"])
    end = research.last_line(text, chapter_id)
    if end is None:
        raise Problem("This chapter has no Japanese.")
    research.find_scenes(worker, DATA, book["id"], text, end)
    decisions = research.decisions_of(DATA, book["id"])
    with database() as db:
        lines, told = chapter_lines(db, chapter_id), told_of(db, chapter_id)
    plan = research.plan_of(DATA, book["id"], decisions, story, chapter_id)
    return chapter, book, story, text, decisions, scenes_of_chapter(chapter, book, text, lines, told, plan), plan


def translate(worker, chapter_id, reach, only):
    """PLaMo translates scene by scene, with what is known by then, so that corrections help the scenes after it. Research is only
    done when the user asks for it. reach: scene or chapter. only: the first line of a scene to do again."""
    speed, began = 0, time.time()
    while True:
        worker.give_way()
        worker.say("Getting ready")
        chapter, book, story, text, decisions, scenes, plan = ready(worker, chapter_id)
        left = [s for s in scenes if (s["first"] == only if only else not s["done"] or s["stale"])]
        if not left:
            break
        scene, size = left[0], lambda s: s["last"] - s["first"] + 1
        worker.began = time.time()
        worker.expected = speed * sum(map(size, left)) if speed and reach == "chapter" else None
        write_scene(worker, book, chapter, scene, next(p for p in plan if p["first"] == scene["first"]), decisions, only)
        speed = (time.time() - began) / size(scene)
        began = time.time()
        research.refreshed(DATA, book["id"], chapter_id, scene["first"])
        worker.changed()
        if only or reach != "chapter" and len(left) > 1:
            check_people(worker, chapter_id)
            return
    # The chapter is done. Everything that needs Gemma is done in one go, because it has to be loaded for it.
    check_people(worker, chapter_id)
    worker.expected = None

    def on_scene(first):
        worker.scene, worker.trail = {"chapter": chapter_id, "first": first, "phase": "open"}, []
    research.open_points(worker, DATA, book["id"], text, chapter_id, decisions, story, on_scene)


def check_people(worker, chapter_id):
    """Every scene that was translated since the last time: is it the right he or she? Lines the user wrote stay as they are."""
    with database() as db:
        chapter, book = chapter_and_book(db, chapter_id)
    text = research.copy_text(DATA, book["id"])
    with research.store(DATA) as db:
        units = research.units_of(db, book["id"], text, chapter_id)
    left = [u for u in units if not people.looked_at(DATA, book["id"], chapter_id, u[0]["line"], u[-1]["line"])]
    step = research.Step(worker, "Checking he and she", len(left))
    for unit in left:
        worker.give_way()
        with database() as db:
            lines, told = {l["position"]: l for l in chapter_lines(db, chapter_id)}, told_of(db, chapter_id)
        own = [lines[l["line"]] for l in unit if l["line"] in lines and JAPANESE.search(l["ja"])]
        if not own or missing(own, told):
            continue  # it isn't translated yet
        worker.expected, worker.scene, worker.trail = None, {"chapter": chapter_id, "first": unit[0]["line"], "phase": "people"}, []
        step.at("")
        better = people.look(worker, DATA, book["id"], text, unit, {l["position"]: l["en"] for l in own if not l["edited"]}, book["notes"].strip(), step)
        with database() as db:
            for n, english in better.items():  # an edit made meanwhile wins
                db.execute("UPDATE line SET person = en, en = ? WHERE id = ? AND edited = 0 AND en = ?", (english, lines[n]["id"], lines[n]["en"]))
        research.save_version(DATA, book["id"], chapter_id, "researched", better)
        step.finished(1)
        worker.changed()


def research_scene(worker, chapter_id, first, comment):
    """The user wants a scene looked into. PLaMo only translates it again if that brought something it can be told."""
    chapter, book, story, text, decisions, scenes, plan = ready(worker, chapter_id)
    scene = next((s for s in scenes if s["first"] == first), None)
    if not scene:
        raise Problem("That scene has changed. Reload the page.")
    worker.trail, worker.scene = [], {"chapter": chapter_id, "first": first, "phase": "research"}
    worker.changed()
    with research.store(DATA) as db:
        unit = next(u for u in research.units_of(db, book["id"], text, chapter_id) if u[0]["line"] == first)
    found = research.look_up(worker, DATA, book["id"], text, unit, decisions, story, worker.trail, comment)
    research.save_findings(DATA, book["id"], unit, found, worker.trail)
    if any(f["status"] == "told" for f in found):
        part = next(p for p in research.plan_of(DATA, book["id"], decisions, story, chapter_id) if p["first"] == first)
        write_scene(worker, book, chapter, scene, part, decisions, True)
        research.refreshed(DATA, book["id"], chapter_id, first)
        check_people(worker, chapter_id)
    worker.result = {"scene": first, "found": sum(f["status"] == "told" for f in found)}


def lines_before(chapter, first):
    """What PLaMo sees before a scene: the text before it, as the user left it. Near the start of a chapter also the end of the
    chapter before, and then the title, which separates the two."""
    with database() as db:
        own = [l for l in chapter_lines(db, chapter["id"]) if l["position"] < first and l["en"]]
        rows, start = [], []
        if sum(len(plain(l["ja"])) for l in own) < TEXT_BEFORE:
            earlier = db.execute("SELECT id FROM chapter WHERE book_id = ? AND position < ? ORDER BY position DESC LIMIT 1", (chapter["book_id"], chapter["position"])).fetchone()
            rows = [l for l in chapter_lines(db, earlier["id"]) if l["en"]] if earlier else []
            title, title_en = plain(chapter["title"]).strip(), one(db, "SELECT title_en FROM chapter WHERE id = ?", chapter["id"])["title_en"]
            start = [(title, title_en or title)] if title and (title_en or not JAPANESE.search(title)) else [("＊", "＊")] if rows else []
    pair = lambda l: (plain(l["ja"]), l["en"])
    return latest([*map(pair, rows), *start, *map(pair, own)])


def write_scene(worker, book, chapter, scene, part, decisions, again):
    """PLaMo translates one scene. Lines the user wrote are kept, and PLaMo sees them."""
    engine = worker.engine
    worker.scene = {"chapter": chapter["id"], "first": scene["first"], "phase": "translate"}
    worker.changed()
    if not chapter["title_en"] and JAPANESE.search(plain(chapter["title"])):
        title = engine.translate_scene([plain(chapter["title"])], "", research.spellings(decisions), [], worker.say)[0]
        with database() as db:
            db.execute("UPDATE chapter SET title_en = ? WHERE id = ? AND title_en = ''", (title, chapter["id"]))
    with database() as db:
        lines, told = {l["position"]: l for l in chapter_lines(db, chapter["id"])}, told_of(db, chapter["id"])
    history, before = lines_before(chapter, scene["first"]), None
    people.forget(DATA, book["id"], chapter["id"], scene["first"], scene["last"])
    for piece in part["pieces"]:
        engine.check_stop()
        new = bool(again) or outdated(piece, told) or (piece["lines"][0], piece["lines"][-1]) not in told
        write = [n for n in piece["lines"] if not lines[n]["edited"] and (new or not lines[n]["en"])]
        if before and any(lines[n]["ja"].strip() and not JAPANESE.search(lines[n]["ja"]) for n in range(before["lines"][-1] + 1, piece["lines"][0]) if n in lines):
            history.append(("＊", "＊"))  # a break the author marked
        worker.say("Translating")
        result = engine.translate_scene([plain(lines[n]["ja"]) for n in piece["lines"]], "\n".join(dict.fromkeys([*piece["context"].split("\n"), *piece["found"]])).strip(),
                                        piece["terms"], history, worker.say) if write else []
        first, last = piece["lines"][0], piece["lines"][-1]
        with database() as db:
            for n, english in zip(piece["lines"], result):
                if n in write and english:  # an edit made meanwhile wins, and nothing doesn't replace what is there
                    db.execute("UPDATE line SET before = en, en = ?, person = '', suggestion = '', problem = '', reason = '' WHERE id = ? AND edited = 0", (english, lines[n]["id"]))
            for n in piece["lines"]:
                lines[n]["en"] = one(db, "SELECT en FROM line WHERE id = ?", lines[n]["id"])["en"]
            silent = [lines[n]["ja"] for n in piece["lines"] if not lines[n]["en"]]
            db.execute("DELETE FROM scene WHERE chapter_id = ? AND first <= ? AND last >= ?", (chapter["id"], last, first))
            db.execute("INSERT INTO scene (chapter_id, first, last, told) VALUES (?,?,?,?)", (
                chapter["id"], first, last, json.dumps({**{k: piece[k] for k in ("context", "terms", "found")}, "silent": silent}, ensure_ascii=False)))
        research.save_version(DATA, book["id"], chapter["id"], "researched", {n: en for n, en in zip(piece["lines"], result) if n in write})
        worker.changed()
        history = latest(history + [(plain(lines[n]["ja"]), lines[n]["en"]) for n in piece["lines"] if lines[n]["en"]])
        before = piece


def line_and_book(db, line_id):
    line = dict(one(db, "SELECT l.*, c.position AS chapter, c.book_id FROM line l JOIN chapter c ON c.id = l.chapter_id WHERE l.id = ?", line_id))
    return line, dict(one(db, "SELECT * FROM book WHERE id = ?", line["book_id"]))


def suggest_line(worker, line_id, note):
    """Gemma looks up what could settle the line, and then writes it again."""
    with database() as db:
        line, book = line_and_book(db, line_id)
        near = [l for l in chapter_lines(db, line["chapter_id"]) if -6 <= l["position"] - line["position"] <= 4]
    text, decisions, story = research.copy_text(DATA, book["id"]), research.decisions_of(DATA, book["id"]), book["notes"].strip()
    n = next(l["n"] for l in text if l["chapter_id"] == line["chapter_id"] and l["line"] == line["position"])
    with research.store(DATA) as db:
        unit = next((u for u in research.units_of(db, book["id"], text, line["chapter_id"]) if u[0]["n"] <= n <= u[-1]["n"]), None) or [text[n]]
    parts = research.plan_of(DATA, book["id"], decisions, story, line["chapter_id"])
    piece = next((p for part in parts for p in part["pieces"] if line["position"] in p["lines"]), None)
    context = "\n".join([piece["context"], *piece["found"]]) if piece else "\n".join([story] * bool(story) + research.decided(decisions, plain(line["ja"]), "", line["chapter"])[0])
    if cards := research.cards_for(DATA, book["id"], "\n".join(plain(l["ja"]) for l in near), line["chapter"]):
        context = "\n".join(filter(None, [context, research.in_english(cards, decisions)]))
    # The same research as for a scene, with this line in focus. What it finds goes into the profiles, not into the scene.
    found = research.look_up(worker, DATA, book["id"], text, unit, decisions, story, worker.trail, note, n, {n: line["en"]})
    earlier = "\n".join(f"{research.in_english(f['text'], decisions)} ({f['quote']})" for f in found if f["status"] == "told")
    answer, why = worker.engine.suggest_fix(
        [(plain(l["ja"]), l["en"]) for l in near if l["position"] < line["position"]], plain(line["ja"]),
        [(plain(l["ja"]), l["en"]) for l in near if l["position"] > line["position"]], line["en"],
        context, research.spellings(decisions), note, worker.say, earlier)
    if not answer:
        raise Problem("Gemma couldn't find a different version of that line.")
    with database() as db:
        db.execute("UPDATE line SET suggestion = ?, problem = ?, reason = ? WHERE id = ?", ("\n".join(answer), note, " ".join([*(f["text"] for f in found if f["status"] == "told"), why]).strip(), line_id))


def learn_line(worker, line_id):
    with database() as db:
        line, book = line_and_book(db, line_id)
    text = research.copy_text(DATA, book["id"])
    found = research.learn(worker, DATA, book["id"], text, line["chapter_id"], line["position"], book["notes"].strip())
    with database() as db:
        db.execute("UPDATE line SET learned = 1 WHERE id = ?", (line_id,))
        names = [dict(r) for r in db.execute("SELECT ja, en, aliases FROM entry WHERE book_id = ?", (book["id"],))]
    english = {ja: en or e["en"] for e in names for ja, en in [(e["ja"], e["en"]), *pairs(e["aliases"])]}
    worker.result = {"line": line_id, "about": [english.get(ja, ja) for ja in found]}


# ---------- the web side ----------

def add_chapters(db, book_id, chapters, after=0):
    """after: the number of the chapter before them. Returns the numbers of the new chapters in the database."""
    added = []
    for position, (title, lines) in enumerate(chapters, after + 1):
        chapter_id = db.execute("INSERT INTO chapter (book_id, position, title) VALUES (?,?,?)",
                                (book_id, position, title)).lastrowid
        db.executemany("INSERT INTO line (chapter_id, position, ja) VALUES (?,?,?)",
                       [(chapter_id, n, ja) for n, ja in enumerate(lines, 1)])
        added.append(chapter_id)
    return added


def move_chapters(db, book_id, first, by):
    """The chapters from this number on get higher numbers, wherever a chapter is meant by its number."""
    number = lambda n: n + by if n is not None and n >= first else n
    db.execute("UPDATE chapter SET position = position + ? WHERE book_id = ? AND position >= ?", (by, book_id, first))
    for column in ("found_chapter", "from_chapter"):
        db.execute(f"UPDATE entry SET {column} = {column} + ? WHERE book_id = ? AND {column} >= ?", (by, book_id, first))
    for column in ("found_chapter", "from_chapter", "until_chapter"):
        db.execute(f"UPDATE fact SET {column} = {column} + ? WHERE {column} >= ? AND entry_id IN (SELECT id FROM entry WHERE book_id = ?)", (by, first, book_id))
    db.execute("UPDATE relation SET from_chapter = from_chapter + ? WHERE from_chapter >= ? AND entry_id IN (SELECT id FROM entry WHERE book_id = ?)", (by, first, book_id))
    db.execute("UPDATE suggestion SET chapter = chapter + ? WHERE book_id = ? AND chapter >= ?", (by, book_id, first))
    for j, data in joined_cards(db, book_id):
        for row in (data["was"], data["other"], *data["facts"]):
            row.update({k: number(row[k]) for k in ("found_chapter", "from_chapter", "until_chapter") if k in row})
        db.execute("UPDATE joined SET data = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), j))
    for u, data in undos(db, book_id, "names"):
        for row in [*data["names"], *(f for r in data["names"] for f in r["facts"]), *data["links"], *data.get("relations", ())]:
            row.update({k: number(row[k]) for k in ("chapter", "found_chapter", "from_chapter", "until_chapter") if k in row})
        keep_undo(db, u, "names", data)
    return number


def joined_cards(db, book_id):
    """The cards that became a part of another one: [(id, data)]"""
    return [(r["id"], json.loads(r["data"])) for r in db.execute("SELECT j.id, j.data FROM joined j JOIN entry e ON e.id = j.entry_id WHERE e.book_id = ? ORDER BY j.id", (book_id,)).fetchall()]


def undos(db, book_id, what):
    """What a reset took away in the chapters of a book: [(chapter, data)]"""
    return [(u["chapter_id"], json.loads(u["data"])) for u in db.execute(
        "SELECT u.chapter_id, u.data FROM undo u JOIN chapter c ON c.id = u.chapter_id WHERE c.book_id = ? AND u.what = ?", (book_id, what)).fetchall()]


def keep_undo(db, chapter_id, what, data):
    db.execute("INSERT OR REPLACE INTO undo VALUES (?,?,?)", (chapter_id, what, json.dumps(data, ensure_ascii=False)))


def move_undone(db, book_id, new):
    """What a reset took away has to fit when it is put back. new: {old number of a line: new number}"""
    for u, data in undos(db, book_id, "translation"):
        data["research"] = {table: [r for r in (research.moved(table, r, new) for r in rows) if r] for table, rows in data["research"].items()}
        keep_undo(db, u, "translation", data)


def text_field(body, name, required=False):
    value = body.get(name, "")
    if not isinstance(value, str):
        raise Problem(f"“{name}” must be text.")
    value = value.strip()
    if required and not value:
        raise Problem(f"Fill in “{name}”.")
    return value


def read_new_text(body):
    """An uploaded file or pasted text → (title, chapters)."""
    if "file" in body:
        title, chapters = books.read_file(text_field(body, "filename", True), base64.b64decode(body["file"]))
    else:
        title, chapters = text_field(body, "title"), books.split_chapters(text_field(body, "text", True))
    if not chapters:
        raise Problem("There is no text for a chapter in it.")
    return title, chapters


def number(body, name, default):
    try:
        return max(1, int(body[name])) if body.get(name) else default
    except (TypeError, ValueError):
        raise Problem("A chapter must be a number.")


KINDS = ("character", "place", "group", "institution", "slang", "term")


class Api:
    def __init__(self, worker):
        self.worker = worker

    # ---------- books ----------

    def get_books(self, body):
        with database() as db:
            all_books = [{**dict(r), "chapters": []} for r in db.execute("SELECT id, title FROM book ORDER BY id DESC")]
            chapters = {b["id"]: b["chapters"] for b in all_books}
            # A chapter without any Japanese, such as a page with a picture, is neither done nor left to do.
            for c in db.execute(
                    "SELECT id, book_id, position, EXISTS (SELECT 1 FROM line WHERE chapter_id = c.id AND en != '') AS begun, "
                    "EXISTS (SELECT 1 FROM line WHERE chapter_id = c.id AND en = '' AND is_japanese(ja)) AS missing FROM chapter c ORDER BY position").fetchall():
                left = c["missing"] and not (c["begun"] and finished(db, c["id"]))
                if c["begun"] or left:
                    chapters[c["book_id"]].append({"id": c["id"], "position": c["position"], "begun": bool(c["begun"]), "done": not left})
        return all_books

    def post_marked(self, body):
        """What was copied from a web page, as text with its furigana."""
        return {"text": books.from_page(text_field(body, "page"))}

    def post_preview(self, body):
        """How a new text will be read, before it is added."""
        title, chapters = read_new_text(body)
        lines = [line for _, lines in chapters for line in lines]
        first = next((n for n, line in enumerate(lines) if "《" in line), 0)
        first = first if first > 4 else 0  # the beginning, unless the first furigana comes later
        return {"title": title, "chapters": [{"title": name, "lines": len(own), "first": own[0] if own else ""} for name, own in chapters], "readings": sum(line.count("《") for line in lines), "start": lines[first:first + 5]}

    def post_books(self, body):
        title, chapters = read_new_text(body)
        with database() as db:
            book_id = db.execute("INSERT INTO book (title) VALUES (?)", (text_field(body, "title") or title or "Untitled",)).lastrowid
            add_chapters(db, book_id, chapters)
        return {"id": book_id}

    def get_book(self, book_id, body):
        with database() as db:
            book = dict(one(db, "SELECT id, title, notes, reader FROM book WHERE id = ?", book_id))
            entries = load_entries(db, book_id, "any") + [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ? AND status = 'rejected'", (book_id,))]
            open_ones = [dict(r) for r in db.execute("SELECT * FROM suggestion WHERE book_id = ? AND status = 'open'", (book_id,))]
            chapters = [dict(r) for r in db.execute(
                "SELECT c.id, c.position, c.title, c.title_en, COALESCE(SUM(is_japanese(l.ja)), 0) AS lines, COALESCE(SUM(is_japanese(l.ja) AND l.en != ''), 0) AS translated "
                "FROM chapter c LEFT JOIN line l ON l.chapter_id = c.id WHERE c.book_id = ? GROUP BY c.id ORDER BY c.position", (book_id,))]
            for c in chapters:
                c["done"] = c["translated"] == c["lines"] or bool(c["translated"]) and finished(db, c["id"])  # without Japanese, nothing is left to do
            texts = {r["position"]: plain(r["ja"] or "") for r in db.execute(
                "SELECT c.position, GROUP_CONCAT(l.ja, char(10)) AS ja FROM chapter c JOIN line l ON l.chapter_id = c.id WHERE c.book_id = ? GROUP BY c.id", (book_id,))}
        with research.store(DATA) as db:
            doubts = db.execute("SELECT about, MAX(id) AS id FROM note WHERE book = ? AND status = 'doubtful' AND kind != 'event' GROUP BY about", (book_id,)).fetchall()
        doubtful = {r["about"]: r["id"] for r in doubts}
        known = {ja for e in entries for ja in self._names(e)}
        decisions = [{"names": list(self._names(e).items())} for e in entries if e["status"] != "rejected"]
        for e in entries:
            names = self._names(e)
            e["names"] = [{"ja": ja, "en": en or e["en"]} for ja, en in names.items()]
            e["main"] = e["main"] if e["main"] in names else e["ja"]
            e["chapters"] = [n for n, text in texts.items() if any(ja in text for ja in names)]
            e["choices"] = json.loads(e["choices"] or "[]")
            e["readings"] = [r[5:-12] for r in [e["note"]] if r.startswith("Read ") and r.endswith(" in the book")]
            e["news"] = any(s["ja"] in names and (s["kind"] != "link" or s["value"] in known) for s in open_ones) or any(doubtful.get(ja, 0) > e["seen"] for ja in names)
            e["about"] = next((t for t in (e["who"], *(f["text"] for f in e.get("facts", ()))) if t), "")
            e["about"] = research.in_english(e["about"], decisions) if JAPANESE.search(e["about"]) else e["about"]
            for key in ("facts", "aliases", "quote", "sorted", "seen", "book_id"):
                e.pop(key, None)
        # What follows from a correction about something that isn't in the list yet.
        loose = [s for s in open_ones if s["ja"] not in known and s["kind"] == "spelling"]
        return {**book, "chapters": chapters, "entries": entries, "loose": loose}

    def post_book(self, book_id, body):
        with database() as db:
            one(db, "SELECT id FROM book WHERE id = ?", book_id)
            if "notes" in body:
                db.execute("UPDATE book SET notes = ? WHERE id = ?", (text_field(body, "notes"), book_id))
            if text_field(body, "title"):
                db.execute("UPDATE book SET title = ? WHERE id = ?", (text_field(body, "title"), book_id))

    def delete_book(self, book_id, body):
        self._idle()
        with database() as db:
            db.execute("DELETE FROM book WHERE id = ?", (book_id,))
        research.forget_book(DATA, book_id)

    def post_book_copy(self, book_id, body):
        """The same book from the beginning: without English and research. The user's names, notes and rejections come along."""
        with database() as db:
            book = one(db, "SELECT * FROM book WHERE id = ?", book_id)
            new = db.execute("INSERT INTO book (title, notes, reader) VALUES (?,?,?)", (book["title"] + " (copy)", book["notes"], book["reader"])).lastrowid
            for c in db.execute("SELECT * FROM chapter WHERE book_id = ? ORDER BY position", (book_id,)).fetchall():
                chapter = db.execute("INSERT INTO chapter (book_id, position, title) VALUES (?,?,?)", (new, c["position"], c["title"])).lastrowid
                db.execute("INSERT INTO line (chapter_id, position, ja, original) SELECT ?, position, ja, original FROM line WHERE chapter_id = ? ORDER BY position", (chapter, c["id"]))
            copies = {}
            for e in db.execute("SELECT * FROM entry WHERE book_id = ? AND status != 'proposed'", (book_id,)).fetchall():
                # Without a quote they count as the user's own, so that a reset of the names leaves them alone.
                kept = {k: e[k] for k in ("ja", "en", "kind", "gender", "note", "status", "from_chapter", "found_chapter", "aliases", "main", "who", "type", "guess", "choices", "fixed")}
                entry = db.execute(f"INSERT INTO entry (book_id, {', '.join(kept)}) VALUES (?{',?' * len(kept)})", (new, *kept.values())).lastrowid
                copies[e["id"]] = entry
                db.execute("INSERT INTO fact (entry_id, text, quote, from_chapter, until_chapter, gemma, status) SELECT ?, text, quote, from_chapter, until_chapter, gemma, 'approved' "
                           "FROM fact WHERE entry_id = ? AND other IS NULL", (entry, e["id"]))
            for r in db.execute("SELECT r.* FROM relation r JOIN entry e ON e.id = r.entry_id WHERE e.book_id = ?", (book_id,)).fetchall():
                if r["entry_id"] in copies and r["other_id"] in copies:
                    db.execute("INSERT INTO relation (entry_id, other_id, text, from_chapter) VALUES (?,?,?,?)", (copies[r["entry_id"]], copies[r["other_id"]], r["text"], r["from_chapter"]))
        return {"id": new}

    def post_book_chapters(self, book_id, body):
        """after: the chapter before the new ones, otherwise the last. titles: what they are to be called, if not as in the text."""
        _, chapters = read_new_text(body)
        if "titles" in body:
            titles = body["titles"]
            if not isinstance(titles, list) or len(titles) != len(chapters) or not all(isinstance(t, str) for t in titles):
                raise Problem("The titles don't fit the text.")
            chapters = [(" ".join(t.split()), lines) for t, (_, lines) in zip(titles, chapters)]
        with database() as db:
            one(db, "SELECT id FROM book WHERE id = ?", book_id)
            there = [dict(r) for r in db.execute("SELECT id, position FROM chapter WHERE book_id = ? ORDER BY position", (book_id,))]
        at = next((n for n, c in enumerate(there, 1) if c["id"] == body["after"]), None) if body.get("after") else len(there)
        if at is None:
            raise Problem("That chapter no longer exists. Reload the page.")
        before, behind = there[at - 1]["position"] if at else 0, there[at:]
        if not behind:
            with database() as db:
                research.new_chapters(DATA, book_id, add_chapters(db, book_id, chapters, before))
        else:
            self._idle()
            text, by = research.copy_text(DATA, book_id), max(0, before + len(chapters) + 1 - behind[0]["position"])
            with database() as db:
                number = move_chapters(db, book_id, behind[0]["position"], by)
                added = add_chapters(db, book_id, chapters, before)
                research.new_chapters(DATA, book_id, added)
                new_text = [{"chapter_id": c, "chapter": p, "line": n, "ja": plain(ja)} for p, (c, (_, lines)) in enumerate(zip(added, chapters), before + 1) for n, ja in enumerate(lines, 1)]
                move_undone(db, book_id, research.insert_chapters(DATA, book_id, text, new_text, number))
        self.worker.changed()

    def _idle(self):
        if self.worker.doing():
            raise Problem("Something is still running. Wait for it, or stop it first.")

    # ---------- a chapter ----------

    def get_chapter(self, chapter_id, body):
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
            lines, told = chapter_lines(db, chapter_id), told_of(db, chapter_id)
            undo = [r["what"] for r in db.execute("SELECT what FROM undo WHERE chapter_id = ?", (chapter_id,))]
            names = {ja for r in db.execute("SELECT * FROM entry WHERE book_id = ?", (book["id"],)) for ja in self._names(r)}
        text = research.copy_text(DATA, book["id"])
        plan = research.plan_of(DATA, book["id"], research.decisions_of(DATA, book["id"]), book["notes"].strip(), chapter_id)
        for l in lines:
            l["japanese"] = bool(JAPANESE.search(l["ja"]))
        return {"id": chapter_id, "book_id": book["id"], "position": chapter["position"], "title": chapter["title"], "title_en": chapter["title_en"], "undo": undo,
                "lines": lines, "scenes": scenes_of_chapter(chapter, book, text, lines, told, plan), "named": research.names_listed(DATA, book["id"], chapter_id),
                "begun": research.names_begun(DATA, book["id"], chapter_id), "not_names": [ja for ja in research.not_names(DATA, book["id"], chapter_id) if ja not in names]}

    def get_chapter_names(self, chapter_id, body):
        """How the names of this chapter were found."""
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
        return {"log": research.names_trail(DATA, book["id"], chapter_id)}

    def get_chapter_trail(self, chapter_id, first, body):
        """What was done for the scene that begins with this line."""
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
        part = next((p for p in research.plan_of(DATA, book["id"], research.decisions_of(DATA, book["id"]), book["notes"].strip(), chapter_id) if p["first"] == first), None)
        if not part:
            return {"log": [], "lines": [], "told": []}
        with database() as db:
            told = [json.loads(r["told"]) for r in db.execute("SELECT told FROM scene WHERE chapter_id = ? AND first BETWEEN ? AND ? ORDER BY first", (chapter_id, part["first"], part["last"])) if r["told"]]
        now = self.worker.scene if self.worker.current else None
        if now and (now["chapter"], now["first"], now["phase"]) == (chapter_id, first, "translate"):
            told = part["pieces"]  # what PLaMo is being told, not what it was told the last time
        sent = list(dict.fromkeys(line for t in told for line in [*t["context"].split("\n"), *t.get("found", [])] if line))
        terms = [list(t) for t in dict.fromkeys(tuple(t) for piece in told for t in piece["terms"])]
        return {"log": part["log"], "problem": part["problem"], "people": people.looked_at(DATA, book["id"], chapter_id, part["first"], part["last"]), "sent": sent, "terms": terms,
                "before": lines_before(chapter, first) if told else [], "looked": research.looked_for_points(DATA, book["id"], part["start"]),
                "lines": [{k: l[k] for k in ("text", "about", "quote", "status", "why", "basis", "place")} for l in part["lines"]]}

    def post_chapter_find(self, chapter_id, body):
        reader = body.get("reader")
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
            if reader in ("Gemma", "Qwen"):
                db.execute("UPDATE book SET reader = ? WHERE id = ?", (reader, book["id"]))
        if research.names_listed(DATA, book["id"], chapter_id):
            raise Problem("The names of this chapter are found. Reset them to look again.")
        self.worker.add("names", find_names, chapter_id, reader if reader in ("Gemma", "Qwen") else book["reader"], chapter=chapter_id)

    def post_chapter_translate(self, chapter_id, body):
        """reach: scene or chapter. first: do the scene that begins with this line again."""
        with database() as db:
            one(db, "SELECT id FROM chapter WHERE id = ?", chapter_id)
        self.worker.add("translate", translate, chapter_id, "chapter" if body.get("reach") == "chapter" else "scene", number(body, "first", None), chapter=chapter_id)

    def post_chapter_research(self, chapter_id, body):
        """first: the first line of the scene. note: what the user wants to know, or nothing."""
        with database() as db:
            one(db, "SELECT id FROM chapter WHERE id = ?", chapter_id)
        first = number(body, "first", 0)
        self.worker.result = None
        self.worker.add("research", research_scene, chapter_id, first, text_field(body, "note"), chapter=chapter_id, first=first)

    def post_chapter_reset(self, chapter_id, body):
        """Take back what Find names or Translate did in this chapter. It can be undone."""
        what = body.get("what")
        if what not in ("names", "translation"):
            raise Problem("There is nothing like that to reset.")
        if self.worker.doing():
            raise Problem("Stop what is running first.")
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
            if what == "names":
                rows = self._found_names(db, chapter)
                names = {ja for r in rows for ja in self._names(r)}
                # Also those that were answered. Otherwise the same link isn't suggested when the names are found again.
                links = [dict(r) for r in db.execute("SELECT * FROM suggestion WHERE book_id = ? AND kind = 'link'", (book["id"],)) if {r["ja"], r["value"]} & names]
                own = {r["id"] for r in rows}
                relations = [{k: r[k] for k in ("ja", "other", "text", "from_chapter")} for r in db.execute(
                    "SELECT r.*, e.ja, o.ja AS other FROM relation r JOIN entry e ON e.id = r.entry_id JOIN entry o ON o.id = r.other_id WHERE e.book_id = ?", (book["id"],))
                    if {r["entry_id"], r["other_id"]} & own]
                for r in rows:
                    db.execute("DELETE FROM entry WHERE id = ?", (r["id"],))
                for l in links:
                    db.execute("DELETE FROM suggestion WHERE id = ?", (l["id"],))
                data = {"names": rows, "links": links, "relations": relations}
            else:
                lines = [dict(r) for r in db.execute("SELECT id, en, person FROM line WHERE chapter_id = ? AND edited = 0 AND en != ''", (chapter_id,))]
                data = {"lines": lines, "scenes": [dict(r) for r in db.execute("SELECT first, last, told FROM scene WHERE chapter_id = ?", (chapter_id,))]}
                db.execute("UPDATE line SET en = '', person = '', suggestion = '', problem = '', reason = '' WHERE chapter_id = ? AND edited = 0", (chapter_id,))
                db.execute("DELETE FROM scene WHERE chapter_id = ?", (chapter_id,))
        if what == "names":
            data.update(research.take_names(DATA, book["id"], chapter_id))
        else:
            data["research"] = research.take_research(DATA, book["id"], research.copy_text(DATA, book["id"]), chapter_id)
        with database() as db:
            keep_undo(db, chapter_id, what, data)
        self.worker.changed()

    def post_chapter_undo(self, chapter_id, body):
        what = body.get("what")
        if self.worker.doing():
            raise Problem("Stop what is running first.")
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
            data = json.loads(one(db, "SELECT data FROM undo WHERE chapter_id = ? AND what = ?", chapter_id, what)["data"])
            if what == "names":
                for r in self._found_names(db, chapter):
                    db.execute("DELETE FROM entry WHERE id = ?", (r["id"],))
                for r in data["names"]:
                    values = {k: v for k, v in r.items() if k not in ("id", "facts")}
                    entry = db.execute(f"INSERT OR IGNORE INTO entry ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
                    for f in r["facts"] if entry.rowcount else []:
                        db.execute(f"INSERT INTO fact (entry_id, {', '.join(f)}) VALUES (?{',?' * len(f)})", (entry.lastrowid, *f.values()))
                for r in data.get("relations", ()):
                    db.execute("INSERT OR IGNORE INTO relation (entry_id, other_id, text, from_chapter) SELECT e.id, o.id, ?, ? FROM entry e JOIN entry o ON o.book_id = e.book_id "
                               "WHERE e.book_id = ? AND e.ja = ? AND o.ja = ?", (r["text"], r["from_chapter"], book["id"], r["ja"], r["other"]))
                for l in data["links"]:
                    db.execute("DELETE FROM suggestion WHERE book_id = ? AND kind = 'link' AND ja = ? AND value = ?", (l["book_id"], l["ja"], l["value"]))
                    values = {k: v for k, v in l.items() if k != "id"}
                    db.execute(f"INSERT OR IGNORE INTO suggestion ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))
            else:
                for l in data["lines"]:
                    db.execute("UPDATE line SET en = ?, person = ? WHERE id = ? AND edited = 0", (l["en"], l.get("person", ""), l["id"]))
                db.execute("DELETE FROM scene WHERE chapter_id = ?", (chapter_id,))
                db.executemany("INSERT INTO scene (chapter_id, first, last, told) VALUES (?,?,?,?)", [(chapter_id, s["first"], s["last"], s["told"]) for s in data["scenes"]])
            db.execute("DELETE FROM undo WHERE chapter_id = ? AND what = ?", (chapter_id, what))
        if what == "names":
            research.put_names(DATA, book["id"], chapter_id, data)
        else:
            research.put_research(DATA, book["id"], research.copy_text(DATA, book["id"]), chapter_id, data["research"])
        self.worker.changed()

    def _found_names(self, db, chapter):
        """The names that Find names brought in this chapter, with the user's notes. Names the user added have no quote."""
        rows = [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ? AND found_chapter = ? AND quote != ''", (chapter["book_id"], chapter["position"]))]
        for r in rows:
            r["facts"] = [dict(f) for f in db.execute("SELECT text, quote, found_chapter, from_chapter, until_chapter, gemma, status FROM fact WHERE entry_id = ? AND other IS NULL", (r["id"],))]
        return rows

    def post_chapter(self, chapter_id, body):
        """The titles. An empty English one is written by PLaMo the next time it translates in the chapter."""
        with database() as db:
            one(db, "SELECT id FROM chapter WHERE id = ?", chapter_id)
            if "title" in body:
                db.execute("UPDATE chapter SET title = ? WHERE id = ?", (text_field(body, "title"), chapter_id))
            if "title_en" in body:
                db.execute("UPDATE chapter SET title_en = ? WHERE id = ?", (text_field(body, "title_en"), chapter_id))
        self.worker.changed()

    def delete_chapter(self, chapter_id, body):
        """Only what belongs to the chapter goes. The names it brought stay in the book."""
        self._idle()
        with database() as db:
            chapter, book = chapter_and_book(db, chapter_id)
            db.execute("DELETE FROM chapter WHERE id = ?", (chapter_id,))
            # Without a quote they count as the user's own. A new chapter with this number must not take them along when its names are reset.
            db.execute("UPDATE entry SET quote = '' WHERE book_id = ? AND found_chapter = ?", (book["id"], chapter["position"]))
            move_undone(db, book["id"], research.remove_chapter(DATA, book["id"], chapter_id))
        self.worker.changed()

    # ---------- a line ----------

    def post_line(self, line_id, body):
        """en: the user's English, or nothing to go back to PLaMo's. ja: the corrected Japanese."""
        with database() as db:
            line, book = line_and_book(db, line_id)
            busy = self.worker.scene if self.worker.doing("translate") or self.worker.doing("research") else None
            if "ja" in body:
                ja = books.one_form(text_field(body, "ja").replace("\n", "")) or line["original"] or line["ja"]
                if ja != line["ja"]:
                    if busy and busy["chapter"] == line["chapter_id"]:
                        raise Problem("This chapter is being translated. Stop it before you change the Japanese.")
                    original = line["original"] or line["ja"]
                    db.execute("UPDATE line SET ja = ?, original = ? WHERE id = ?", (ja, "" if ja == original else original, line_id))
            if "en" in body:
                english = " ".join(text_field(body, "en").split())
                if english != line["en"]:
                    if english:
                        db.execute("UPDATE line SET en = ?, edited = 1, learned = 0, before = CASE WHEN edited THEN before ELSE en END, "
                                   "comment = CASE WHEN suggestion != '' THEN problem ELSE '' END WHERE id = ?", (english, line_id))
                    elif line["edited"]:
                        db.execute("UPDATE line SET en = before, edited = 0, learned = 0, comment = '' WHERE id = ?", (line_id,))
            db.execute("UPDATE line SET suggestion = '', problem = '', reason = '' WHERE id = ?", (line_id,))
        research.copy_text(DATA, book["id"])

    def post_line_person(self, line_id, body):
        """The corrected he or she was right before: back to what PLaMo wrote."""
        with database() as db:
            line, book = line_and_book(db, line_id)
            if not line["person"] or line["edited"]:
                raise Problem("There is nothing to take back in that line.")
            db.execute("UPDATE line SET en = person, person = '' WHERE id = ?", (line_id,))
        research.save_version(DATA, book["id"], line["chapter_id"], "researched", {line["position"]: line["person"]})

    def post_line_suggest(self, line_id, body):
        with database() as db:
            line, _ = line_and_book(db, line_id)
        self.worker.add("suggest", suggest_line, line_id, text_field(body, "note"), chapter=line["chapter_id"], line=line_id)

    def post_line_learn(self, line_id, body):
        with database() as db:
            line, _ = line_and_book(db, line_id)
        if not line["edited"]:
            raise Problem("Correct the line first.")
        self.worker.result = None
        self.worker.add("learn", learn_line, line_id, chapter=line["chapter_id"], line=line_id)

    # ---------- names ----------

    @staticmethod
    def _names(entry):
        return dict([(entry["ja"], entry["en"]), *((ja, en or entry["en"]) for ja, en in pairs(entry["aliases"]) if ja != entry["ja"])])

    @staticmethod
    def _aliases(entry, names):
        return json.dumps([[ja, en] for ja, en in names.items() if ja != entry["ja"]], ensure_ascii=False)

    @staticmethod
    def _accept(db, entry_id, **change):
        """The user accepts a name, with what they changed about it. Every way to accept one comes through here: it isn't New any
        more, and its reading isn't a guess any more."""
        change = {"status": "approved", "guess": 0, **change}
        db.execute(f"UPDATE entry SET {', '.join(f'{k} = ?' for k in change)} WHERE id = ?", (*change.values(), entry_id))

    def post_book_entries(self, book_id, body):
        ja, en = text_field(body, "ja", True), text_field(body, "en", True)
        with database() as db:
            one(db, "SELECT id FROM book WHERE id = ?", book_id)
            entries = [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ?", (book_id,))]
            entry = next((e for e in entries if ja in self._names(e)), None)
            if not entry:
                return {"id": db.execute("INSERT INTO entry (book_id, ja, en, kind, status) VALUES (?,?,?,'character','approved')", (book_id, ja, en)).lastrowid}
        if entry["status"] == "rejected":  # it comes back, with the English typed now
            self.post_entry(entry["id"], {"name": ja, "en": en})
        return {"id": entry["id"], "known": entry["status"] != "rejected"}

    def post_entry(self, entry_id, body):
        """Change what is given. Anything the user changes about a suggested name also means that they accept it. Japanese that belongs to
        another card isn't changed: taken is that card, and the page asks whether they are the same."""
        if "ja" in body and (taken := self._rewrite(entry_id, text_field(body, "name", True), text_field(body, "ja", True))):
            return {"taken": taken}
        if "ja" in body:
            body = {**body, "name": body["ja"]}
            if "en" not in body:
                body.pop("name")
        with database() as db:
            old = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
            names, change, renamed = self._names(old), {}, []
            if "status" in body:
                if body["status"] not in ("approved", "rejected"):
                    raise Problem("That name has a value the app doesn't know.")
                change["status"] = body["status"]
            if "kind" in body:
                if body["kind"] not in KINDS:
                    raise Problem("That name has a value the app doesn't know.")
                change.update(kind=body["kind"], type="", fixed=int(body["kind"] not in ("slang", "term")))
            if "gender" in body:
                if body["gender"] not in ("female", "male", "unknown"):
                    raise Problem("That name has a value the app doesn't know.")
                change["gender"] = body["gender"]
            if "who" in body:
                change["who"] = text_field(body, "who")
            if "from_chapter" in body:
                change["from_chapter"] = number(body, "from_chapter", 1)
            if "fixed" in body:
                change["fixed"] = int(bool(body["fixed"]))
            if body.get("main") in names:
                change["main"] = body["main"]
            if "name" in body:  # the English of one of the names
                ja, en = text_field(body, "name", True), text_field(body, "en", True)
                if ja not in names:
                    raise Problem("That name is no longer there.")
                renamed = [names[ja], en] if names[ja] and names[ja] != en else []
                names[ja] = en
                change["en"] = names[old["ja"]]
                change["aliases"] = self._aliases(old, names)
            self._accept(db, entry_id, **change)
            if renamed:
                self._respell(db, old["book_id"], ja, *renamed)
                self._follow(db, old["book_id"], ja, *renamed)
        if renamed:
            research.rename(DATA, old["book_id"], *renamed)
        self.worker.changed()

    def _rewrite(self, entry_id, old, new):
        """The Japanese of a name was wrong. Everything that goes by it follows. Returns the card that has the new name already."""
        with database() as db:
            entry = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
            names, book_id = self._names(entry), entry["book_id"]
            if old not in names:
                raise Problem("That name is no longer there.")
            if old == new:
                return None
            for e in [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ?", (book_id,))]:
                if new in self._names(e):
                    if e["id"] == entry_id:
                        raise Problem(f"{new} is already on this card.")
                    if e["status"] != "rejected":
                        return e["id"]
                    self._without(db, e, {new})  # it was rejected, and now they want it after all
            longer = [ja for e in load_entries(db, book_id, "any") for ja in self._names(e) if old in ja and ja != old]
            parts = re.compile("(" + "|".join(map(re.escape, sorted({*longer, *([new] if old in new else [])}, key=len, reverse=True))) + ")") if longer or old in new else None
            swap = lambda text: "".join(t if k % 2 else t.replace(old, new) for k, t in enumerate(parts.split(text) if parts else [text]))
            fresh = {new if ja == old else ja: en for ja, en in names.items()}
            changed = {**entry, "ja": new if entry["ja"] == old else entry["ja"]}
            self._accept(db, entry_id, ja=changed["ja"], aliases=self._aliases(changed, fresh), main=new if entry["main"] == old else entry["main"],
                         **({"choices": "", "note": ""} if entry["ja"] == old else {}))  # how the wrong one is read
            db.execute("UPDATE OR REPLACE suggestion SET ja = ? WHERE book_id = ? AND ja = ?", (new, book_id, old))
            db.execute("UPDATE OR REPLACE suggestion SET value = ? WHERE book_id = ? AND kind = 'link' AND value = ?", (new, book_id, old))
            for e in db.execute("SELECT id, who FROM entry WHERE book_id = ? AND who LIKE ?", (book_id, f"%{old}%")).fetchall():
                db.execute("UPDATE entry SET who = ? WHERE id = ?", (swap(e["who"]), e["id"]))
            for f in db.execute("SELECT f.id, f.text FROM fact f JOIN entry e ON e.id = f.entry_id WHERE e.book_id = ? AND f.text LIKE ?", (book_id, f"%{old}%")).fetchall():
                db.execute("UPDATE OR IGNORE fact SET text = ? WHERE id = ?", (swap(f["text"]), f["id"]))
            for j, data in joined_cards(db, book_id):
                other = data["other"]
                if old in self._names(other):
                    named = {new if ja == old else ja: en for ja, en in self._names(other).items()}
                    other.update(ja=new if other["ja"] == old else other["ja"], main=new if other["main"] == old else other["main"])
                    other["aliases"] = self._aliases(other, named)
                    db.execute("UPDATE joined SET data = ? WHERE id = ?", (json.dumps(data, ensure_ascii=False), j))
        research.rewrite(DATA, book_id, old, new, swap)
        self.worker.changed()
        return None

    def _without(self, db, entry, gone):
        """Takes names off a card. A card without a name goes. Otherwise it goes on under the next one."""
        names = {ja: en for ja, en in self._names(entry).items() if ja not in gone}
        if not names:
            db.execute("DELETE FROM entry WHERE id = ?", (entry["id"],))
            return
        ja = entry["ja"] if entry["ja"] in names else entry["main"] if entry["main"] in names else next(iter(names))
        db.execute("UPDATE entry SET ja = ?, en = ?, aliases = ?, main = ? WHERE id = ?", (
            ja, names[ja], self._aliases({"ja": ja}, names), entry["main"] if entry["main"] in names else "", entry["id"]))

    def _follow(self, db, book_id, ja, old, new):
        """Suggested names with this one in them are written the same way: 栗島彰 after 栗島. What the user accepted stays."""
        word = re.compile(r"(?<!\w)" + re.escape(old) + r"(?!\w)")
        for e in [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ? AND status = 'proposed'", (book_id,))]:
            names = self._names(e)
            fresh = {name: word.sub(lambda _: new, en) if ja in name and ja != name else en for name, en in names.items()}
            if fresh != names:
                choices = [[reading, word.sub(lambda _: new, en)] for reading, en in json.loads(e["choices"] or "[]")]
                db.execute("UPDATE entry SET en = ?, aliases = ?, choices = ? WHERE id = ?", (
                    fresh[e["ja"]], self._aliases(e, fresh), json.dumps(choices, ensure_ascii=False) if choices else "", e["id"]))
                for name, en in names.items():
                    if fresh[name] != en:
                        self._respell(db, book_id, name, en, fresh[name])

    def _respell(self, db, book_id, ja, old, new):
        """A new spelling, wherever the old one stands for this name: in lines with it, in notes, and in what PLaMo was told."""
        pattern = re.compile(r"(?<!\w)" + re.escape(old) + r"(?!\w)")
        fresh = lambda text: pattern.sub(lambda _: new, text)
        names = [name for e in load_entries(db, book_id, "any") for name in self._names(e)]
        named = lambda text: ja in occurring(names, plain(text))  # not when it is only a part of a longer name
        for l in db.execute("SELECT l.id, l.ja, l.en FROM line l JOIN chapter c ON c.id = l.chapter_id WHERE c.book_id = ? AND l.en LIKE ?", (book_id, f"%{old}%")).fetchall():
            if named(l["ja"]):
                db.execute("UPDATE line SET en = ? WHERE id = ?", (fresh(l["en"]), l["id"]))
        for f in db.execute("SELECT f.id, f.text FROM fact f JOIN entry e ON e.id = f.entry_id WHERE e.book_id = ?", (book_id,)).fetchall():
            db.execute("UPDATE OR IGNORE fact SET text = ? WHERE id = ?", (fresh(f["text"]), f["id"]))
        db.execute("UPDATE book SET notes = ? WHERE id = ?", (fresh(one(db, "SELECT notes FROM book WHERE id = ?", book_id)["notes"]), book_id))
        # Where the old spelling was used, the new one stands now, so the scene needs nothing more and isn't outdated.
        for r in db.execute("SELECT s.id, s.told, s.chapter_id, s.first, s.last FROM scene s JOIN chapter c ON c.id = s.chapter_id WHERE c.book_id = ? AND s.told LIKE ?", (book_id, f"%{old}%")).fetchall():
            lines = db.execute("SELECT ja, en FROM line WHERE chapter_id = ? AND position BETWEEN ? AND ?", (r["chapter_id"], r["first"], r["last"])).fetchall()
            if any(new in l["en"] for l in lines if named(l["ja"])):
                told = json.loads(r["told"])
                told = {**told, "context": fresh(told["context"]), "terms": [[t, new if t == ja else en] for t, en in told["terms"]]}
                db.execute("UPDATE scene SET told = ? WHERE id = ?", (json.dumps(told, ensure_ascii=False), r["id"]))

    def _join(self, db, entry_id, other_id):
        """Two entries are one person or thing. The first one keeps its main name. The other card is kept, to get it back."""
        entry = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
        other = dict(one(db, "SELECT * FROM entry WHERE id = ? AND book_id = ?", other_id, entry["book_id"]))
        if entry_id == other_id:
            raise Problem("Choose another name.")
        names = {**self._names(other), **self._names(entry)}
        known = entry if entry["gender"] != "unknown" and entry["status"] == "approved" or other["gender"] == "unknown" else other
        self._accept(db, entry_id, aliases=self._aliases(entry, names), gender=known["gender"], from_chapter=known["from_chapter"], main=entry["main"] or entry["ja"])
        rows = lambda sql, *values: [dict(r) for r in db.execute(sql, values).fetchall()]
        kept = {"was": {k: entry[k] for k in ("gender", "from_chapter", "main")}, "set": [known["gender"], known["from_chapter"]], "other": other, "facts": rows("SELECT * FROM fact WHERE entry_id = ?", other_id),
                "about": rows("SELECT id FROM fact WHERE other = ?", other_id), "relations": rows("SELECT * FROM relation WHERE ? IN (entry_id, other_id)", other_id), "links": [], "line": None}
        for f in kept["facts"]:  # a line that both have stays once
            f["mark"] = f["mark"] or secrets.token_hex(8)
            f["moved"] = db.execute("UPDATE OR IGNORE fact SET entry_id = ?, mark = ? WHERE id = ?", (entry_id, f["mark"], f["id"])).rowcount
        if other["who"] and entry["who"] != other["who"]:  # known from another chapter, so it stays a line of its own
            kept["line"] = secrets.token_hex(8)
            db.execute("INSERT OR IGNORE INTO fact (entry_id, text, from_chapter, gemma, mark) VALUES (?,?,?,1,?)", (entry_id, other["who"], other["found_chapter"], kept["line"]))
        db.execute("UPDATE fact SET other = ? WHERE other = ?", (entry_id, other_id))
        for r in kept["relations"]:
            sides = [entry_id if side == other_id else side for side in (r["entry_id"], r["other_id"])]
            r["moved"] = sides[0] != sides[1] and db.execute("UPDATE OR IGNORE relation SET entry_id = ?, other_id = ? WHERE id = ?", (*sides, r["id"])).rowcount
        db.execute("UPDATE joined SET entry_id = ? WHERE entry_id = ?", (entry_id, other_id))
        db.execute("DELETE FROM entry WHERE id = ?", (other_id,))
        for s in db.execute("SELECT * FROM suggestion WHERE book_id = ? AND kind = 'link' AND status = 'open'", (entry["book_id"],)).fetchall():
            if s["ja"] in names and s["value"] in names:
                db.execute("UPDATE suggestion SET status = 'accepted' WHERE id = ?", (s["id"],))
                kept["links"].append(s["id"])
        db.execute("INSERT INTO joined (entry_id, data) VALUES (?,?)", (entry_id, json.dumps(kept, ensure_ascii=False)))

    def post_entry_join(self, entry_id, body):
        with database() as db:
            self._join(db, entry_id, number(body, "other", 0))
        self.worker.changed()

    def post_entry_unjoin(self, entry_id, body):
        """The card that became a part of this one is itself again. What was changed since stays with the card it belongs to."""
        with database() as db:
            entry = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
            joined = one(db, "SELECT * FROM joined WHERE id = ? AND entry_id = ?", number(body, "id", 0), entry_id)
            kept, now = json.loads(joined["data"]), self._names(entry)
            other, was, old = kept["other"], kept["was"], kept["other"]["id"]
            back = {ja: now[ja] for ja in self._names(other) if ja in now}
            if not back or len(back) == len(now):
                raise Problem("That name is no longer there.")
            self._without(db, entry, set(back))
            # Only what the join itself changed goes back
            change = {k: was[k] for k in ("gender", "from_chapter")} if [entry["gender"], entry["from_chapter"]] == kept["set"] else {}
            if entry["main"] == entry["ja"] and not was["main"]:  # which is the same
                change["main"] = ""
            if change:
                db.execute(f"UPDATE entry SET {', '.join(f'{k} = ?' for k in change)} WHERE id = ?", (*change.values(), entry_id))
            ja = other["ja"] if other["ja"] in back else next(iter(back))
            other.update(ja=ja, en=back[ja], aliases=self._aliases({"ja": ja}, back), main=other["main"] if other["main"] in back else "")
            if db.execute("SELECT 1 FROM entry WHERE id = ?", (other["id"],)).fetchone():
                other.pop("id")
            new = db.execute(f"INSERT INTO entry ({', '.join(other)}) VALUES ({', '.join('?' * len(other))})", tuple(other.values())).lastrowid
            for f in kept["facts"]:
                if f["moved"]:
                    db.execute("UPDATE OR IGNORE fact SET entry_id = ? WHERE mark = ? AND entry_id = ?", (new, f["mark"], entry_id))
                elif db.execute("SELECT 1 FROM fact WHERE entry_id = ? AND text = ?", (entry_id, f["text"])).fetchone():
                    db.execute("INSERT OR IGNORE INTO fact (entry_id, text, quote, found_chapter, from_chapter, until_chapter, gemma, mark) VALUES (?,?,?,?,?,?,?,?)", (
                        new, *(f[k] for k in ("text", "quote", "found_chapter", "from_chapter", "until_chapter", "gemma", "mark"))))
            if kept["line"]:
                db.execute("DELETE FROM fact WHERE mark = ? AND entry_id = ? AND gemma = 1", (kept["line"], entry_id))
            db.executemany("UPDATE fact SET other = ? WHERE id = ?", [(new, f["id"]) for f in kept["about"]])
            for r in kept["relations"]:
                a, b = (new if side == old else side for side in (r["entry_id"], r["other_id"]))
                now_a, now_b = (entry_id if side == old else side for side in (r["entry_id"], r["other_id"]))
                there = db.execute("SELECT id FROM relation WHERE entry_id = ? AND other_id = ? AND text = ?", (now_a, now_b, r["text"])).fetchone()
                if r["moved"] and there:
                    db.execute("UPDATE relation SET entry_id = ?, other_id = ? WHERE id = ?", (a, b, there["id"]))
                elif there or now_a == now_b:  # both had it, or it was between the two. Otherwise they removed it since
                    db.execute("INSERT OR IGNORE INTO relation (entry_id, other_id, text, from_chapter) VALUES (?,?,?,?)", (a, b, r["text"], r["from_chapter"]))
            for j, data in joined_cards(db, entry["book_id"]):  # what had become a part of it before
                if j != joined["id"] and set(self._names(data["other"])) <= set(back):
                    db.execute("UPDATE joined SET entry_id = ? WHERE id = ? AND entry_id = ?", (new, j, entry_id))
            db.executemany("UPDATE suggestion SET status = 'open' WHERE id = ? AND status = 'accepted'", [(i,) for i in kept["links"]])
            db.execute("DELETE FROM joined WHERE id = ?", (joined["id"],))
        self.worker.changed()
        return {"id": new}

    def post_entry_relation(self, entry_id, body):
        """Who somebody is to this one: other is entry's text, Kaoru is Kashiwagi's apprentice."""
        other = number(body, "other", 0)
        with database() as db:
            one(db, "SELECT o.id FROM entry e JOIN entry o ON o.book_id = e.book_id WHERE e.id = ? AND o.id = ? AND o.id != e.id", entry_id, other)
            db.execute("INSERT OR IGNORE INTO relation (entry_id, other_id, text, from_chapter) VALUES (?,?,?,?)", (other, entry_id, text_field(body, "text", True), number(body, "from_chapter", 1)))
        self.worker.changed()

    def delete_relation(self, relation_id, body):
        with database() as db:
            db.execute("DELETE FROM relation WHERE id = ?", (relation_id,))
        self.worker.changed()

    def post_entry_separate(self, entry_id, body):
        """A name of somebody else gets an entry of its own again."""
        name = text_field(body, "name", True)
        with database() as db:
            entry = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
            names = self._names(entry)
            if name not in names or len(names) < 2:
                raise Problem("That name is no longer there.")
            en = names.pop(name)
            if name == entry["ja"]:  # the entry goes on under its next name
                entry["ja"] = entry["main"] if entry["main"] in names else next(iter(names))
                db.execute("UPDATE entry SET ja = ?, en = ? WHERE id = ?", (entry["ja"], names[entry["ja"]], entry_id))
            db.execute("UPDATE entry SET aliases = ?, main = CASE WHEN main = ? THEN '' ELSE main END WHERE id = ?", (self._aliases(entry, names), name, entry_id))
            new = db.execute("INSERT INTO entry (book_id, ja, en, kind, status, found_chapter, quote) VALUES (?,?,?,?,'approved',?,?)", (
                entry["book_id"], name, en, entry["kind"], entry["found_chapter"], entry["quote"])).lastrowid
        self.worker.changed()
        return {"id": new}

    def get_entry_profile(self, entry_id, body):
        with database() as db:
            entry = dict(one(db, "SELECT * FROM entry WHERE id = ?", entry_id))
            entries = load_entries(db, entry["book_id"], "any")
            mine = self._names(entry)
            facts = [dict(r) for r in db.execute("SELECT id, text, quote, from_chapter, gemma FROM fact WHERE entry_id = ? ORDER BY found_chapter > 0, from_chapter, id", (entry_id,))]
            knows = [{"id": r["id"], "to": r["other_id"] if r["entry_id"] == entry_id else r["entry_id"], "mine": r["entry_id"] == entry_id, "text": r["text"], "from_chapter": r["from_chapter"]}
                     for r in db.execute("SELECT * FROM relation WHERE ? IN (entry_id, other_id) ORDER BY id", (entry_id,))]
            joined = [{"id": r["id"], "names": [ja for ja in self._names(json.loads(r["data"])["other"]) if ja in mine]} for r in db.execute("SELECT * FROM joined WHERE entry_id = ? ORDER BY id", (entry_id,))]
            open_ones = [dict(r) for r in db.execute("SELECT * FROM suggestion WHERE book_id = ? AND status = 'open'", (entry["book_id"],))]
        owner = {ja: e for e in entries for ja in self._names(e)}
        spelled = sorted(((ja, en) for e in entries for ja, en in self._names(e).items()), key=lambda p: -len(p[0]))

        def english(text):
            for ja, en in spelled:
                text = text.replace(ja, en)
            return text
        notes = research.about(DATA, entry["book_id"], list(mine))
        if notes:
            with database() as db:
                db.execute("UPDATE entry SET seen = MAX(seen, ?) WHERE id = ?", (max(n["id"] for n in notes), entry_id))
        kept = {(f["quote"], f["text"]) for f in facts}
        relations, findings, questions = [], [], []
        for n in notes:
            item = {"id": n["id"], "text": english(n["says"]), "quote": n["quote"], "chapter": n["chapter"], "checked": n["status"] == "supported",
                    "whose": "" if n["whose"].lower() in ("", "narration") else english(n["whose"])}
            if (item["quote"], item["text"]) in kept or n["kind"] == "same person":
                continue
            to = owner.get(n["other"])
            if n["about"] not in mine:  # what a relation says is true for both
                if (of := owner.get(n["about"])) and of["id"] != entry_id and n["status"] in ("supported", "doubtful"):
                    relations.append({**item, "to": of["id"]})
                continue
            if n["status"] in ("unknown", "answered"):
                questions.append({**item, "answer": n["reason"] if n["status"] == "answered" else ""})
            elif n["kind"] in ("relationship", "way of speaking") and to and to["id"] != entry_id:
                relations.append({**item, "to": to["id"]})
            else:
                findings.append(item)
        suggestions = []
        for s in open_ones:
            if s["kind"] == "link":
                to = owner.get(s["value"] if s["ja"] in mine else s["ja"]) if s["ja"] in mine or s["value"] in mine else None
                if to and to["id"] != entry_id:
                    suggestions.append({"id": s["id"], "kind": "link", "to": to["id"], "quote": s["reason"]})
            elif s["ja"] in mine:
                suggestions.append({"id": s["id"], "kind": s["kind"], "value": s["value"], "name": s["ja"], "quote": s["reason"], "chapter": s["chapter"]})
        return {"who": english(entry["who"]), "facts": [{**f, "text": english(f["text"])} if f["gemma"] else f for f in facts], "knows": knows, "joined": joined, "relations": relations, "findings": findings, "questions": questions, "suggestions": suggestions,
                "says": [{**s, "says": english(s["says"])} for s in research.says_about(DATA, entry["book_id"], list(mine))]}

    def delete_says(self, says_id, body):
        research.drop_says(DATA, says_id)
        self.worker.changed()

    def post_suggestion(self, suggestion_id, body):
        """Accept or refuse something that follows from a correction, or two names being one person."""
        with database() as db:
            s = dict(one(db, "SELECT * FROM suggestion WHERE id = ?", suggestion_id))
            entries = load_entries(db, s["book_id"], "any")
            find = lambda ja: next((e for e in entries if ja in self._names(e)), None)
            entry, renamed = find(s["ja"]), None
            if body.get("accept"):
                if s["kind"] == "link":
                    other = find(s["value"])
                    keep = number(body, "into", 0)
                    if entry and other and entry["id"] != other["id"]:
                        self._join(db, *((entry["id"], other["id"]) if keep == entry["id"] else (other["id"], entry["id"])))
                elif s["kind"] == "spelling" and not entry:
                    db.execute("INSERT INTO entry (book_id, ja, en, kind, status, fixed, found_chapter) VALUES (?,?,?,'term','approved',0,?) "
                               "ON CONFLICT (book_id, ja) DO UPDATE SET en = excluded.en, status = 'approved', guess = 0", (s["book_id"], s["ja"], s["value"], s["chapter"]))
                elif s["kind"] == "spelling":
                    names = self._names(entry)
                    renamed = (names[s["ja"]], s["value"])
                    names[s["ja"]] = s["value"]
                    self._accept(db, entry["id"], en=names[entry["ja"]], aliases=self._aliases(entry, names))
                    if renamed[0]:
                        self._respell(db, s["book_id"], s["ja"], *renamed)
                elif entry and s["kind"] == "gender":
                    self._accept(db, entry["id"], gender=s["value"], from_chapter=entry["from_chapter"] if entry["gender"] != "unknown" else s["chapter"])
                elif entry:
                    db.execute("INSERT OR IGNORE INTO fact (entry_id, text, from_chapter, status) VALUES (?,?,?,'approved')", (entry["id"], s["value"], s["chapter"]))
            db.execute("UPDATE suggestion SET status = ? WHERE id = ?", ("accepted" if body.get("accept") else "ignored", suggestion_id))
        if renamed and renamed[0]:
            research.rename(DATA, s["book_id"], *renamed)
        self.worker.changed()

    def post_note(self, note_id, body):
        """A finding is right: it becomes the user's own. Or it is wrong, and isn't used again."""
        if body.get("keep"):
            entry_id = number(body, "entry", 0)
            with database() as db:
                one(db, "SELECT id FROM entry WHERE id = ?", entry_id)
                db.execute("INSERT OR IGNORE INTO fact (entry_id, text, quote, from_chapter, status) VALUES (?,?,?,?,'approved')", (
                    entry_id, text_field(body, "text", True), text_field(body, "quote"), number(body, "chapter", 1)))
        else:
            research.reject_note(DATA, note_id)
        self.worker.changed()

    def post_entry_facts(self, entry_id, body):
        with database() as db:
            entry = one(db, "SELECT * FROM entry WHERE id = ?", entry_id)
            first = body.get("who")
            self._lines(db, entry_id, text_field(body, "text", True), number(body, "from_chapter", entry["found_chapter"] if first else 1), 0 if first else 1)
            self._accept(db, entry_id, **({"who": ""} if first else {}))
        self.worker.changed()

    @staticmethod
    def _lines(db, entry_id, text, chapter, found=1):
        """One line is one statement. found: 0 for what took the place of the line Gemma wrote, which stays the first."""
        for line in filter(None, map(str.strip, text.splitlines())):
            db.execute("INSERT INTO fact (entry_id, text, from_chapter, found_chapter) VALUES (?,?,?,?) ON CONFLICT (entry_id, text) DO UPDATE SET from_chapter = excluded.from_chapter, gemma = 0", (entry_id, line, chapter, found))

    def post_fact(self, fact_id, body):
        """A line about a name was corrected, or is known from another chapter. Then it is the user's own."""
        with database() as db:
            fact = one(db, "SELECT * FROM fact WHERE id = ?", fact_id)
            text, chapter = text_field(body, "text", True) if "text" in body else fact["text"], number(body, "from_chapter", fact["from_chapter"])
            first, *more = [line for line in map(str.strip, text.splitlines()) if line]
            db.execute("DELETE FROM fact WHERE entry_id = ? AND text = ? AND id != ?", (fact["entry_id"], first, fact_id))
            db.execute("UPDATE fact SET text = ?, from_chapter = ?, gemma = 0, quote = ? WHERE id = ?", (first, chapter, fact["quote"] if first == fact["text"] else "", fact_id))
            self._lines(db, fact["entry_id"], "\n".join(more), chapter)
        self.worker.changed()

    def delete_fact(self, fact_id, body):
        with database() as db:
            db.execute("DELETE FROM fact WHERE id = ?", (fact_id,))
        self.worker.changed()

    # ---------- the rest ----------

    def get_job(self, body):
        return {**self.worker.state(), "result": getattr(self.worker, "result", None)}

    def post_stop(self, body):
        self.worker.stop(body.get("what"))

    def export_japanese(self, book_id):
        """The Japanese alone, with the user's corrections, to add it again as a new book."""
        with database() as db:
            book = one(db, "SELECT * FROM book WHERE id = ?", book_id)
            chapters = [(c["position"], c["title"], [l["ja"] for l in chapter_lines(db, c["id"])]) for c in db.execute(
                "SELECT id, position, title FROM chapter WHERE book_id = ? ORDER BY position", (book_id,)).fetchall()]
        return book["title"] + " - Japanese", books.write_epub(book["title"] + " (new)", chapters, "ja")  # so the two can be told apart

    def export(self, book_id):
        with database() as db:
            book = one(db, "SELECT * FROM book WHERE id = ?", book_id)
            chapters, begun = [], False
            for c in db.execute("SELECT * FROM chapter WHERE book_id = ? ORDER BY position", (book_id,)).fetchall():
                rows = db.execute("SELECT ja, en FROM line WHERE chapter_id = ? ORDER BY position", (c["id"],)).fetchall()
                english = any(r["en"] for r in rows)
                begun = begun or english
                if english or not any(JAPANESE.search(r["ja"]) for r in rows):  # one without Japanese goes in as it is
                    lines = [r["en"] or (r["ja"] if not JAPANESE.search(r["ja"]) else "[not translated]") for r in rows]
                    chapters.append((c["position"], c["title_en"] or c["title"], lines))
        if not begun:
            raise Problem("Nothing has been translated yet.")
        return book["title"], books.write_epub(book["title"], chapters)


def at_home(address):
    """True for this computer and private networks, never for the internet."""
    try:
        return ipaddress.ip_address(address).is_private
    except ValueError:
        return False


def home_address():
    """This computer's address on the home network. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.168.255.255", 9))
            return probe.getsockname()[0]
        except OSError:
            return None


class Server(ThreadingHTTPServer):
    # On Windows, reusing the address would let two copies of the app share a port.
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


def make_handler(api):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *arguments):
            pass

        def reply(self, status, data, kind="application/json; charset=utf-8", extra=(), keep="no-store"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", keep)
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def page(self, name):
            """A file of the page. Only a name that is in its folder is ever opened."""
            folder, own = (PAGE / "assets", name[len("assets/"):]) if name.startswith("assets/") else (PAGE, name or "index.html")
            file = next((f for f in folder.glob("*") if f.name == own and f.is_file() and f.suffix in FILE_TYPES), None)
            if not file:
                return self.reply(404, {"error": "Not found."})
            # The names of the assets change with what is in them.
            self.reply(200, file.read_bytes(), FILE_TYPES[file.suffix], keep="max-age=31536000, immutable" if folder != PAGE else "no-store")

        def handle_request(self):
            method = self.command.lower()
            path = urlsplit(self.path).path
            # Home network only. Asking for a plain address in Host stops other
            # websites from reaching the app through the person's browser.
            host = urlsplit("//" + self.headers.get("Host", "")).hostname or ""
            if not at_home(self.client_address[0]) or not (host == "localhost" or at_home(host)):
                return self.reply(403, {"error": "Open the app by its home network address."})
            if method == "get" and not path.startswith("/api/"):
                return self.page(path[1:])
            try:
                body = {}
                if method != "get":
                    if self.headers.get_content_type() != "application/json":
                        return self.reply(415, {"error": "Send JSON."})
                    size = int(self.headers.get("Content-Length") or 0)
                    if size > LARGEST_UPLOAD:
                        raise Problem("That file is too large.")
                    body = json.loads(self.rfile.read(size) or b"{}")
                    if not isinstance(body, dict):
                        raise Problem("Send a JSON object.")
                if match := re.fullmatch(r"/api/book/(\d+)/(export|japanese)", path):
                    title, data = (api.export if match[2] == "export" else api.export_japanese)(int(match[1]))
                    name = re.sub(r'[\\/:*?"<>|\r\n]', " ", title).strip() or "book"
                    return self.reply(200, data, "application/epub+zip", [
                        ("Content-Disposition", f"attachment; filename=\"book.epub\"; filename*=UTF-8''{quote(name)}.epub")])
                if match := re.fullmatch(r"/api/(book|chapter|line|entry|fact|note|says|suggestion|relation)/(\d+)(?:/([a-z]+)(?:/(\d+))?)?", path):
                    name = f"{method}_{match[1]}" + (f"_{match[3]}" if match[3] else "")
                    arguments = (int(match[2]), *([int(match[4])] if match[4] else []), body)
                elif match := re.fullmatch(r"/api/(books|job|stop|marked|preview)", path):
                    name, arguments = f"{method}_{match[1]}", (body,)
                else:
                    return self.reply(404, {"error": "Not found."})
                action = getattr(api, name, None)
                if action is None:
                    return self.reply(404, {"error": "Not found."})
                self.reply(200, action(*arguments) or {"ok": True} if method != "get" else action(*arguments))
            except (Problem, books.ImportProblem) as error:
                self.reply(400, {"error": str(error)})
            except (ValueError, sqlite3.Error) as error:
                traceback.print_exc()
                self.reply(400, {"error": f"That didn't work: {error}"})

        do_GET = do_POST = do_DELETE = handle_request

    return Handler


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    prepare_database()
    engine = Engine(DATA)
    try:
        server = Server((HOST, PORT), make_handler(Api(Worker(engine))))
    except OSError:
        raise SystemExit(f"Port {PORT} is busy. The app may already be running: http://localhost:{PORT}")
    print("Novel translator is running.", flush=True)
    address = home_address() if HOST == "0.0.0.0" else None
    if address:
        print(f"On your home network:  http://{address}:{PORT}")
    print(f"On this computer:      http://localhost:{PORT}\nBooks are saved in {DATA}\nPress Ctrl+C to close it.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop_requested.set()
        if engine.server:
            engine.server.terminate()


if __name__ == "__main__":
    main()
