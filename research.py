"""What the app knows about a book: its scenes, its names, and what was found out. See docs/translation.md.

Gemma or Qwen lists the names of a chapter page by page, and the user corrects them. Qwen divides a chapter into scenes. If the
user asks for research on a scene, Gemma asks small questions, the app searches the earlier chapters, and only what a Japanese
line shows is used. Everything is kept in research.db and saved piece by piece, so a stopped job goes on where it was, together
with the trail: what the models were asked, shown and answered. Suggestions for the user go into library.db.
"""

import itertools
import json
import math
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from dictionary import MOST, Dictionary, hiragana
from grammar import Grammar
from engine import JAPANESE, EngineError, cut_scene, plain, with_readings, occurring
from knowledge import load_entries, pairs, sentence

STRETCH, OVERLAP = 6000, 1500   # Japanese characters Qwen reads at once to find scenes, and how much is read twice
NAMES_PART = 2500               # a page, when it looks for names
UNIT = 1600                     # of a scene that Gemma works on at once
BEFORE = 2500                   # Japanese shown before it
THINKING, SECONDS = 2500, 600   # tokens and time Gemma may think about a scene
CHECK_NOTES = 25                # notes checked at once

TABLES = """
CREATE TABLE IF NOT EXISTS text (book INTEGER, n INTEGER, chapter_id INTEGER, chapter INTEGER, line INTEGER, ja TEXT, PRIMARY KEY (book, n));
CREATE TABLE IF NOT EXISTS stretch (book INTEGER, first INTEGER, last INTEGER, starts TEXT, PRIMARY KEY (book, first, last));
CREATE TABLE IF NOT EXISTS part (book INTEGER, first INTEGER, last INTEGER, line TEXT, problem TEXT NOT NULL DEFAULT '', PRIMARY KEY (book, first, last));
CREATE TABLE IF NOT EXISTS note (id INTEGER PRIMARY KEY, book INTEGER, first INTEGER, last INTEGER, about TEXT, says TEXT, kind TEXT,
  whose TEXT, quote TEXT, n INTEGER, status TEXT, reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS brief (book INTEGER, chapter_id INTEGER, first INTEGER, last INTEGER, lines TEXT, log TEXT, used TEXT,
  problem TEXT NOT NULL DEFAULT '', PRIMARY KEY (book, chapter_id, first));
CREATE TABLE IF NOT EXISTS point (book INTEGER, first INTEGER, last INTEGER, line TEXT, PRIMARY KEY (book, first));
CREATE TABLE IF NOT EXISTS page (book INTEGER, chapter_id INTEGER, first INTEGER, last INTEGER, found TEXT, done INTEGER NOT NULL DEFAULT 0,
  sounds TEXT NOT NULL DEFAULT '{}', log TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (book, chapter_id, first, last));
CREATE TABLE IF NOT EXISTS listed (book INTEGER, chapter_id INTEGER, PRIMARY KEY (book, chapter_id));
CREATE TABLE IF NOT EXISTS edit (book INTEGER, chapter_id INTEGER, line INTEGER, en TEXT, PRIMARY KEY (book, chapter_id, line));
CREATE TABLE IF NOT EXISTS version (book INTEGER, chapter_id INTEGER, line INTEGER, researched TEXT NOT NULL DEFAULT '',
  plain TEXT NOT NULL DEFAULT '', PRIMARY KEY (book, chapter_id, line));
CREATE TABLE IF NOT EXISTS spent (book INTEGER, chapter_id INTEGER, what TEXT, seconds REAL, PRIMARY KEY (book, chapter_id, what));
CREATE TABLE IF NOT EXISTS trail (book INTEGER, chapter_id INTEGER, log TEXT, PRIMARY KEY (book, chapter_id));
CREATE TABLE IF NOT EXISTS people (book INTEGER, chapter_id INTEGER, first INTEGER, last INTEGER, teller TEXT, said TEXT, log TEXT, PRIMARY KEY (book, first));
CREATE TABLE IF NOT EXISTS says (id INTEGER PRIMARY KEY, book INTEGER, chapter_id INTEGER, line INTEGER, about TEXT, says TEXT);
CREATE INDEX IF NOT EXISTS note_book ON note (book, n);
CREATE INDEX IF NOT EXISTS says_book ON says (book, chapter_id);
"""
# part: one sentence about lines, from versions that researched every scene. point: what a scene leaves open, or nothing if that
# was looked at. brief: what was found out for a scene, and how. listed: chapters whose names were listed.
# page: how far that is, page by page: the names copied from it, and done once they are in the book. edit: the user's edits
# that were carried into the notes. trail: how the names of a chapter were found. note.status: supported (checked), doubtful,
# unknown (an open question), answered (one that a later scene answered), rejected (by the user). version: PLaMo's own English, to see what the user changed.
# people: a scene in which he and she were checked after it was translated: who tells it, the brief on it, and what was asked.
# says: what later pages add to the card of a name. The rest of the card is in the book: what it is, he or she, who it is.
# note.other: for the same person, the other name. note.everywhere: both are names, so it holds outside its scene too.
NEW_COLUMNS = {"note": {"other": "TEXT NOT NULL DEFAULT ''", "everywhere": "INTEGER NOT NULL DEFAULT 0"},
               # settled: what the user had decided about the people in it. stale: it relied on a note that turned out wrong
               # seconds: how long the research took, to judge how long the next scenes will take
               "brief": {"settled": "TEXT", "stale": "INTEGER NOT NULL DEFAULT 0", "seconds": "REAL NOT NULL DEFAULT 0"}}
prepared = set()


class Unreadable(EngineError):
    """The model's answer could not be read, even when asked again."""


@contextmanager
def store(data):
    db = sqlite3.connect(data / "research.db", timeout=30)
    db.row_factory = sqlite3.Row
    if data not in prepared:
        db.executescript(TABLES)
        for table, wanted in NEW_COLUMNS.items():
            have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
            for name in wanted.keys() - have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {wanted[name]}")
        db.commit()
        prepared.add(data)
    try:
        with db:
            yield db
    finally:
        db.close()


@contextmanager
def library(data):
    """The user's books, opened so that nothing can be written."""
    db = sqlite3.connect((data / "library.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


# ---------- text ----------

def show(lines):
    """The lines with their numbers. Where a chapter begins, it says so."""
    shown, chapter = [], None
    for l in lines:
        if chapter not in (None, l["chapter"]):
            shown.append("(a new chapter begins here)")
        chapter = l["chapter"]
        shown.append(f"{l['n']}: {l['ja']}")
    return "\n".join(shown)


def joined(lines):
    return "\n".join(l["ja"] for l in lines)


def simple(text):
    """For comparing quotes: no spaces, one form of each character. Returns the text and where each character was."""
    found, places = [], []
    for place, character in enumerate(text):
        for c in unicodedata.normalize("NFKC", character):
            if not c.isspace():
                found.append(c)
                places.append(place)
    return "".join(found), places


def find_quote(quote, lines):
    """The numbers of the lines where this quote starts. It may run on into the next line."""
    wanted = simple(plain(quote))[0].strip("…\"'「」『』")
    if len(wanted) < 2:
        return []
    whole, owner = "", []
    for l in lines:
        text = simple(l["ja"])[0]
        whole += text
        owner += [l["n"]] * len(text)
    found, at = [], whole.find(wanted)
    while at >= 0:
        found.append(owner[at])
        at = whole.find(wanted, at + 1)
    return found


def split(lines, characters):
    """Parts of at most about this many characters, cut between lines and not inside a conversation if possible."""
    parts = cut_scene([(l["n"], l["ja"]) for l in lines], characters, 10 ** 6)
    by_number = {l["n"]: l for l in lines}
    return [[by_number[n] for n, _ in part] for part in parts]


def just_before(text, first, characters=BEFORE):
    start = first
    while start > 0 and characters > 0:
        characters -= len(text[start - 1]["ja"])
        if characters < 0 and start < first:
            break
        start -= 1
    return text[start:first]


def load_text(db, book):
    return [dict(r) for r in db.execute("SELECT n, chapter_id, chapter, line, ja FROM text WHERE book = ? ORDER BY n", (book,))]


def copy_text(data, book):
    """Copy the Japanese of the whole book, and return it. When the user corrected a line, only the scene with it is marked."""
    with library(data) as db:
        rows = [(r["chapter_id"], r["chapter"], r["line"], plain(r["ja"])) for r in db.execute(
            "SELECT c.id AS chapter_id, c.position AS chapter, l.position AS line, l.ja FROM line l JOIN chapter c ON c.id = l.chapter_id "
            "WHERE c.book_id = ? ORDER BY c.position, l.position", (book,))]
    with store(data) as db:
        have = [tuple(r) for r in db.execute("SELECT chapter_id, chapter, line, ja FROM text WHERE book = ? ORDER BY n", (book,))]
        same = min(len(have), len(rows))
        if [h[:3] for h in have[:same]] != [r[:3] for r in rows[:same]]:  # the book itself is different now, so nothing noted about it holds
            forget(db, book)
            same = 0
        for n in range(same):
            if have[n][3] != rows[n][3]:
                correct_line(db, book, n, rows[n][3])
        db.executemany("INSERT OR IGNORE INTO text VALUES (?,?,?,?,?,?)", [(book, n, *row) for n, row in enumerate(rows) if n >= same])
        db.execute("DELETE FROM text WHERE book = ? AND n >= ?", (book, len(rows)))
        return load_text(db, book)


def correct_line(db, book, n, ja):
    """The user corrected the Japanese of a line. Notes whose proof is gone go too, and what was written with them is marked."""
    db.execute("UPDATE text SET ja = ? WHERE book = ? AND n = ?", (ja, book, n))
    db.execute("UPDATE brief SET stale = 1 WHERE book = ? AND first <= ? AND last >= ?", (book, n, n))
    db.execute("DELETE FROM point WHERE book = ? AND first <= ? AND last >= ?", (book, n, n))
    lines = [dict(r) for r in db.execute("SELECT n, ja FROM text WHERE book = ? AND n BETWEEN ? AND ? ORDER BY n", (book, n - 3, n + 3))]
    gone = {r["id"] for r in db.execute("SELECT id, quote FROM note WHERE book = ? AND n = ? AND status != 'rejected'", (book, n)) if not find_quote(r["quote"], lines)}
    db.executemany("DELETE FROM note WHERE id = ?", [(note,) for note in gone])
    mark_users(db, book, gone, n)


def mark_users(db, book, notes, after):
    """The briefs of later scenes that were written with these notes."""
    for b in db.execute("SELECT chapter_id, first, used FROM brief WHERE book = ? AND first > ?", (book, after)).fetchall():
        if notes & set(json.loads(b["used"]).get("notes", [])):
            db.execute("UPDATE brief SET stale = 1 WHERE book = ? AND chapter_id = ? AND first = ?", (book, b["chapter_id"], b["first"]))


OF_CHAPTER = ("listed", "page", "trail", "says", "version", "edit", "spent")  # kept by chapter. The rest goes by the numbers of the lines


def moved(table, row, new):
    """A row of research with the numbers its lines have now, or None if it was about lines that are gone. new: {old number: new number}"""
    if any(row[k] not in new for k in ("first", "last", "n") if k in row):
        return None
    row = {**row, **{k: new[row[k]] for k in ("first", "last", "n") if k in row}}
    if table == "brief":  # what an earlier line proved goes with that line
        lines = [l for l in json.loads(row["lines"]) if l["n"] is None or l["n"] in new]
        row["lines"] = json.dumps([{**l, "n": new.get(l["n"]), "from_line": new.get(l["from_line"], 0) if l["from_line"] else 0} for l in lines], ensure_ascii=False)
    return row


def renumber(db, book, text, now):
    """The lines of the book are different ones now, or have other numbers. What is known about those that stay goes with them, and so
    do the scenes that were found. Returns {old number of a line: new number}."""
    place = {(l["chapter_id"], l["line"]): n for n, l in enumerate(now)}
    new = {l["n"]: place[l["chapter_id"], l["line"]] for l in text if (l["chapter_id"], l["line"]) in place}
    runs = runs_of(db, book, text)
    for table in KEPT:
        rows = [moved(table, dict(r), new) for r in db.execute(f"SELECT * FROM {table} WHERE book = ?", (book,))]
        db.execute(f"DELETE FROM {table} WHERE book = ?", (book,))
        put_rows(db, table, filter(None, rows))
    db.execute("DELETE FROM text WHERE book = ?", (book,))
    put_rows(db, "text", ({**l, "book": book, "n": n} for n, l in enumerate(now)))
    # The scenes found so far, as if they had been read in one go. Read again in parts, they could be divided differently.
    db.execute("DELETE FROM stretch WHERE book = ?", (book,))
    for run in runs:
        left = [new[n] for n in range(run["first"], run["read"]) if n in new]
        starts = {new[n] for n in run["starts"] if n in new}
        cuts = [0, *(i for i in range(1, len(left)) if left[i] != left[i - 1] + 1), len(left)]  # a new chapter came in between
        for a, b in zip(cuts, cuts[1:]):
            if a < b:
                db.execute("INSERT INTO stretch VALUES (?,?,?,?)", (book, left[a], left[b - 1], json.dumps(sorted(n for n in starts if left[a] <= n <= left[b - 1]))))
    return new


def remove_chapter(data, book, chapter_id):
    """What belongs to a chapter goes. The lines after it move up."""
    text = copy_text(data, book)
    with store(data) as db:
        for table in OF_CHAPTER:
            db.execute(f"DELETE FROM {table} WHERE book = ? AND chapter_id = ?", (book, chapter_id))
        return renumber(db, book, text, [l for l in text if l["chapter_id"] != chapter_id])


def insert_chapters(data, book, text, new_text, number):
    """New chapters between those that are there. text: the book before, from copy_text. new_text: their lines, in the same form.
    number: how a chapter is numbered now, from how it was."""
    now = sorted([{**l, "chapter": number(l["chapter"])} for l in text] + new_text, key=lambda l: (l["chapter"], l["line"]))
    with store(data) as db:
        new = renumber(db, book, text, now)
        for b in db.execute("SELECT chapter_id, first, log FROM brief WHERE book = ?", (book,)).fetchall():
            log = json.loads(b["log"])
            for block in (block for step in log for block in step.get("blocks") or []):
                block["chapter"] = number(block["chapter"])
            db.execute("UPDATE brief SET log = ? WHERE book = ? AND chapter_id = ? AND first = ?", (json.dumps(log, ensure_ascii=False), book, b["chapter_id"], b["first"]))
    return new


def new_chapters(data, book, chapter_ids):
    """Nothing is known about a chapter that was just added. A deleted chapter may have left something behind,
    and its number is given again."""
    with store(data) as db:
        for chapter_id in chapter_ids:
            for table in OF_CHAPTER:
                db.execute(f"DELETE FROM {table} WHERE book = ? AND chapter_id = ?", (book, chapter_id))
        end = db.execute("SELECT COUNT(*) FROM text WHERE book = ?", (book,)).fetchone()[0]
        for table in (*KEPT, "stretch"):
            db.execute(f"DELETE FROM {table} WHERE book = ? AND last >= ?", (book, end))


def forget(db, book):
    """Everything about a book. The user's names and English are not touched."""
    for table in ("text", "stretch", "part", "note", "brief", "listed", "page", "edit", "version", "spent", "trail", "point", "says", "people"):
        db.execute(f"DELETE FROM {table} WHERE book = ?", (book,))


# ---------- asking a model ----------

def fits(value, schema):
    if "enum" in schema:
        return value in schema["enum"]
    kind = schema["type"]
    if kind == "object":
        return isinstance(value, dict) and all(k in value and fits(value[k], s) for k, s in schema["properties"].items())
    if kind == "array":
        return isinstance(value, list) and all(fits(v, schema["items"]) for v in value)
    return isinstance(value, str) if kind == "string" else isinstance(value, bool) if kind == "boolean" \
        else isinstance(value, int) and not isinstance(value, bool)


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
one_of = lambda *values: {"enum": list(values)}
list_of = lambda items, most: {"type": "array", "maxItems": most, "items": items}


def thing(**fields):
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def ask(engine, model, prompt, schema, tokens, say, think=None, thought=""):
    """Ask for JSON of this form. With think, a log, the model first reasons for a while. If its answer is missing or doesn't
    have the form, it is asked for it again, with what it had thought. thought: what it thought about the same thing before."""
    with engine.lock:
        engine.load(model, say)
        if think is not None:
            text, thought, cut = engine.think(prompt + "\n\nAnswer with the JSON only.", tokens, THINKING, SECONDS, temperature=0.3, seed=1)
            think.append({"think": thought, "model": model, **({"cut": True} if cut else {})})
            if text and "{" in text:
                try:
                    answer = json.loads(text[text.index("{"):text.rindex("}") + 1])
                    if fits(answer, schema):
                        return answer
                except ValueError:
                    pass
        prompt = engine.after(prompt, thought)
        for temperature, seed in ((0, 1), (0.4, 11)):
            try:
                answer = json.loads(engine._ask(prompt, tokens, schema, temperature=temperature, seed=seed))
                if fits(answer, schema):
                    return answer
            except ValueError:
                pass
    raise Unreadable(f"{model}'s answer could not be read twice in a row.")


def plain_answer(engine, prompt, tokens, say):
    """One plain question. The answer as it is, or nothing."""
    with engine.lock:
        engine.load("Gemma", say)
        return engine._ask(prompt, tokens).replace("*", "").strip()


def one_answer(engine, prompt, tokens, accept, again, say, ask=None):
    """One plain question with a short answer. accept returns what is usable of it, or nothing. Then it is asked once more, with
    again added to it, which can depend on the answer. ask: how it is asked, if not as it is. Returns what is usable, and what
    Gemma said last."""
    said = ""
    for more in (False, True):
        asked = prompt + ("\n" + (again(said) if callable(again) else again) if more else "")
        with engine.lock:
            engine.load("Gemma", say)
            answer = ask(asked) if ask else engine._ask(asked, tokens)
        said = " ".join(answer.replace("*", "").split())
        if (usable := accept(said)) is not None and usable != "":
            return usable, said
    return None, said


# ---------- progress ----------

class Step:
    """One of the steps: says how far it is, and how long it will still take once that can be judged."""

    def __init__(self, worker, name, total=0, done=0, enough=1):
        self.worker, self.name, self.total, self.done, self.enough = worker, name, total, done, enough
        self.measured, self.seconds, self.began = 0, 0, None

    def load(self, model):
        with self.worker.engine.lock:
            self.worker.engine.load(model, self.say_loading)

    def say_loading(self, text):
        self.worker.say(f"{self.name}. {text}", self.done, self.total)

    def at(self, where):
        self.worker.engine.check_stop()
        left = ""
        if self.measured >= self.enough and self.measured:
            minutes = (self.total - self.done) * self.seconds / self.measured / 60
            left = f". About {minutes / 60:.1f} hours left in this step" if minutes >= 90 else \
                f". About {max(1, round(minutes))} min left in this step"
        self.worker.say(self.name + (f", {where}" if where else "") + left, self.done, self.total)
        self.began = time.time()

    def finished(self, amount):
        self.seconds += time.time() - self.began
        self.measured += amount
        self.done += amount



# ---------- 1. scenes and names ----------

def stretches(text, known=()):
    """Overlapping stretches of the whole text: [(first, last)]. Those that were read already stay as they are, also behind a new
    chapter that wasn't read yet."""
    found, ahead = [], sorted(k for k in known if k[1] < len(text))
    while not found or found[-1][1] + 1 < len(text):
        before, end = found[-1] if found else (-1, -1)
        ahead = [k for k in ahead if k[0] > before and k[1] > end]
        if ahead and ahead[0][0] <= end + 1:
            found.append(ahead.pop(0))
            continue
        stop = next((a for a, _ in ahead if begins_chapter(text, a)), len(text))
        first, shared = end + 1, 0
        while found and first - 1 > before and shared < OVERLAP:
            first -= 1
            shared += len(text[first]["ja"])
        last, length = first, len(text[first]["ja"])
        while last + 1 < stop and length + len(text[last + 1]["ja"]) <= STRETCH:
            last += 1
            length += len(text[last]["ja"])
        if found and last <= end:  # one very long line after the overlap
            first = last = end + 1
        found.append((first, last))
    return found


def begins_chapter(text, n):
    return n in (0, len(text)) or text[n]["chapter_id"] != text[n - 1]["chapter_id"]


def read_stretches(db, book):
    return [(r["first"], r["last"]) for r in db.execute("SELECT first, last FROM stretch WHERE book = ?", (book,))]


def runs_of(db, book, text):
    """The parts of the book that were divided into scenes: first line, where scenes begin, up to which line that is certain, and up
    to which line it was read. There is more than one when a new chapter came in between. Where two stretches overlap, each decides
    about the half it sees best."""
    have = {(r["first"], r["last"]): json.loads(r["starts"]) for r in db.execute("SELECT first, last, starts FROM stretch WHERE book = ?", (book,))}
    plan, runs, run = stretches(text, have) if text else [], [], None
    for i, (first, last) in enumerate(plan):
        if (first, last) not in have:
            run = None
            continue
        if run is None:
            run = {"first": first, "starts": {first}, "certain": first}
            runs.append(run)
        after = plan[i + 1] if i + 1 < len(plan) else None
        # When a chapter ended there, its scenes are known, whatever was added behind it.
        whole = after is None or after not in have and begins_chapter(text, last + 1)
        run["starts"] = {n for n in run["starts"] if n < run["certain"] or n == run["first"]} | {n for n in have[first, last] if run["certain"] <= n}
        run["certain"], run["read"] = last + 1 if whole else (after[0] + last + 1) // 2, last + 1
    return runs


def scenes_of(db, book, text):
    """[(first, last)] of the scenes known from beginning to end, in order. One that goes on into something that wasn't read is
    known up to the end of a chapter."""
    found = []
    for run in runs_of(db, book, text):
        ordered = sorted(n for n in run["starts"] if n < run["certain"] or n == run["first"])
        end = next((n for n in range(run["certain"], ordered[-1], -1) if begins_chapter(text, n)), None)
        found += zip(ordered, [n - 1 for n in ordered[1:]] + ([end - 1] if end else []))
    return found


def find_scenes(worker, data, book, text, end):
    """Divide the book into scenes, until the scene that this line is in is known from beginning to end."""
    with store(data) as db:
        have = set(read_stretches(db, book))
    step = Step(worker, "Finding the scenes")
    for first, last in stretches(text, have):
        if (first, last) in have:
            continue
        with store(data) as db:
            if any(a <= end <= b for a, b in scenes_of(db, book, text)):
                return
        step.load("Qwen")
        step.at("")
        answer = ask(worker.engine, "Qwen", (
            "Find where new scenes begin in this part of a Japanese novel. A new scene begins when the place changes, time "
            "passes, or a different group of people takes over. A pause or a new topic in the same conversation is not a new "
            "scene. A scene may go on across the start of a new chapter. The text may begin and end in the middle of a scene.\n\n"
            "For each new scene give line, the number of its first line, and change, in a few words what is different from the "
            "scene before.\n\n" + show(text[first:last + 1])),
            thing(scenes=list_of(thing(line=NUMBER, change=TEXT), 30)), 1500, step.say_loading)
        starts = sorted({s["line"] for s in answer["scenes"] if first < s["line"] <= last})
        with store(data) as db:
            # Scenes that were known before this was read stay as they are. They may be translated.
            known = next((run for run in runs_of(db, book, text) if run["first"] < first <= run["read"]), None)
            if known and known["certain"] == known["read"]:
                starts = sorted({n for n in known["starts"] if first <= n} | {n for n in starts if n >= known["read"]})
            db.execute("INSERT OR REPLACE INTO stretch VALUES (?,?,?,?)", (book, first, last, json.dumps(starts)))


def readings(data, book, names, chapter):
    """How the book itself says a name is read, up to this chapter. A later one may give away something."""
    with library(data) as db:
        lines = [with_readings(r["ja"]) for r in db.execute("SELECT l.ja FROM line l JOIN chapter c ON c.id = l.chapter_id "
                                                            "WHERE c.book_id = ? AND c.position <= ? AND l.ja LIKE '%《%' ORDER BY c.position, l.position", (book, chapter))]
    found = {}
    for units in lines:
        text = "".join(word for word, _ in units)
        for name in names:
            start = text.find(name) if name not in found else -1
            if start < 0:
                continue
            at, inside = 0, []  # the units that make up the name, if it begins and ends where they do
            for word, reading in units:
                cut = word[max(0, start - at):max(0, start + len(name) - at)]
                if cut and reading and cut != word:
                    inside = []
                    break
                if cut:
                    inside.append((cut, reading))
                at += len(word)
            if any(reading for _, reading in inside) and all(reading or not re.search(r"[\u3400-\u9fff々]", word) for word, reading in inside):
                found[name] = "".join(reading or word for word, reading in inside)
    return found


def around(line, words, characters=70):
    at = max(0, line.find(words) - characters // 3)
    return line[at:at + characters]


def passages(lines, characters):
    """Stretches of about this many characters that hold Japanese: [[line]]"""
    found, room = [], 0
    for l in lines:
        if not found or found[-1] and len(l["ja"]) > room:
            found.append([])
            room = characters
        found[-1].append(l)
        room -= len(l["ja"])
    return [part for part in found if any(JAPANESE.search(l["ja"]) for l in part)]


# The questions about names. All were tried with Gemma on three novels, and read against the Japanese. The examples
# are made up. Never take one from a real novel: it would give answers away.
KINDS_PROMPT = """Say what each of these words is in the text: person, place, group, named thing, or no name. Sounds and ordinary words are no name.

Text: ガタンと椅子が鳴った。黒瀬隼人が立ち上がる。「ミレイユ、蒼弓隊は暁鯨号でルドヴィアへ向かったのか」
Words:
ガタン
黒瀬隼人
椅子
ミレイユ
蒼弓隊
暁鯨号
ルドヴィア
Answer:
ガタン: no name
黒瀬隼人: person
椅子: no name
ミレイユ: person
蒼弓隊: group
暁鯨号: named thing
ルドヴィア: place

Text: {}
Words:
{}
Answer:"""
KINDS = {"person": "person", "place": "place", "group": "group", "named": "named thing", "thing": "named thing", "no": "no name", "not": "no name", "none": "no name", "sound": "no name", "ordinary": "no name"}
WORDS = 20                       # words it evaluates at once
SURNAME_EXAMPLES = "黒瀬隼人 → 黒瀬\n黒瀬 → 黒瀬\n隼人 → none"
ENGLISH_SYSTEM = "You write the names of a Japanese novel in English, for its translator. You answer with the name and nothing else."
ENGLISH_PROMPT = "Write this name as an English novel would.\n{} →"
ENGLISH_EXAMPLES = [
    ("茶を運んできたミレイユが足を止める。\n\nミレイユ: She works at a bookshop.\n\n" + ENGLISH_PROMPT.format("ミレイユ"), "Mireille"),
    ("黒瀬を待っていたのは蒼弓隊の隊長だ。\n\n蒼弓隊: A company of fighters.\n\n" + ENGLISH_PROMPT.format("蒼弓隊"), "Blue Bow Corps"),
    ("黒瀬流の構えだった。\n\n黒瀬流: A way to fight with a sword.\n黒瀬 is Kurose.\n\n" + ENGLISH_PROMPT.format("黒瀬流"), "Kurose Style"),
]
SOUND_SYSTEM = "You prepare the names of a Japanese novel for its translator. You answer with one word: name or word."
SOUND_PROMPT = "Is {} a name or a word here? A name is kept as it sounds, and a word is translated."
SOUND_EXAMPLES = [
    ("黒瀬流の構えだった。\n\n黒瀬流: A way to fight with a sword.\n\nIn 黒瀬流: " + SOUND_PROMPT.format("黒瀬"), "name"),
    ("古井戸の底から声がした。\n\n古井戸: A well behind the bookshop.\n\nIn 古井戸: " + SOUND_PROMPT.format("古"), "word"),
    ("黒瀬を待っていたのは蒼弓隊の隊長だ。\n\n蒼弓隊: A company of fighters.\n\nIn 蒼弓隊: " + SOUND_PROMPT.format("蒼弓"), "word"),
    ("森家の門は閉まっていた。\n\n森家: The family that owns the bookshop.\n\nIn 森家: " + SOUND_PROMPT.format("森"), "name"),
    ("氷槍が盾を砕いた。\n\n氷槍: A spell that throws ice.\n\n" + SOUND_PROMPT.format("氷槍"), "word"),
    ("雲居峠を越えると町が見えた。\n\n雲居峠: A pass in the mountains.\n\nIn 雲居峠: " + SOUND_PROMPT.format("雲居"), "name"),
]
AROUND = 200                     # characters before and after a name that Gemma sees when it writes it in English
NEAR = 30                        # other cards shown with a question about a name
NOTES_SYSTEM = """You keep the notes on a Japanese novel for its translator. Use only what the passage and the notes say. Write names in Japanese, as they are in the passage."""
LIST_PROMPT = """Which names are in the passage? People, families, groups, places, shops, things with a name of their own. Whole names without さん, くん and the like, one on each line. No sounds, no ordinary words.
A dictionary suggests: {}"""
CARD_PROMPT = """Fill in the card of {}.
Says: one short sentence, what the passage says about it
Type: person, creature, family, organization, place, skill, thing or can't tell. "Not a name" for a sound or an ordinary word
Same as: the name in the notes, if it is another name for the same one. Or none
Gender: man, woman or can't tell. None if it isn't a person"""
ADDS_PROMPT = """What does the passage add to the notes about {}? Only what they don't say yet. One short sentence, or: nothing new"""
# The examples are made up. Never take one from a real novel. They are earlier turns of the talk, so that the model doesn't go on with them.
STORY = """黒瀬隼人は刀を置いた。「隼人、弟を頼む」と母が言った。彼は黙ってうなずいた。
その夜、古書店『三日月堂』の戸がガタンと鳴った。黒瀬を待っていたのは蒼弓隊の隊長だ。
「ルドヴィア港へ行け。白鷺はもう動いている」
茶を運んできたミレイユが足を止める。壁の古い許可証には、店主ミレイユ・ロシュと書いてあった。"""
STORY_NOTES = """黒瀬隼人: person, man. His mother asks him to look after his younger brother.
ミレイユ: person, woman. She works at 三日月堂.
三日月堂: place. A bookshop where ミレイユ works."""


def renamed(text):
    for name, other in OTHER_NAMES.items():
        text = text.replace(name, other)
    return text


def turn(passage, notes, question):
    return f"Passage:\n{passage}\n\nNotes:\n{notes or 'none'}\n\n{question}"


LIST_EXAMPLE = [(turn(STORY, "", LIST_PROMPT.format("黒瀬、隼人、ガタン、ルドヴィア")), "黒瀬隼人\n三日月堂\n蒼弓隊\nルドヴィア港\n白鷺\nミレイユ・ロシュ\nミレイユ")]
CARD_EXAMPLES = [
    (turn(STORY, STORY_NOTES, CARD_PROMPT.format("黒瀬")), "Says: The captain of 蒼弓隊 waits for him at 三日月堂.\nType: person\nSame as: 黒瀬隼人\nGender: man"),
    (CARD_PROMPT.format("蒼弓隊"), "Says: Its captain sends 黒瀬隼人 to ルドヴィア港.\nType: organization\nSame as: none\nGender: none"),
    (CARD_PROMPT.format("白鷺"), "Says: It is already on the move.\nType: can't tell\nSame as: none\nGender: can't tell"),
    (CARD_PROMPT.format("ミレイユ・ロシュ"), "Says: Her name is on the old licence as the owner of 三日月堂.\nType: person\nSame as: ミレイユ\nGender: woman"),
    (ADDS_PROMPT.format("三日月堂"), "Its owner is ミレイユ・ロシュ."),
    (ADDS_PROMPT.format("黒瀬隼人"), "The captain of 蒼弓隊 sends him to ルドヴィア港."),
    (CARD_PROMPT.format("ガタン"), "Says: The sound of a door.\nType: not a name\nSame as: none\nGender: none"),
]
# The same examples with other names, for a book that has one of these itself. Otherwise its 黒瀬 could get what the example says of ours.
OTHER_NAMES = {"黒瀬": "矢萩", "隼人": "透真", "ミレイユ": "オデット", "ロシュ": "ヴァルネ", "蒼弓": "銀鈴", "白鷺": "夜鴉", "ルドヴィア": "カルセント", "三日月": "七草", "暁鯨": "霧笛",
               "Mireille": "Odette", "Blue Bow": "Silver Bell", "Kurose": "Yahagi"}
CARD_FIELDS = ("Says", "Type", "Same as", "Gender")
# What Gemma can say it is, and what that is in the book
TYPES = {"person": "character", "family": "group", "organization": "group", "place": "place", "creature": "term", "skill": "term", "thing": "term",
         "can't tell": "term", "not a name": ""}
GENDERS = {"man": "male", "woman": "female", "can't tell": "unknown", "none": "unknown"}


def in_talk(engine, model, examples, question, tokens, swap, say, system=NOTES_SYSTEM):
    """The answer to one question about names. The solved examples come before it as turns of the same talk. swap: with the other names."""
    named = renamed if swap else str
    talk = [{"role": "system", "content": system}]
    for asked, answer in examples:
        talk += [{"role": "user", "content": named(asked)}, {"role": "assistant", "content": named(answer)}]
    with engine.lock:
        engine.load(model, say)
        return engine._stream({"messages": [*talk, {"role": "user", "content": question}], "temperature": 0, "seed": 1, "max_tokens": tokens,
                               "chat_template_kwargs": {"enable_thinking": False}}, lambda *_: None, may_give_up=False).split("</think>")[-1].replace("*", "").strip()


def read_card(said, known):
    """The card in an answer: says, type, gender, and the name in the notes that is the same one. What can't be read stays open."""
    card = {}
    for line in said.replace("’", "'").splitlines():
        field, _, value = line.partition(":")
        if (field := field.strip(" -")) in CARD_FIELDS and value.strip():
            card.setdefault(field, value.strip())
    one_of_them = lambda value, allowed: next((a for a in allowed if value.lower().strip('" .').startswith(a)), "can't tell")
    same = card.get("Same as", "").strip(" 。.「」")
    return {"says": card.get("Says", ""), "type": one_of_them(card.get("Type", ""), TYPES), "gender": GENDERS[one_of_them(card.get("Gender", ""), GENDERS)],
            "same": same if same in known else ""}


def names_listed(data, book, chapter_id):
    with store(data) as db:
        return bool(db.execute("SELECT 1 FROM listed WHERE book = ? AND chapter_id = ?", (book, chapter_id)).fetchone())


def names_done(data, book, chapter_id):
    with store(data) as db:
        db.execute("INSERT OR IGNORE INTO listed VALUES (?,?)", (book, chapter_id))


def names_begun(data, book, chapter_id):
    with store(data) as db:
        return bool(db.execute("SELECT 1 FROM page WHERE book = ? AND chapter_id = ?", (book, chapter_id)).fetchone())


def copied_names(said, here):
    """The names in an answer with one on each line, and what isn't in the text."""
    found, missing = [], []
    for line in said.replace("*", "").splitlines():
        name = plain(re.sub(r"^\s*(?:[-•・]|\d+[.)．])\s+", "", line)).strip(" 　「」『』。")
        if name in here:
            some = [name]
        else:  # several on one line, or something said behind the name
            some = [re.sub(r"\s*[(（:：=].*$", "", part).strip(" 　「」『』。") for part in re.split(r"[、,，]", name)]
        for ja in some:
            if JAPANESE.search(ja):
                (found if ja in here else missing).append(ja)
    return list(dict.fromkeys(found)), list(dict.fromkeys(missing))


def kinds_said(said, words):
    """What the model wrote behind each word: {word: kind}. What it doesn't answer is left out."""
    found = {}
    for line in said.replace("*", "").splitlines():
        line = re.sub(r"^\s*(?:[-•・]|\d+[.)．])\s+", "", line).strip(" 　「『")
        word = max((w for w in words if line.startswith(w)), key=len, default="")
        kind = next((KINDS[w] for w in re.findall(r"[a-z]+", line[len(word):].lower()) if w in KINDS), "")
        if word and kind:
            found.setdefault(word, kind)
    return found


def not_names(data, book, chapter_id):
    """What was suggested in a chapter, but isn't a name according to the model. Also what it gave no answer for."""
    with store(data) as db:
        logs = [json.loads(r["log"]) for r in db.execute("SELECT log FROM page WHERE book = ? AND chapter_id = ? ORDER BY first", (book, chapter_id))]
    return list(dict.fromkeys(ja for log in logs for entry in log for ja in [*(s["ja"] for s in entry.get("suggested", ()) if s["kind"] in ("", "no name")), *entry.get("not_names", ())]))


def book_rows(data, book, chapter):
    """The names as they are now, also with what the user changed since the last page: the rows, the links that are still open, and
    {name: status}. What the cards say is only from this chapter and earlier ones."""
    with library(data) as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM entry WHERE book_id = ? ORDER BY found_chapter DESC, id DESC", (book,))]
        more = db.execute("SELECT f.entry_id, f.text FROM fact f JOIN entry e ON e.id = f.entry_id WHERE e.book_id = ? AND f.gemma = 1 AND f.from_chapter <= ? ORDER BY f.id", (book, chapter)).fetchall()
        links = db.execute("SELECT ja, value FROM suggestion WHERE book_id = ? AND kind = 'link' AND status = 'open'", (book,)).fetchall()
    with store(data) as db:  # what earlier chapters and pages say, never later ones
        says = [(r["about"], r["says"]) for r in db.execute("SELECT s.* FROM says s JOIN (SELECT DISTINCT chapter_id, chapter FROM text WHERE book = ?) c ON c.chapter_id = s.chapter_id "
                                                            "WHERE s.book = ? AND c.chapter <= ? ORDER BY c.chapter, s.line, s.id", (book, book, chapter))]
    who = lambda e: " ".join(filter(None, [e["who"] if e["found_chapter"] <= chapter else "", *(f["text"] for f in more if f["entry_id"] == e["id"])]))
    rows = [{**e, "who": who(e), "says": [t for ja, t in says if ja in (e["ja"], *(ja for ja, _ in pairs(e["aliases"])))]} for e in rows]
    return rows, links, {ja: e["status"] for e in rows for ja in [e["ja"], *(ja for ja, _ in pairs(e["aliases"]))]}


def names_now(data, book, chapter):
    """The cards as a reader of this chapter may know them, with what the user wrote on them, and without links they haven't answered."""
    rows, _, _ = book_rows(data, book, chapter)
    notes = {d["names"][0][0]: " ".join(sentence(n["text"]) for n in d["notes"] if n["from"] <= chapter and (not n["until"] or chapter <= n["until"])) for d in decisions_of(data, book)}
    return Known([{**e, "who": " ".join(filter(None, [e["who"] and sentence(e["who"]), notes.get(e["ja"])])), "gender": e["gender"] if e["from_chapter"] <= chapter else "unknown"}
                  for e in rows if e["status"] != "rejected"], [])


def cards_for(data, book, text, chapter):
    """What Gemma wrote on the cards of the names in a text, for Gemma. What the user wrote is in their decisions."""
    rows, _, _ = book_rows(data, book, chapter)
    sheets = [s for s in Known([{**e, "gender": "unknown"} for e in rows if e["status"] != "rejected"], []).sheets if s["says"]]
    here = occurring({ja for e in rows for ja in (e["ja"], *(ja for ja, _ in pairs(e["aliases"])))}, text)
    return "\n".join(f"{next(iter(s['names']))}: {' '.join(sentence(t) for t in s['says'][:1] + s['says'][1:][-5:])}" for s in sheets if here & set(s["names"]))


def list_names(worker, data, book, text, chapter_id, reader, log, story=""):
    """Find the names of a chapter page by page, and keep a card for each: the knowledge base. Sudachi suggests, and reader, Gemma or
    Qwen, evaluates every suggestion and lists the names on the page itself. The first finds short names such as 彰, the second whole
    ones such as ベスティア王国. Then Gemma fills in the card of each new name, and says what the page adds to those that come up again.
    Each page is saved when it is done, so that a long chapter shows its names early, uses what the user corrects meanwhile, and goes
    on where it stopped."""
    if names_listed(data, book, chapter_id):
        return
    with library(data) as db:  # with the readings in 《》, unlike everywhere else
        lines = [dict(r) for r in db.execute("SELECT position AS line, ja FROM line WHERE chapter_id = ? ORDER BY position", (chapter_id,))]
    with store(data) as db:
        kept = {(r["first"], r["last"]): dict(r) for r in db.execute("SELECT * FROM page WHERE book = ? AND chapter_id = ?", (book, chapter_id))}
    pages, whole = [], [plain(l["ja"]) for l in lines]
    chapter = next((l["chapter"] for l in text if l["chapter_id"] == chapter_id), 1)
    for part in passages(lines, NAMES_PART):
        old = kept.get((part[0]["line"], part[-1]["line"]))
        pages.append({"part": part, "passage": passage_of(part), "found": json.loads(old["found"]) if old else None,
                      "done": bool(old and old["done"]), "sounds": json.loads(old["sounds"]) if old else {}, "log": json.loads(old["log"]) if old else []})
        log.extend(pages[-1]["log"])
    step = Step(worker, "Finding names", len(pages), sum(p["done"] for p in pages))
    words = None
    try:
        grammar = Grammar(Path(data) / "tools")
    except ImportError:
        grammar = None
    # What wasn't a name isn't suggested again in this chapter. The model can still list it, unless its card said so.
    refused = {ja for p in pages for entry in p["log"] for ja in entry.get("not_names", ())}
    asked = refused | {s["ja"] for p in pages for entry in p["log"] for s in entry.get("suggested", ()) if s["kind"] in ("", "no name")}
    swap = any(name in l["ja"] for l in text for name in OTHER_NAMES)  # the book has a name of the examples itself

    def book_now():
        return book_rows(data, book, chapter)

    def note(page, **what):
        page["log"].append(what)
        log.append(what)

    def keep(page):
        with store(data) as db:
            db.execute("INSERT OR REPLACE INTO page VALUES (?,?,?,?,?,?,?,?)", (
                book, chapter_id, page["part"][0]["line"], page["part"][-1]["line"], json.dumps(page["found"], ensure_ascii=False),
                int(page["done"]), json.dumps(page["sounds"], ensure_ascii=False), json.dumps(page["log"], ensure_ascii=False)))

    def find(page):
        note(page, part=[page["part"][0]["line"], page["part"][-1]["line"]])
        here, found, answers, evaluated = plain(page["passage"]), [], [], []
        seen = {ja for p in pages for ja in p["found"] or ()}
        # Said while it grows, so that what the model wrote is there to see if something goes wrong.
        note(page, names=found, passed=[], answers=answers, suggested=evaluated, model=reader)
        entry, passed = page["log"][-1], {}
        status = book_now()[2]

        def ask(question):
            """The answer without its last line, if that was cut off: it may be half a name."""
            worker.give_way()  # translating goes first
            step.load(reader)
            step.at("")
            with worker.engine.lock:
                worker.engine.load(reader, step.say_loading)
                said, cut = question(), worker.engine.cut
            answers.append({"lines": [page["part"][0]["line"], page["part"][-1]["line"]], "said": said, **({"cut": True} if cut else {})})
            return "\n".join(said.splitlines()[:-1]) if cut else said

        def add(ja):
            if ja in status:
                if status[ja] not in ("approved", "proposed"):
                    passed[ja] = "you rejected it"
            elif ja not in seen:
                seen.add(ja)
                found.append({"ja": ja})
        lines = [plain(l["ja"]) for l in page["part"]]
        new = [ja for ja in dict.fromkeys(ja for line in lines for ja, _ in (grammar.names(line) if grammar else ())) if ja not in status and ja not in seen and ja not in asked]
        parts = [new[at:at + WORDS] for at in range(0, len(new), WORDS)]
        copied, missing = copied_names(ask(lambda: in_talk(worker.engine, reader, LIST_EXAMPLE, turn(here, "", LIST_PROMPT.format("、".join(new) or "nothing")), 600, swap, step.say_loading)), here)
        passed.update((ja, "not in the text") for ja in missing)
        step.finished(0.4 / (len(parts) + 1))
        prompt, judged = renamed(KINDS_PROMPT) if swap else KINDS_PROMPT, {}
        for some in parts:
            for _ in range(2):  # what it skipped, it is asked again
                if left := [ja for ja in some if ja not in judged]:
                    judged |= kinds_said(ask(lambda: worker.engine._ask(prompt.format(here, "\n".join(left)), 30 * len(left))), left)
            step.finished(0.4 / (len(parts) + 1))
        for ja in new:
            evaluated.append({"ja": ja, "kind": judged.get(ja, "")})
        names = [ja for ja in dict.fromkeys([*(ja for ja in new if judged.get(ja, "no name") != "no name"), *copied]) if ja not in refused]
        asked.update(ja for ja in new if ja not in names)
        alone = occurring({*status, *seen, *names}, here)
        for ja in names:
            if ja in alone:
                add(ja)
            else:  # 秋白 of 秋白高校. If it stands alone on a later page, it is found there
                passed[ja] = "only a part of a longer name"
        if not grammar and page is pages[0]:
            note(page, said="Only the model looks for names, because Sudachi isn't installed. Run install_tools.py once.")
        entry["passed"] = [{"ja": ja, "why": why} for ja, why in passed.items()]
        page["found"] = [n["ja"] for n in found]
        keep(page)

    def settle(page):
        nonlocal words
        rows, links, status = book_now()
        here = plain(page["passage"])
        found = sorted((ja for ja in page["found"] if ja not in status), key=here.find)  # as a reader meets them
        known = Known([e for e in rows if e["status"] != "rejected"], links)
        for p in pages:  # how names were read on the pages before
            for ja, sounds in p["sounds"].items():
                if sheet := known.of(ja):
                    sheet["sounds"] = {**sounds, **sheet["sounds"]}
        read = readings(data, book, found, chapter)
        if not words and any(re.search(r"[\u3400-\u9fff々]", ja) for ja in found):
            try:
                words = Dictionary(data, step.say_loading, worker.engine.check_stop)
            except OSError as error:
                raise EngineError(f"The dictionaries of names are needed once, and couldn't be had: {error}")
            if words.missing:
                note(page, said="The list of common names couldn't be had, so more readings are a guess.")
        spoken = {}  # how Sudachi reads the names as they stand here
        for l in page["part"] if grammar else ():
            for _, its in grammar.names(plain(l["ja"])):
                for part, reading in its.items():
                    spoken.setdefault(part, reading)
        # Those that come up again, by whichever of their names
        there = occurring({ja for s in known.sheets for ja in s["names"]} | set(found), here)
        old = [s for s in known.sheets if there & set(s["names"])]
        amount, added = 0.6 / max(1, len(found) + len(old)), []
        done, parts_read = [], readings(data, book, [part for ja in found if (part := words.proper(ja)) and part != ja], chapter) if words else {}
        for ja in found:
            worker.give_way()
            step.load("Gemma")
            step.at("")
            line = next((line for line in whole if ja in line), "")
            new = []
            name = get_to_know(worker.engine, ja, here, line, known, read.get(ja, ""), words, story, step.say_loading, new, swap, parts_read, spoken)
            if name["type"] == "not a name":
                refused.add(ja)
                asked.add(ja)
            else:
                done.append(name)
            for entry in new:
                note(page, **entry)
            if sheet := known.of(ja):
                page["sounds"][ja] = {part: sound for part, sound in sheet["sounds"].items() if part in ja}
            step.finished(amount)
        news = []
        if old:
            note(page, added=added, model="Gemma")
        for sheet in old:
            worker.give_way()
            step.load("Gemma")
            step.at("")
            card = what_it_adds(worker.engine, sheet, here, known, swap, step.say_loading)
            added.append({"ja": next(iter(sheet["names"])), "says": card["says"]})
            card["line"] = next((l["line"] for l in reversed(page["part"]) if any(ja in plain(l["ja"]) for ja in sheet["names"])), page["part"][0]["line"])
            news.append((sheet, card))
            step.finished(amount)
        if not found and not old:
            step.finished(0.6)
        save_names(data, book, done, whole, read, chapter)
        save_news(data, book, chapter_id, chapter, news)
        page["done"] = True
        keep(page)
        worker.changed()

    try:
        # Both for each page. With Qwen first one and then the other for the whole chapter, because only one model fits in memory.
        for tasks in [(find, settle)] if reader == "Gemma" else [(find,), (settle,)]:
            for page in pages:
                if find in tasks and page["found"] is None:
                    find(page)
                if settle in tasks and not page["done"]:
                    settle(page)
        # What no dictionary has, PLaMo reads better. Once for the whole chapter, because it has to be loaded for it.
        decided = [n for p in pages for entry in p["log"] for n in entry.get("decided", ())]
        rows = {e["ja"]: e for e in book_now()[0]}
        unread = [(n["ja"], n["unread"], n.get("en", "")) for n in decided if n.get("unread") and (e := rows.get(n["ja"])) and e["status"] == "proposed" and e["guess"] and e["en"] == n.get("en", "")]
        if unread and pages:
            worker.give_way()
            words = words or Dictionary(data, step.say_loading, worker.engine.check_stop)
            ways = as_plamo_reads(worker.engine, unread, [(e["ja"], e["en"]) for e in rows.values() if e["en"] and e["status"] != "rejected"], words, step.say_loading)
            save_readings(data, book, unread, ways)
            note(pages[-1], decided=[{"ja": ja, "en": ways[ja][0][1], "kind": rows[ja]["kind"], "guess": 1, "who": rows[ja]["who"],
                                      "asked": [{"question": where, "answer": en} for where, en in ways[ja]]} for ja, _, _ in unread if ways[ja]], model="PLaMo")
            keep(pages[-1])
            worker.changed()
        names_done(data, book, chapter_id)
    finally:  # also when it was stopped, or something went wrong
        with store(data) as db:
            db.execute("INSERT OR REPLACE INTO trail VALUES (?,?,?)", (book, chapter_id, json.dumps(log, ensure_ascii=False)))


def passage_of(part):
    return "\n".join(l["ja"].replace("｜", "") for l in part if l["ja"].strip())


def similar(one, other):
    """Whether a katakana word of one name begins like one of the other, as ベスティア and ベスティル. They are different names, but
    should be spelled alike."""
    words = lambda name: re.findall(r"[ァ-ヺー]+", name)
    for a in words(one):
        for b in words(other):
            same = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            if a != b and same >= 3 and same * 2 >= min(len(a), len(b)):
                return True
    return False


TYPE_OF = {"character": "person", "place": "place", "group": "organization", "institution": "organization"}  # for a card without one


class Known:
    """Everybody and everything with a name so far, while the names of a chapter are gone through."""

    def __init__(self, rows, links):
        self.sheets = []
        for e in rows:
            self.add({e["ja"]: e["en"], **{ja: en or e["en"] for ja, en in pairs(e["aliases"])}}, [t for t in (e["who"], *e["says"]) if t], e["type"] or TYPE_OF.get(e["kind"], "thing"), e["gender"],
                     {e["ja"]: e["note"][5:-12]} if e["note"].startswith("Read ") else {}, bool(e["guess"]), e["status"])
        for link in links:  # suggested, and not answered yet
            self.join(link["ja"], link["value"])

    def add(self, names, says, its_type, gender, sounds, guess=False, status="proposed"):
        self.sheets.append({"names": names, "says": says, "type": its_type, "kind": TYPES[its_type], "gender": gender, "guess": guess, "status": status,
                            "sounds": {name: hiragana(sound) for name, sound in sounds.items()}})

    def of(self, ja):
        return next((s for s in self.sheets if ja in s["names"]), None)

    def join(self, ja, other):
        """Two names of the same person or thing. The first one met stays in front."""
        one, two = self.of(ja), self.of(other)
        if one and two and one is not two:
            two["names"].update(one["names"])
            two["gender"] = one["gender"] if two["gender"] == "unknown" else two["gender"]
            two["says"], two["sounds"] = list(dict.fromkeys(two["says"] + one["says"])), {**two["sounds"], **one["sounds"]}
            self.sheets.remove(one)

    def near(self, ja, passage):
        """The other cards shown with a question about a name: first those on the page, and those with a part of this name or its
        sound, then the latest. Never all, so that it stays small in a long book."""
        close = lambda s: any(name in passage or name in ja or ja in name for name in s["names"]) or hiragana(ja) in s["sounds"].values()
        return sorted((s for s in self.sheets if ja not in s["names"]), key=lambda s: not close(s))[:NEAR]


def already(name, known, words):
    """How this name is written already in this book: as a name of its own, or as a part of a longer one, 栗島 of 栗島彰. With
    whether that is still a guess. Nothing if it isn't."""
    sheet = known.of(name)
    if sheet and sheet["names"][name]:
        return sheet["names"][name], sheet["guess"]
    longer = [(en, s["guess"]) for s in known.sheets for other, en in s["names"].items() if en and name in other]
    if longer:
        for reading in [*words.names(name, "smfgp")[0], *words.readings(name, 200)]:
            for en, guess in longer:
                if re.search(rf"(?<!\w){re.escape(words.english(name, reading))}(?!\w)", en, re.I):
                    return words.english(name, reading), guess
    return None


def known_part(name, known):
    """The longest name of this book that is a part of a new one, 樫月 of 樫月彰 or 渉 of 渉くん. A single kanji inside a longer word
    isn't a part of it."""
    kanji = "[\u3400-\u9fff々]"
    parts = [part for s in known.sheets for part, en in s["names"].items() if en and part != name and re.search(kanji, part)
             and re.search(re.escape(part) if len(part) > 1 else f"(?<!{kanji}){re.escape(part)}(?!{kanji})", name)]
    return max(parts, key=len, default="")


def surname_first(known, words):
    """Whether the user writes full names in the Japanese order."""
    for s in known.sheets:
        for name, en in s["names"].items() if s["kind"] == "character" else ():
            pieces, both = words.pieces(name, s["gender"]), en.split()
            if len(pieces) == 2 == len(both) and both[0] in [words.english(pieces[0][0], r) for r in pieces[0][1]]:
                return True
    return False


def written(words, name, person, gender, known, same, choose, surname_in, spoken, given=""):
    """A Japanese name in English, the same way for every name: by its furigana, by what this book has already, by the dictionary.
    choose is asked only if several readings are left and none is more usual. surname_in is asked which part of a person's name is
    the surname, if the dictionary doesn't have the name as a whole. The kanji alone don't say it, only the text does. Returns the
    ways it can be written, the best first, as [[reading, English]], and whether the first one is certain. Nothing if it can't be
    read like this."""
    if given:
        names, sounds = name.split(), given.split()
        if not person or len(names) != 2 or len(sounds) != 2:
            return [[given, words.english(name, given)]], True
        both = [words.english(*one) for one in zip(names, sounds)]  # 栗島　彰, with a space in the book
        return [[given, " ".join(both if surname_in(name) != names[0] or surname_first(known, words) else both[::-1])]], True
    if have := already(name, known, words):
        return [["", have[0]]], not have[1]
    first = {"male": "mg", "female": "fg"}.get(gender, "mfg")
    kinds = "s" + first if person else "ps"
    pieces = [(name, kinds)] if words.names(name, kinds)[0] else []
    if not pieces and person and len(name) > 1 and 0 < len(surname := surname_in(name)) < len(name):
        both = [(surname, "s"), (name[len(surname):].strip("・　 "), first)]
        pieces = both if all(already(text, known, words) or words.names(text, kind)[0] for text, kind in both) else []
    called = {hiragana(n) for n in (same["names"] if same else ()) if not re.search(r"[\u3400-\u9fff々]", n)}  # アキラ settles 彰
    ways, sure = [], bool(pieces)
    for text, kinds in pieces:
        if text != name and (have := already(text, known, words)):
            ways.append([["", have[0]]])
            sure = sure and not have[1]
            continue
        readings, certain = words.names(text, kinds)
        heard = [r for r in words.names(text, "smfg")[0] if r in called]  # also if it is rare for a woman
        if not heard and words.tied(text, kinds):
            heard, certain = [choose(text, readings) or readings[0]], False
        elif heard:
            certain = True
        ways.append([[r, words.english(text, r)] for r in dict.fromkeys([*heard, *readings])])
        sure = sure and certain
    if not ways:  # not in the dictionary of names, but Sudachi knows it
        return ([[spoken[name], words.english(name, spoken[name])]], True) if name in spoken else ([], False)
    # The best way first, then those that differ from it in one part
    all_ways = sorted(itertools.product(*(list(enumerate(w)) for w in ways)), key=lambda way: sum(k for k, _ in way))
    forward = len(ways) > 1 and surname_first(known, words)
    joined_up = [["".join(r for _, (r, _) in way) if all(r for _, (r, _) in way) else "",
                  " ".join(en for _, (_, en) in (way if forward else way[::-1]))] for way in all_ways]
    return list({en: [reading, en] for reading, en in joined_up[::-1]}.values())[::-1][:MOST], sure


def shown(sheet):
    """One card in one line, with all names of it, as Gemma sees it."""
    gender = {"male": ", man", "female": ", woman", "unknown": ", can't tell"}[sheet["gender"]] if sheet["type"] == "person" else ""
    says = sheet["says"][:1] + sheet["says"][1:][-5:]
    return " = ".join(sheet["names"]) + f": {sheet['type']}{gender}. {' '.join(says)}"


def what_it_adds(engine, sheet, passage, known, swap, say):
    """What a page adds to a card. If it is still open what it is, or whether it is he or she, the card is asked for again."""
    ja = next(iter(sheet["names"]))
    near = known.near(ja, passage)
    notes = "\n".join(shown(s) for s in [sheet, *near])
    if sheet["type"] == "can't tell" and sheet["status"] == "proposed" or sheet["type"] == "person" and sheet["gender"] == "unknown":
        card = read_card(in_talk(engine, "Gemma", CARD_EXAMPLES, turn(passage, notes, CARD_PROMPT.format(ja)), 160, swap, say), {n for s in near for n in s["names"]})
        if card["type"] == "not a name":
            card["type"] = "can't tell"
    else:
        said = " ".join(in_talk(engine, "Gemma", CARD_EXAMPLES, turn(passage, notes, ADDS_PROMPT.format(ja)), 100, swap, say).split())
        card = {"says": "" if said.lower().startswith("nothing") else said, "type": sheet["type"], "gender": sheet["gender"], "same": ""}
    if card["says"] in sheet["says"]:
        card["says"] = ""
    return card


def get_to_know(engine, ja, passage, line, known, reading, words, story, say, log, swap, parts_read={}, spoken={}):
    """The card of a new name, and how it is written in English. The card is one question, with the page and the other cards in front
    of it. That it is somebody known is only a suggestion to the user, and changes nothing by itself."""
    asked = []

    def question(name, prompt, tokens, accept, again, ask=None):
        usable, said = one_answer(engine, prompt, tokens, accept, again, say, ask)
        asked.append({"question": name, "answer": said, **({"failed": True} if usable is None else {})})
        return usable

    near = known.near(ja, passage)
    said = in_talk(engine, "Gemma", CARD_EXAMPLES, turn(passage, "\n".join(shown(s) for s in near), CARD_PROMPT.format(ja)), 160, swap, say)
    card = read_card(said, {n for s in near for n in s["names"]})
    asked.append({"question": "Its card", "answer": " · ".join(said.splitlines())})
    if card["type"] == "not a name":
        log.append({"not_names": [ja], "decided": [], "model": "Gemma"})
        return {"ja": ja, "type": "not a name"}
    who, kind, gender, same = card["says"], TYPES[card["type"]], card["gender"], known.of(card["same"]) if card["same"] else None
    if kind != "character":
        gender = "unknown"
    about = f"{line[max(0, line.find(ja) - 80):line.find(ja) + 120]}\n\n{ja}: {who}\n" if who else f"{line[:200]}\n\n"
    # What is written already is shown when it is a real part of this name, as 渉 of 渉くん, or sounds the same, as 彰 for アキラ. A
    # single kanji inside a longer word isn't: a nickname that is only the first kanji of a surname.
    kana = lambda name: set(re.findall(r"[ァ-ヺー]{2,}", name))
    inside = lambda one, other: bool(re.search(re.escape(one) if len(one) > 1 else rf"(?<![\u3400-\u9fff々]){re.escape(one)}(?![\u3400-\u9fff々])", other))
    spelled = [f"{name} = {en}" for s in known.sheets for name, en in s["names"].items()
               if en and (kana(name) & kana(ja) or inside(name, ja) or inside(ja, name) or hiragana(ja) in (hiragana(name), s["sounds"].get(name)))][:6]
    match = "Already in English:\n" + "\n".join(spelled) + "\n" if spelled else ""
    alike = [f"{name} = {en}" for s in known.sheets for name, en in s["names"].items() if en and s is not same and similar(ja, name) and not kana(name) & kana(ja)][:3]
    match += "A similar but different name, spelled alike where it sounds alike:\n" + "\n".join(alike) + "\n" if alike else ""
    # A Japanese name is written by the app, from the furigana, the names of this book and the dictionary, in this order. What they
    # don't have is left to Gemma, but the part they have stays as it is.
    person, part, ways, sure = kind == "character", "", [], True

    def choose(text, readings):
        if spoken.get(text) in readings:
            return spoken[text]
        shown = readings[:8]
        number = question(f"Which reading of {text}?", f"{around(line, ja, 200)}\n\nHow is {text} read here?\n" + "\n".join(f"{k}. {r}" for k, r in enumerate(shown, 1)) + "\n\nAnswer with the number.", 6,
                          lambda said: next((int(n) for n in re.findall(r"\d+", said) if 1 <= int(n) <= len(shown)), None), "Only the number.")
        return shown[number - 1] if number else ""

    def surname_in(name):
        def part(said):
            said = said.split("→")[-1].strip(" 　「」『』.。")
            return "none" if said.lower().startswith("none") else said if said and name.startswith(said) else None
        said = question(f"The surname in {name}?", "Write the surname that is in the name, or none if it is only a first name.\n\n" + SURNAME_EXAMPLES
                        + f"\n\n{about}\n{name} →", 12, part, "Only the surname as it is written in the name, or none.")
        return "" if said in (None, "none") else said

    def by_sound(part):
        """Whether it is a name, as 栗島 of 栗島家, or a word, as 古 of 古井戸. The dictionary can't say it: nearly every kanji is a
        surname too. If the answer can't be read, it is a word, and nothing is said about it."""
        said = question(f"Is {part} a name or a word?", about + "\n" + (f"In {ja}: " if part != ja else "") + SOUND_PROMPT.format(part), 6,
                        lambda said: next((w for w in ("name", "word") if said.lower().strip('" .').startswith(w)), None), "Only: name or word.",
                        lambda text: in_talk(engine, "Gemma", SOUND_EXAMPLES, text, 6, swap, say, SOUND_SYSTEM))
        return said == "name"
    if words and re.search(r"[\u3400-\u9fff々]", ja):
        for part in dict.fromkeys(p for p in (ja, known_part(ja, known), "" if person else words.proper(ja)) if p):
            if part == ja and not person and words.proper(ja) != ja and not already(ja, known, words):
                continue  # ordinary words are in it, as in 秋白高校
            given = reading if part == ja and (person or words.proper(ja) == ja) else parts_read.get(part, "")
            if not person and not given and not already(part, known, words) and not by_sound(part):
                part = ""  # ordinary words, so all of it is translated
                break
            ways, sure = written(words, part, person, gender, known, same, choose, surname_in, spoken, given)
            if ways:
                asked.append({"question": f"How is {part} written?", "answer": " · ".join(f"{en} {r}".strip() for r, en in ways)})
                break
        else:
            part = ja if person else words.proper(ja)
    sound = ways[0][0] if ways else reading

    def copied(english):
        """A name that belongs to somebody else and was only copied from what Gemma saw, as Vestil for ベスティア."""
        for s in known.sheets:
            for name, en in s["names"].items() if s is not same else ():
                by_sound = s["kind"] == "character" or re.fullmatch(r"[ぁ-ヺー・]+", name)  # not a translated one, whose words may come again
                alike = name in ja or hiragana(name) in hiragana(ja) + " " + sound or s["sounds"].get(name, "-") in sound
                if en and by_sound and not alike and re.search(rf"(?<!\w){re.escape(en)}(?!\w)", english, re.I):
                    return f"{name} = {en}"
        return ""

    def latin(said):
        said = said.split("→")[-1].strip()
        said = re.sub(r"\s*[(（][^()（）]*[)）]", lambda m: "" if JAPANESE.search(m[0]) else m[0], said).strip(" .")
        said = re.sub(r"^[\"“'「『]([^\"“”'「」『』]*)[\"”'」』]$", r"\1", said)  # quotes around all of it
        if ways and ways[0][1].lower() not in said.lower():  # Gemma read the part in another way than it is decided
            other = next((en for r in [*words.names(part, "smfgp")[0], *words.readings(part, 200)] if re.search(rf"(?<!\w){re.escape(en := words.english(part, r))}(?!\w)", said, re.I)), "")
            if not other:
                return None
            said = re.sub(rf"(?<!\w){re.escape(other)}(?!\w)", lambda _: ways[0][1], said, flags=re.I)
        return said if said and len(said) <= 60 and not JAPANESE.search(said) and not copied(said) else None

    def again(said):
        if ways and ways[0][1].lower() not in said.lower():
            return f"With {ways[0][1]} for {part}. Only the name."
        other = copied(said)
        return f"{other} is a different name. Write {ja} itself, by its own sound. Only the name." if other else "Only the name, in Latin letters."
    unread = bool(part) and not ways and not words.is_word(ja)  # nothing says how it is read, so PLaMo is asked at the end
    if ways and part == ja:
        english = ways[0][1]
    else:
        # With the text around it, because often only another line says that it is a woman: ノエル is Noel or Noelle
        at = passage.find(ja)
        scene = f"{passage[max(0, at - AROUND):at + AROUND]}\n\n{about.partition(chr(10) * 2)[2]}" if at >= 0 else about
        english = question("In English?", scene + (f"{part} is {ways[0][1]}.\n" if ways else "") + match + (f"The user's notes on the translation:\n{story}\n" if story else "")
                           + "\n" + ENGLISH_PROMPT.format(ja), 40, latin, again,
                           lambda text: in_talk(engine, "Gemma", ENGLISH_EXAMPLES, text, 40, swap, say, ENGLISH_SYSTEM)) or ""
        if part and not ways:  # is it one of the ways the kanji can be read? Then the others can be chosen too
            ways = [[r, words.english(part, r)] for r in words.readings(part, 200)]
            ways.sort(key=lambda way: way[1].lower() not in english.lower())  # the one that Gemma took comes first
            ways = ways[:MOST] if ways and english and ways[0][1].lower() in english.lower() else []
            sure = not ways and person and words.is_word(ja)  # nothing says that a name is read as Gemma wrote it
            sound = ways[0][0] if ways else ""
    at = found.start() if ways and (found := re.search(rf"(?<!\w){re.escape(ways[0][1])}(?!\w)", english, re.I)) else -1  # not the O of Tomb
    choices = [[r, english[:at] + en + english[at + len(ways[0][1]):]] for r, en in ways] if at >= 0 and len(ways) > 1 else []
    guess = int(bool(part) and not sure)
    known.add({ja: english}, [who] if who else [], card["type"], gender, {part: sound} if sound and part else {}, bool(guess))
    head = next(iter(same["names"])) if same else ""  # the name they were first met with
    if same:
        known.join(ja, head)
    result = {"ja": ja, "who": who, "en": english, "type": card["type"], "kind": kind, "gender": gender, "read": sound if part == ja or not sound else f"{part} {sound}", "guess": guess, "choices": choices, "same": head,
              "unread": part if unread else ""}
    log.append({"decided": [{**{k: v for k, v in result.items() if v and k != "choices"}, "asked": asked}], "model": "Gemma"})
    return result


def as_plamo_reads(engine, unread, known, words, say):
    """PLaMo's English for the names that no dictionary has: of 20 made-up ones it read 15 right, and Gemma 4. unread: [(name, the part
    that is read, Gemma's English)]. known: [(name, English)] of the book. The short ones come first, and it sees those it has done, so
    that 栗島 is the same in 栗島家. Returns {name: [[where from, English]]}, the best first."""
    flat = lambda text: re.sub(r"o[uo]|uu", lambda m: m[0][0], re.sub(r"[^a-z]", "", text.lower()))
    ways, done = {}, []
    for ja, part, gemma in sorted(unread, key=lambda name: len(name[0])):
        said = engine.translate_scene([ja], "", [*(k for k in known if k[0] not in {n for n, _, _ in unread}), *done], done[-12:], say)[0]
        said = said.translate(str.maketrans("āīūēōĀĪŪĒŌ", "aiueoAIUEO")).strip(" .\"“”")
        readings = [[r, words.english(part, r)] for r in words.readings(part, 200)]
        heard = lambda en: next((way for way in readings if flat(way[1]) in flat(en)), None)  # no kanji is left out
        both = [["PLaMo", said]] if said and len(said) <= 60 and not JAPANESE.search(said) else []
        both += [["Gemma", gemma]] if gemma and gemma not in (said for _, said in both) else []
        both.sort(key=lambda way: not heard(way[1]))
        if both and (way := heard(both[0][1])) and re.search(rf"(?<!\w){re.escape(way[1])}(?!\w)", both[0][1], re.I):  # the same with other readings
            both += [[r, re.sub(rf"(?<!\w){re.escape(way[1])}(?!\w)", en, both[0][1], flags=re.I)] for r, en in readings[:3] if en != way[1]]
        different = {}
        for way in both:
            different.setdefault(way[1], way)
        ways[ja] = list(different.values())[:MOST]
        if ways[ja]:
            done.append((ja, ways[ja][0][1]))
    return ways


def save_readings(data, book, unread, ways):
    """Put them in the book, if the user hasn't changed or accepted the name meanwhile. Suggested names with it in them follow."""
    db = sqlite3.connect(data / "library.db", timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            for ja, _, gemma in unread:
                if ways.get(ja) and db.execute("UPDATE entry SET en = ?, choices = ? WHERE book_id = ? AND ja = ? AND en = ? AND guess = 1 AND status = 'proposed'", (
                        ways[ja][0][1], json.dumps(ways[ja], ensure_ascii=False) if len(ways[ja]) > 1 else "", book, ja, gemma)).rowcount and gemma:
                    word = re.compile(rf"(?<!\w){re.escape(gemma)}(?!\w)")
                    for e in db.execute("SELECT id, en, choices FROM entry WHERE book_id = ? AND ja != ? AND ja LIKE ? AND status = 'proposed'", (book, ja, f"%{ja}%")).fetchall():
                        db.execute("UPDATE entry SET en = ?, choices = ? WHERE id = ?", (word.sub(lambda _: ways[ja][0][1], e["en"]), word.sub(lambda _: ways[ja][0][1], e["choices"]), e["id"]))
    finally:
        db.close()


def save_names(data, book, found, whole, read, chapter):
    """Put the names in the book. That two of them are one person or place is only suggested."""
    first = lambda ja: next((around(line, ja) for line in whole if ja in line), "")
    db = sqlite3.connect(data / "library.db", timeout=30)
    try:
        with db:
            for n in found:
                db.execute("INSERT OR IGNORE INTO entry (book_id, ja, en, guess, choices, who, kind, gender, from_chapter, quote, note, found_chapter, type, status) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'proposed')", (
                               book, n["ja"], n["en"], n["guess"], json.dumps(n["choices"], ensure_ascii=False) if n["choices"] else "", n["who"], n["kind"], n["gender"], chapter if n["gender"] != "unknown" else 1, first(n["ja"]), f"Read {read[n['ja']]} in the book" if n["ja"] in read else "",
                               chapter, n["type"]))
    finally:
        db.close()
    suggest(data, book, [("link", n["ja"], n["same"], first(n["ja"]), chapter) for n in found if n["same"]])


def save_news(data, book, chapter_id, chapter, news):
    """What a page added to the cards of names the book had already. What the user decided stays: for those it is only suggested."""
    first = lambda sheet: next(iter(sheet["names"]))
    with store(data) as db:
        db.executemany("INSERT INTO says (book, chapter_id, line, about, says) VALUES (?,?,?,?,?)", [(book, chapter_id, card["line"], first(sheet), card["says"]) for sheet, card in news if card["says"]])
    db = sqlite3.connect(data / "library.db", timeout=30)
    try:
        with db:
            for sheet, card in news:
                if sheet["type"] == "can't tell" != card["type"]:
                    db.execute("UPDATE entry SET type = ?, kind = ? WHERE book_id = ? AND ja = ? AND type = 'can''t tell' AND status = 'proposed'", (card["type"], TYPES[card["type"]], book, first(sheet)))
                if card["type"] == "person" and sheet["gender"] == "unknown" != card["gender"]:
                    db.execute("UPDATE entry SET gender = ?, from_chapter = ? WHERE book_id = ? AND ja = ? AND kind = 'character' AND gender = 'unknown' AND status = 'proposed'",
                               (card["gender"], chapter, book, first(sheet)))
    finally:
        db.close()
    suggest(data, book, [("link", first(sheet), card["same"], card["says"], chapter) for sheet, card in news if card["same"]]
            + [("gender", first(sheet), card["gender"], card["says"], chapter) for sheet, card in news
               if sheet["status"] == "approved" and card["type"] == "person" and sheet["gender"] == "unknown" != card["gender"]])


def says_about(data, book, names):
    """What the pages added to a card, in order: [{id, chapter, says}]"""
    with store(data) as db:
        return [dict(r) for r in db.execute(
            f"SELECT s.id, s.says, c.chapter FROM says s JOIN (SELECT DISTINCT chapter_id, chapter FROM text WHERE book = ?) c ON c.chapter_id = s.chapter_id "
            f"WHERE s.book = ? AND s.about IN ({','.join('?' * len(names))}) ORDER BY c.chapter, s.line, s.id", (book, book, *names))]


def rewrite(data, book, old, new, swap):
    """The Japanese of a name was corrected. swap does that in a text."""
    with store(data) as db:
        for table, columns in (("says", ("about",)), ("note", ("about", "other", "whose"))):
            for column in columns:
                db.execute(f"UPDATE {table} SET {column} = ? WHERE book = ? AND {column} = ?", (new, book, old))
            for r in db.execute(f"SELECT id, says FROM {table} WHERE book = ? AND says LIKE ?", (book, f"%{old}%")).fetchall():
                db.execute(f"UPDATE {table} SET says = ? WHERE id = ?", (swap(r["says"]), r["id"]))
        for r in db.execute("SELECT first, teller FROM people WHERE book = ? AND teller LIKE ?", (book, f"%{old}%")).fetchall():
            db.execute("UPDATE people SET teller = ? WHERE book = ? AND first = ?", (json.dumps([new if ja == old else ja for ja in json.loads(r["teller"])], ensure_ascii=False), book, r["first"]))
        for b in db.execute("SELECT chapter_id, first, lines FROM brief WHERE book = ?", (book,)).fetchall():
            lines = [{**l, "text": swap(l["text"]), **({"about": new} if l.get("about") == old else {})} for l in json.loads(b["lines"])]
            db.execute("UPDATE brief SET lines = ? WHERE book = ? AND chapter_id = ? AND first = ?", (json.dumps(lines, ensure_ascii=False), book, b["chapter_id"], b["first"]))


def drop_says(data, says_id):
    with store(data) as db:
        db.execute("DELETE FROM says WHERE id = ?", (says_id,))


# ---------- what the user has decided ----------

def decisions_of(data, book):
    """Spelling, he or she, who is the same person, and the user's own notes. What is only suggested counts too, until the user
    changes it."""
    with library(data) as db:
        sheets = load_entries(db, book, "any")
        names, english = {}, {}
        for r in db.execute("SELECT id, ja, en, aliases, main FROM entry WHERE book_id = ?", (book,)):
            names[r["id"]], english[r["id"]] = r["ja"], dict(pairs(r["aliases"])).get(r["main"]) or r["en"]
        relations = db.execute("SELECT r.* FROM relation r JOIN entry e ON e.id = r.entry_id JOIN entry o ON o.id = r.other_id "
                               "WHERE e.book_id = ? AND 'rejected' NOT IN (e.status, o.status) ORDER BY r.id", (book,)).fetchall()
    known = {}  # only told when both are there
    for r in relations:
        known.setdefault(r["entry_id"], []).append({"text": f"{english[r['entry_id']]} is {english[r['other_id']]}’s {r['text']}", "from": r["from_chapter"], "until": None,
                                                    "only_with": True, "with": names[r["other_id"]]})
    return [{"names": [[e["ja"], e["en"]], *([ja, en] for ja, en in pairs(e["aliases"]) if ja != e["ja"])], "kind": e["kind"],
             "fixed": bool(e["fixed"]), "gender": e["gender"], "from": e["from_chapter"], "meaning": e["note"] if e["kind"] == "slang" else "",
             "notes": [{"text": f["text"], "from": f["from_chapter"], "until": f["until_chapter"], "only_with": f["other"] is not None,
                        "with": names.get(f["other"], "")} for f in e["facts"] if not f["gemma"]] + known.get(e["id"], [])} for e in sheets]


def mentioned(decisions, text):
    """The decisions whose names are in the text, with the name it uses. A name inside a longer one doesn't count."""
    found, left = {}, text
    for ja, i in sorted(((ja, i) for i, d in enumerate(decisions) for ja, _ in d["names"]), key=lambda p: -len(p[0])):
        if ja in left:
            left = left.replace(ja, "\0")
            found.setdefault(i, ja)
    return [(decisions[i], ja) for i, ja in sorted(found.items())]


def decided(decisions, text, nearby, chapter):
    """What the user's decisions say about this text: (statements to tell, statements kept for later)."""
    here, told, later = mentioned(decisions, text), [], []
    around = {ja for d, _ in mentioned(decisions, text + "\n" + nearby) for ja, _ in d["names"]}
    for d, ja in here:
        en = dict(map(tuple, d["names"]))[ja] or d["names"][0][1] or ja
        if not d["fixed"] and d["kind"] != "character" and en != ja:
            told.append(f"{ja} means something like “{en}”{' (' + d['meaning'] + ')' if d.get('meaning') else ''}. Word it to fit each sentence.")
        if d["gender"] in ("female", "male"):
            line = f"{en} is {'a woman (she/her)' if d['gender'] == 'female' else 'a man (he/him)'}."
            (told if d["from"] <= chapter else later).append(line)
        for note in d["notes"]:
            line = sentence(note["text"]) if en.lower() in note["text"].lower() else f"{en}: {sentence(note['text'])}"
            if note["from"] > chapter:
                later.append(f"From chapter {note['from']}: {line}")
            elif (not note["until"] or chapter <= note["until"]) and (not note["only_with"] or note["with"] in around):
                told.append(line)
    return told, later


def spellings(decisions):
    return [(ja, en) for d in decisions if d["fixed"] for ja, en in d["names"] if en]


def settled(decisions, unit_text, before_text, chapter):
    """What the user decided about the people around this scene that Gemma relies on. Not the spelling, which only PLaMo needs."""
    found = []
    for d, _ in mentioned(decisions, unit_text + "\n" + before_text):
        about = [d["gender"]] if d["gender"] != "unknown" and d["from"] <= chapter else []
        about += [n["text"] for n in d["notes"] if n["from"] <= chapter and (not n["until"] or chapter <= n["until"])]
        about += sorted(ja for ja, _ in d["names"]) if len(d["names"]) > 1 else []
        if about:
            found.append(about)
    return json.dumps(sorted(found), ensure_ascii=False)


def edits_of(data, chapter_id):
    """{line: English} of the lines the user edited."""
    with library(data) as db:
        return {r["position"]: r["en"] for r in db.execute("SELECT position, en FROM line WHERE chapter_id = ? AND edited = 1 AND en != ''", (chapter_id,))}


# ---------- the memory, as seen from one scene ----------

class Memory:
    """The book before a scene, and nothing after it. The Japanese is the evidence. Notes only help to find it."""

    def __init__(self, db, book, text, first, decisions):
        self.text, self.first = text, first
        self.scenes = [(a, min(b, first - 1)) for a, b in scenes_of(db, book, text) if a < first]
        parts = db.execute("SELECT * FROM part WHERE book = ? AND last < ? ORDER BY first", (book, first)).fetchall()
        notes = [dict(r) for r in db.execute("SELECT * FROM note WHERE book = ? AND n < ? AND status IN ('supported', 'doubtful', 'unknown') ORDER BY n, id", (book, first))]
        self.lines = [" ".join(p["line"] for p in parts if a <= p["first"] <= b) for a, b in self.scenes]
        self.notes = [[n for n in notes if a <= n["n"] <= b] for a, b in self.scenes]
        self.japanese = [joined(text[a:b + 1]) for a, b in self.scenes]
        self.pairs = [Counter(t[i:i + 2] for i in range(len(t) - 1)) for t in self.japanese]
        self.in_scenes = Counter(pair for counts in self.pairs for pair in counts)
        self.average = sum(sum(c.values()) for c in self.pairs) / max(1, len(self.pairs))
        # Who is the same person. Names the user joined count once the reader has met both.
        whole = "\n".join(self.japanese)
        self.same = [{ja for ja, _ in d["names"] if ja in whole} for d in decisions if len(d["names"]) > 1]
        for own in self.notes:
            links = [n for n in own if n["kind"] == "same person" and n["status"] == "supported" and n["other"]]
            self.same += [{n["about"], n["other"]} for n in links if n["everywhere"]]
            for n in own:  # a description means somebody only in its own scene
                n["also"] = {l["other"] for l in links if l["about"] == n["about"]}

    def names(self, word):
        """This name and the others the same person has."""
        found, before = {word}, None
        while found != before:
            before = set(found)
            for group in self.same:
                if group & found:
                    found |= group
        return found

    def note(self, n):
        return f"note on {n['about']}: {n['says']}" + ("" if n["whose"].lower() in ("", "narration") else f" (according to {n['whose']})") \
            + {"doubtful": " (doubtful)", "unknown": " (not known in that scene)"}.get(n["status"], "")

    def search(self, words):
        """The scenes that fit best, each as the stretch of Japanese that matters."""
        terms = self.terms(words)
        scores = []
        for i, text in enumerate(self.japanese):
            score, length = 0, sum(self.pairs[i].values())
            for term in terms:
                exact = text.count(term)
                rare = math.log(1 + len(self.scenes) / (1 + sum(term in t for t in self.japanese))) if exact else 0
                score += 3 * rare * min(exact, 3) + (1 if exact else 0)
                for k in range(len(term) - 1):
                    pair = term[k:k + 2]
                    times = self.pairs[i][pair]
                    if times:
                        idf = math.log(1 + (len(self.scenes) - self.in_scenes[pair] + .5) / (self.in_scenes[pair] + .5))
                        score += idf * times * 2.2 / (times + 1.2 * (.25 + .75 * length / self.average))
                low = term.lower()
                score += 1 if low in self.lines[i].lower() else 0
                for n in self.notes[i]:
                    if low in n["says"].lower() or term in n["about"] or term in n["also"]:
                        score += (1 if n["status"] == "supported" else .4) * (2 if n["kind"] != "event" else .5)
            if score:
                scores.append((score, i))
        best = [i for _, i in sorted(scores, key=lambda s: (-s[0], -s[1]))[:3]]
        # Where a name first appears is often where the person is introduced.
        first = next((i for i, t in enumerate(self.japanese) if terms and terms[0] in t), None)
        if first is not None and first not in best:
            best.append(first)
        return [self.stretch(i, terms, 500) for i in best]

    def terms(self, words):
        asked = [t for t in re.split(r"[\s、,，・/／]+", plain(words)) if t]
        return list(dict.fromkeys([*asked, *(name for t in asked for name in sorted(self.names(t)))]))

    def stretch(self, i, terms, characters):
        """As much of a scene as fits, around the line that matches best."""
        a, b = self.scenes[i]
        fitting = [n for n in self.notes[i] if any(t in n["about"] or t in n["also"] or t.lower() in n["says"].lower() for t in terms)]
        fitting.sort(key=lambda n: (n["status"] != "supported", n["kind"] == "event"))
        noted = Counter(n["n"] for n in fitting if n["kind"] != "event")
        value = lambda l: sum(3 * (t in l["ja"]) + sum(t[k:k + 2] in l["ja"] for k in range(len(t) - 1)) / len(t) for t in terms) + 2 * bool(noted[l["n"]])
        middle = max(self.text[a:b + 1], key=value)["n"] if terms else a
        low = high = middle
        room = characters - len(self.text[middle]["ja"])
        while room > 0 and (low > a or high < b):
            for n in (low - 1, high + 1):
                if a <= n <= b and not low <= n <= high:
                    room -= len(self.text[n]["ja"])
                    if room >= 0:
                        low, high = min(low, n), max(high, n)
        return {"scene": i + 1, "low": low, "high": high, "best": middle, "notes": fitting[:4]}

    def written(self, block):
        lines = self.text[block["low"]:block["high"] + 1]
        return (f"Scene {block['scene']} (chapter {lines[0]['chapter']})" + "".join(f"\n   {self.note(n)}" for n in block["notes"])
                + "\n" + show(lines))


# ---------- 2. research, when the user asks for it ----------

def units_of(db, book, text, chapter_id):
    """The scenes of the chapter, in parts that Gemma can work on together with what it finds."""
    found = []
    for first, last in scenes_of(db, book, text):
        own = [l for l in text[first:last + 1] if l["chapter_id"] == chapter_id]
        if any(JAPANESE.search(l["ja"]) for l in own):
            found += split(own, UNIT)
    return found


def needs_again(brief, unit, text, decisions):
    """Whether a brief was written with something that is different now."""
    return bool(brief["stale"]) or brief["settled"] is not None and brief["settled"] != settled(
        decisions, joined(unit), joined(just_before(text, unit[0]["n"])), unit[0]["chapter"])


class View:
    """A scene as Gemma gets it: the user's decisions about the names in it, the text before it, and the scene."""

    def __init__(self, memory, text, unit, decisions, story, edits, cards=""):
        self.memory, self.text, self.unit, self.decisions, self.edits = memory, text, unit, decisions, edits
        self.before, self.chapter = just_before(text, unit[0]["n"]), unit[0]["chapter"]
        self.scene_text, self.before_text = joined(unit), joined(self.before)
        both = self.before_text + "\n" + self.scene_text
        told, _ = decided(decisions, both, "", self.chapter)
        written = [f"{ja} is written “{en}”." for ja, en in spellings(decisions) if ja in both]
        met = "\n".join([*memory.japanese, self.scene_text])
        same = [" and ".join(names) + f" are names of the same {'person' if d['kind'] == 'character' else 'thing'}." for d in decisions for names in [[ja for ja, _ in d["names"] if ja in met]]
                if len(names) > 1 and any(ja in both for ja in names)]
        self.known = "\n".join(([story] if story else []) + written + same + told)
        self.shown = ((f"The user's decisions, which are always right:\n{self.known}\n\n" if self.known else "")
                      + (f"Notes on the names, which may be incomplete:\n{cards}\n\n" if cards else "")
                      + (f"Just before the scene:\n{show(self.before)}\n\n" if self.before else "") + f"The scene:\n{show(unit)}\n\n"
                      + ("The user translated these lines of it, and is right about what they mean:\n"
                         + "\n".join(f"{n}: {en}" for n, en in edits.items()) + "\n\n" if edits else ""))


def questions_of(engine, page, about, say):
    """What to find out, if the user didn't say. Often nothing."""
    said = plain_answer(engine, page + f"What would a translator have to know to get this {about} right that isn't said here? Write up to three short questions, one "
                        "on each line. If nothing is missing, write: nothing.", 150, say)
    lines = [re.sub(r"^[\s\-*•\d.):]+", "", line).strip() for line in said.splitlines()]
    return [line for line in dict.fromkeys(lines) if len(line) > 3 and not re.match(r"(nothing|none|no\b)", line, re.I)][:3]


def look_up(worker, data, book, text, unit, decisions, story, log, comment="", focus=None, english=None):
    """Research a scene, or one line of it, because the user asked for it. Small questions, one after the other; the app searches
    and keeps the thread. comment: what the user wants to know. focus: the number of the line. english: {line number: its English}.
    Returns what was found out: told if a Japanese line shows it, unsure if not. What is shown goes into the profiles."""
    engine, step, english = worker.engine, Step(worker, "Researching"), english or {}
    step.load("Gemma")
    step.at("")
    with store(data) as db:
        memory = Memory(db, book, text, unit[0]["n"], decisions)
        point = db.execute("SELECT line FROM point WHERE book = ? AND first = ? AND line != ''", (book, unit[0]["n"])).fetchone()
    view = View(memory, text, unit, decisions, story, {}, cards_for(data, book, joined(just_before(text, unit[0]["n"])) + "\n" + joined(unit), unit[0]["chapter"]))
    page, about = view.shown, "scene"
    if focus is not None:
        page, about = page + f"The line this is about:\n{focus}: {text[focus]['ja']}\n" + (f"Its English now: {english[focus]}\n" if english.get(focus) else "") + "\n", "line"
    asked = [comment] if comment else [point["line"]] if point and focus is None else questions_of(engine, page, about, step.say_loading)
    log.append({"questions": asked, "model": "Gemma"})
    names, found = [ja for d in decisions for ja, _ in d["names"]], []
    for question in asked:
        step.at("")
        blocks = []
        if memory.scenes:
            said = plain_answer(engine, page + f"Question: {question}\n\nWhich words would you look for in the earlier chapters of the novel to answer it? Write up to "
                                "three words in Japanese, as they would be in the text.", 40, step.say_loading)
            words = " ".join(dict.fromkeys([*re.findall(r"[ぁ-ヺー\u3400-\u9fff々・]+", plain(said)), *(ja for ja in names if ja in question)][:5]))
            blocks = memory.search(words) if words else []
            log.append({"round": 1, "did": f"searched for {words}", "words": words, "blocks": [
                {"chapter": text[b["best"]]["chapter"], "line": text[b["best"]]["line"], "ja": text[b["best"]]["ja"], "low": b["low"], "high": b["high"], "used": False} for b in blocks]})
        passages = "\n\n".join(show(text[b["low"]:b["high"] + 1]) for b in blocks)
        material = (f"Earlier in the novel:\n{passages}\n\n" if passages else "") + page
        answer, _ = one_answer(engine, material + f"Question: {question}\n\nAnswer it in one short sentence in English, only from the Japanese lines above. Leave names in "
                               "Japanese. If they don't answer it, write: no.", 90, lambda a: a, "One short sentence, or: no.", step.say_loading)
        if not answer or re.match(r"no\b[.!, ]*($|the|they|there|it)", answer, re.I):
            log.append({"open": question})
            continue
        shown = {n for b in blocks for n in range(b["low"], b["high"] + 1)} | {l["n"] for l in view.before + unit}
        proof, _ = one_answer(engine, material + f"Somebody says: {answer}\n\nWhich line shows it? Answer with its number, or 0 if none does.", 8,
                              lambda a: next((int(n) for n in re.findall(r"\d+", a) if int(n) in shown or int(n) == 0 and 0 not in shown), None), "Only the number.", step.say_loading)
        proven = proof is not None and proof in shown and bool(JAPANESE.search(text[proof]["ja"]))
        about_whom = [ja for ja in sorted(names, key=len, reverse=True) if ja in answer]
        about_whom = [ja for ja in about_whom if not any(ja != other and ja in other for other in about_whom)]
        about_whom.sort(key=answer.find)
        found.append({"kind": "found", "about": about_whom[0] if about_whom else "", "text": answer, "pronoun": "none", "basis": "quote", "n": proof if proven else None,
                      "quote": text[proof]["ja"] if proven else "", "status": "told" if proven else "unsure", "why": "" if proven else "No Japanese line was found that shows it",
                      "from_line": proof if proven and unit[0]["n"] < proof <= unit[-1]["n"] else 0, "note": None})
        for entry in log:
            for b in entry.get("blocks", []):
                b["used"] = b["used"] or proven and b["low"] <= proof <= b["high"]
        if proven and about_whom:
            with store(data) as db:
                same = db.execute("SELECT id FROM note WHERE book = ? AND about = ? AND says = ? AND status != 'rejected'", (book, about_whom[0], answer)).fetchone()
                found[-1]["note"] = same["id"] if same else db.execute(
                    "INSERT INTO note (book, first, last, about, says, kind, whose, quote, n, status, other) VALUES (?,?,?,?,?,?,'narration',?,?,'supported',?)", (
                        book, unit[0]["n"], unit[-1]["n"], about_whom[0], answer, "relationship" if len(about_whom) > 1 else "who someone is",
                        text[proof]["ja"][:120], proof, about_whom[1] if len(about_whom) > 1 else "")).lastrowid
    log.append({"concluded": True})
    return found


def save_findings(data, book, unit, found, log):
    """What was found out for a scene, together with what an earlier search found. The mark of an open point goes."""
    chapter_id, first, last = unit[0]["chapter_id"], unit[0]["n"], unit[-1]["n"]
    with store(data) as db:
        before = db.execute("SELECT lines FROM brief WHERE book = ? AND chapter_id = ? AND first = ?", (book, chapter_id, first)).fetchone()
        lines = [l for l in json.loads(before["lines"]) if l["text"] not in {f["text"] for f in found}] if before else []
        db.execute("INSERT OR REPLACE INTO brief (book, chapter_id, first, last, lines, log, used) VALUES (?,?,?,?,?,?,'{}')", (
            book, chapter_id, first, last, json.dumps(lines + found, ensure_ascii=False), json.dumps(log, ensure_ascii=False)))
        db.execute("INSERT OR REPLACE INTO point VALUES (?,?,?,'')", (book, first, last))


def refreshed(data, book, chapter_id, first):
    """The scene was translated again, so nothing is waiting for that any more."""
    with store(data) as db:
        db.execute("UPDATE brief SET stale = 0, settled = NULL WHERE book = ? AND chapter_id = ? AND first = (SELECT n FROM text WHERE book = ? AND chapter_id = ? AND line = ?)",
                   (book, chapter_id, book, chapter_id, first))


def open_points(worker, data, book, text, chapter_id, decisions, story, on_scene):
    """After a chapter is translated: what each scene leaves open, in one sentence, so that the user knows where to look."""
    with store(data) as db:
        done = {r["first"] for r in db.execute("SELECT first FROM point WHERE book = ? UNION SELECT first FROM brief WHERE book = ?", (book, book))}
        units = [u for u in units_of(db, book, text, chapter_id) if u[0]["n"] not in done]
    step = Step(worker, "Looking for open points", len(units))
    for unit in units:
        worker.give_way()
        on_scene(unit[0]["line"])
        step.load("Gemma")
        step.at("")
        with store(data) as db:
            view = View(Memory(db, book, text, unit[0]["n"], decisions), text, unit, decisions, story, {})
        said = plain_answer(worker.engine, view.shown + "Is there something the translator of this scene had to guess because it isn't said, such as who speaks or who is meant? Write it "
                            "as one short question. If there is nothing, write: nothing.", 70, step.say_loading)
        said = " ".join(said.split())
        with store(data) as db:
            db.execute("INSERT OR REPLACE INTO point VALUES (?,?,?,?)", (book, unit[0]["n"], unit[-1]["n"], "" if re.match(r"(nothing|no\b|none)", said, re.I) else said))
        step.finished(1)
        worker.changed()


def points_of(data, book):
    with store(data) as db:
        return {r["first"]: r["line"] for r in db.execute("SELECT first, line FROM point WHERE book = ? AND line != ''", (book,))}


def looked_for_points(data, book, first):
    """Whether the scene that begins here was looked at for what it leaves open, or researched."""
    with store(data) as db:
        return bool(db.execute("SELECT 1 FROM point WHERE book = ? AND first = ? UNION SELECT 1 FROM brief WHERE book = ? AND first = ?", (book, first, book, first)).fetchone())


NOTE_KINDS = ("who someone is", "relationship", "way of speaking", "event", "same person")
NOTE = dict(about=TEXT, kind=one_of(*NOTE_KINDS), says=TEXT, other=TEXT, whose=TEXT, line=NUMBER, quote=TEXT, known=one_of("yes", "no"))
NOTE_FIELDS = (
    "- about: the person, place or thing, in Japanese, exactly as this scene calls it\n"
    f"- kind: {', '.join(NOTE_KINDS)}\n"
    "- says: one plain English statement. Write names in Japanese characters, as in the text\n"
    "- other: for same person, the other name. For relationship and way of speaking, the person it is with. In Japanese. Otherwise empty\n"
    "- whose: narration, or in Japanese the character who says or believes it\n"
    "- line: the number of the line of this scene that shows it\n"
    "- quote: the Japanese words that show it, copied exactly from that line\n"
    "- known: yes, or no if the note says what can't be told yet, such as who somebody is\n\n")


def checked_by_code(notes, view):
    """The quote must be in the scene, and the person must be mentioned there or just before. The rest is Gemma's to judge."""
    checked, seen = [], simple(view.before_text + view.scene_text)[0]
    for note in notes:
        about, other = plain(note["about"]).strip(), plain(note["other"]).strip()
        places = find_quote(note["quote"], view.unit)
        n = min(places, key=lambda p: abs(p - note["line"])) if places else None
        if not note["says"].strip() or not about:
            continue
        names = {ja for d in view.decisions for ja, _ in d["names"]}
        reason = "the quote is not in the scene" if n is None else "the scene doesn't mention them by that name" if simple(about)[0] not in seen else ""
        link = note["kind"] == "same person"
        if link and (not other or other == about):
            continue
        checked.append({"about": about, "says": " ".join(note["says"].split()), "kind": note["kind"], "whose": plain(note["whose"]).strip(),
                        "quote": plain(note["quote"]).strip(), "n": n if n is not None else view.unit[0]["n"], "other": other if link or note["kind"] in ("relationship", "way of speaking") and other != about and simple(other)[0] in seen else "",
                        "everywhere": int(link and about in names and other in names),
                        "status": "doubtful" if reason else "unknown" if note["known"] == "no" else "new", "reason": reason})
    return checked


def check_notes(engine, view, passages, notes, say):
    """A fresh look at each note, without what Gemma concluded before, so that it doesn't just agree with itself."""
    waiting = [n for n in notes if n["status"] == "new"]
    for i in range(0, len(waiting), CHECK_NOTES):
        group = waiting[i:i + CHECK_NOTES]
        listed = "\n".join(f"{k}. About {n['about']} (line {n['n']}, {n['kind']}, according to {n['whose'] or 'narration'}): {n['says']}" for k, n in enumerate(group, 1))
        try:
            answer = ask(engine, "Gemma", (
                "Somebody took notes on a scene of a Japanese novel. Check each note against the Japanese.\n\n" + passages + view.shown
                + "For each note ask: does the text, taken as a whole, say this about this very person or thing? Answer yes only if it does. "
                "Answer no if the text says something else, or says it about somebody else, or if it is only a topic they mention. Answer "
                "unclear if the text leaves it open. When a character says or believes it, the question is whether they do, not whether it "
                f"is true.\n\nThe notes:\n{listed}\n\nGive the number of each note and the answer.\n\nThe form of the answer:\n" + '{"answers": [{"note": 1, "answer": "yes"}]}'),
                thing(answers=list_of(thing(note=NUMBER, answer=one_of("yes", "no", "unclear")), CHECK_NOTES + 5)), 900, say)
            said = {a["note"]: a["answer"] for a in answer["answers"]}
        except Unreadable:
            said = {}
        for k, note in enumerate(group, 1):
            verdict = said.get(k, "no answer")
            note.update(status="supported" if verdict == "yes" else "doubtful", reason="" if verdict == "yes" else f"Gemma: {verdict}")
    return notes


def save_notes(data, book, unit, scene, notes, problem=""):
    first, last = unit[0]["n"], unit[-1]["n"]
    with store(data) as db:
        if scene or problem:
            db.execute("INSERT OR REPLACE INTO part VALUES (?,?,?,?,?)", (book, first, last, scene, problem))
        db.executemany("INSERT INTO note (book, first, last, about, says, kind, whose, quote, n, status, reason, other, everywhere) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (book, first, last, *(n[k] for k in ("about", "says", "kind", "whose", "quote", "n", "status", "reason", "other", "everywhere"))) for n in notes])
    suggest(data, book, [("link", n["about"], n["other"], n["quote"], unit[0]["chapter"]) for n in notes if n["everywhere"] and n["status"] == "supported"])


# ---------- 3. what the user edited ----------

def suggest(data, book, items):
    """Suggestions for the Names page: (kind, Japanese name, value, reason, chapter). One that was made before, also if it
    was ignored, isn't made again. A link never holds anything up."""
    decisions = decisions_of(data, book)
    by_name, made = {ja: d for d in decisions for ja, _ in d["names"]}, 0
    db = sqlite3.connect(data / "library.db", timeout=30)
    try:
        with db:
            for kind, ja, value, reason, chapter in items:
                d = by_name.get(ja)
                if kind == "link" and (not d or value not in by_name or by_name[value] is d) or kind in ("gender", "note") and not d \
                        or kind == "gender" and d["gender"] == value or kind == "spelling" and d and dict(map(tuple, d["names"]))[ja] == value:
                    continue
                made += db.execute("INSERT OR IGNORE INTO suggestion (book_id, kind, ja, value, reason, chapter) VALUES (?,?,?,?,?,?)", (book, kind, ja, value, reason, chapter)).rowcount
    finally:
        db.close()
    return made


def learn(worker, data, book, text, chapter_id, line, story):
    """The user wants a corrected line to count for the rest of the book: correct the notes on its scene, and suggest what
    looks like a rule. Returns what was suggested or noted."""
    with store(data) as db:
        versions = {(r["chapter_id"], r["line"]): r["researched"] for r in db.execute("SELECT * FROM version WHERE book = ?", (book,))}
    with library(data) as db:
        comments = {(r["chapter_id"], r["position"]): r["comment"] for r in db.execute(
            "SELECT chapter_id, position, comment FROM line WHERE comment != '' AND chapter_id = ?", (chapter_id,))}
    fresh = {chapter_id: {line: edits_of(data, chapter_id)[line]}}
    find_scenes(worker, data, book, text, last_line(text, chapter_id))
    results = []
    jobs = []
    with store(data) as db:
        for chapter_id, lines in fresh.items():
            for unit in units_of(db, book, text, chapter_id):
                own = {l["n"]: lines[l["line"]] for l in unit if l["line"] in lines}
                if own:
                    jobs.append((chapter_id, unit, own))
    step = Step(worker, "Learning from your correction", len(jobs))
    step.load("Gemma")
    decisions = decisions_of(data, book)
    for chapter_id, unit, own in jobs:
        step.at("")
        edits = edits_of(data, chapter_id)
        with store(data) as db:
            memory = Memory(db, book, text, unit[0]["n"], decisions)
            notes = [dict(r) for r in db.execute("SELECT * FROM note WHERE book = ? AND n BETWEEN ? AND ? AND status != 'rejected' ORDER BY n, id", (book, unit[0]["n"], unit[-1]["n"]))]
        view = View(memory, text, unit, decisions, story, {l["n"]: edits[l["line"]] for l in unit if l["line"] in edits})
        changed = "\n".join(f"{n}: {text[n]['ja']}\n   before: {versions.get((chapter_id, text[n]['line'])) or '(unknown)'}\n   now: {en}"
                            + (f"\n   the user's comment: {comments[(chapter_id, text[n]['line'])]}" if (chapter_id, text[n]["line"]) in comments else "")
                            for n, en in own.items())
        try:
            answer = ask(worker.engine, "Gemma", (
                "The user of a translation corrected its English. Find out what follows from that.\n\n" + view.shown + f"What the user changed:\n{changed}\n\n"
                + ("Notes that were taken on this scene:\n" + "\n".join(f"{i}. {n['about']}: {n['says']}" for i, n in enumerate(notes, 1)) + "\n\n" if notes else "")
                + "Give:\n"
                "- wrong: the numbers of the notes that can't be true if the user is right. Usually none\n"
                "- notes: what the user's English shows about this scene that no note says yet, such as who really does or says something. "
                "Nothing if the user only worded a line better. For each:\n" + NOTE_FIELDS
                + "- rules: only what clearly holds for the whole book and not just for this line. Usually none. For each:\n"
                "  - kind: spelling (how a name or term is always written), gender (she or he), or note (such as how somebody always talks)\n"
                "  - about: the name or term, in Japanese, exactly as in the text\n"
                "  - value: the English spelling, or she or he, or for a note one short English sentence\n"
                "  - line: the number of the changed line it follows from\n\n"),
                thing(wrong=list_of(NUMBER, 30), notes=list_of(thing(**NOTE), 10),
                      rules=list_of(thing(kind=one_of("spelling", "gender", "note"), about=TEXT, value=TEXT, line=NUMBER), 5)), 2000, step.say_loading, [])
        except Unreadable:
            answer = {"wrong": [], "notes": [], "rules": []}
        new = check_notes(worker.engine, view, "", checked_by_code(answer["notes"], view), step.say_loading)
        save_notes(data, book, unit, "", new)
        wrong = {n["id"] for i, n in enumerate(notes, 1) if i in answer["wrong"]}
        with store(data) as db:
            for note in wrong:
                db.execute("UPDATE note SET status = 'rejected', reason = 'your edit says otherwise' WHERE id = ?", (note,))
            mark_users(db, book, wrong, unit[-1]["n"])
            db.executemany("INSERT OR REPLACE INTO edit VALUES (?,?,?,?)", [(book, chapter_id, text[n]["line"], en) for n, en in own.items()])
        rules = []
        for r in answer["rules"]:
            about, value = plain(r["about"]).strip(), " ".join(r["value"].split())
            value = {"she": "female", "he": "male"}.get(value.lower().strip(".")) if r["kind"] == "gender" else value
            if about and value and about in view.before_text + view.scene_text and (r["kind"] == "note" or not JAPANESE.search(value)):
                rules.append((r["kind"], about, value, own.get(r["line"]) or next(iter(own.values())), unit[0]["chapter"]))
        results += [r[1] for r in rules if suggest(data, book, [r])] + [n["about"] for n in new if n["status"] == "supported"]
        step.finished(1)
    return list(dict.fromkeys(results))


# ---------- 4. translation ----------

def pieces_of(unit, lines):
    """What PLaMo translates at once. A new piece starts where the scene reveals something, so that it isn't told before,
    and after a break the author marked."""
    cuts = {l["from_line"] for l in lines if l["status"] == "told" and l["from_line"]}
    cuts |= {l["n"] for l in unit if l["ja"].strip() and not JAPANESE.search(l["ja"])}
    cuts = sorted(cuts)
    japanese = [(l["n"], l["ja"]) for l in unit if JAPANESE.search(l["ja"])]
    for low, high in zip([0, *cuts], [*cuts, 10 ** 9]):
        group = [(n, ja) for n, ja in japanese if low <= n < high]
        if group:
            yield from cut_scene(group)


def context_for(first, unit_text, nearby, chapter, lines, decisions, story):
    genders = {ja: d["gender"] for d in decisions if d["gender"] != "unknown" for ja, _ in d["names"]}
    # He or she may have been decided after the brief was written, and the decision wins.
    against = lambda l: l["pronoun"] != "none" and l["about"] in genders and l["pronoun"] != {"female": "she", "male": "he"}[genders[l["about"]]]
    told = [sentence(in_english(l["text"], decisions)) for l in lines if l["status"] == "told" and l["from_line"] <= first and not against(l)]
    return "\n".join(dict.fromkeys(([story] if story else []) + decided(decisions, unit_text, nearby, chapter)[0] + told))


def learned(db, book, unit, decisions):
    """What the profiles hold about the people of a scene, with proof from before it. PLaMo is told, the latest if there is much."""
    names = {ja for d, _ in mentioned(decisions, joined(unit)) for ja, _ in d["names"]}
    rows = db.execute("SELECT about, says FROM note WHERE book = ? AND n < ? AND status = 'supported' AND kind IN ('who someone is', 'relationship', 'way of speaking') ORDER BY n",
                      (book, unit[0]["n"])).fetchall()
    return [in_english(sentence(r["says"]), decisions) for r in rows if r["about"] in names][-6:]


def in_english(text, decisions):
    """A sentence with Japanese names → with the English ones, for PLaMo."""
    for ja, en in sorted(((ja, en) for d in decisions for ja, en in d["names"] if en), key=lambda p: -len(p[0])):
        text = text.replace(ja, en)
    return text


def plan_of(data, book, decisions, story, chapter_id):
    """The scenes of a chapter in parts, each with what was found out about it and the pieces PLaMo translates, with what it is
    told now. found: what the profiles hold. It is told too, but a scene isn't out of date because there is more of it."""
    plan = []
    with store(data) as db:
        text = load_text(db, book)
        briefs = {(b["first"], b["last"]): b for b in db.execute("SELECT * FROM brief WHERE book = ? AND chapter_id = ?", (book, chapter_id))}
        units = units_of(db, book, text, chapter_id)
        known = [learned(db, book, unit, decisions) for unit in units]
    spelled = spellings(decisions)
    for unit, found in zip(units, known):
        b = briefs.get((unit[0]["n"], unit[-1]["n"]))
        lines, unit_text, nearby = json.loads(b["lines"]) if b else [], joined(unit), joined(just_before(text, unit[0]["n"]))
        pieces = []
        for piece in pieces_of(unit, lines):
            here = occurring([ja for ja, _ in spelled], "\n".join(ja for _, ja in piece))
            pieces.append({"lines": [text[n]["line"] for n, _ in piece], "terms": [[ja, en] for ja, en in spelled if ja in here], "found": found,
                           "context": context_for(piece[0][0], unit_text, nearby, unit[0]["chapter"], lines, decisions, story)})
        for l in lines:
            l["place"] = None if l["n"] is None else {"chapter": text[l["n"]]["chapter"], "line": text[l["n"]]["line"]}
        plan.append({"first": unit[0]["line"], "last": unit[-1]["line"], "start": unit[0]["n"], "lines": lines, "log": json.loads(b["log"]) if b else [],
                     "researched": bool(b), "problem": b["problem"] if b else "", "pieces": pieces, "again": bool(b) and needs_again(b, unit, text, decisions)})
    return plan


# ---------- what the app calls ----------

def last_line(text, chapter_id):
    """The last Japanese line of a chapter, or None if it has nothing to translate."""
    return max((l["n"] for l in text if l["chapter_id"] == chapter_id and JAPANESE.search(l["ja"])), default=None)


def save_version(data, book, chapter_id, which, lines):
    with store(data) as db:
        db.executemany(f"INSERT INTO version (book, chapter_id, line, {which}) VALUES (?,?,?,?) ON CONFLICT (book, chapter_id, line) DO UPDATE SET {which} = excluded.{which}",
                       [(book, chapter_id, line, en) for line, en in lines.items()])


def about(data, book, names):
    """What the story has shown about somebody: the notes on them, and those on others that say how they are related, in order, with the chapter and what they prove it with."""
    marks = ",".join("?" * len(names))
    with store(data) as db:
        return [dict(r) for r in db.execute(
            f"SELECT n.id, n.about, n.says, n.quote, n.kind, n.other, n.whose, n.status, n.reason, t.chapter, t.line FROM note n JOIN text t ON t.book = n.book AND t.n = n.n "
            f"WHERE n.book = ? AND (n.about IN ({marks}) OR n.other IN ({marks}) AND n.kind IN ('relationship', 'way of speaking')) AND n.status IN ('supported', 'doubtful', 'unknown', 'answered') AND n.kind != 'event' ORDER BY n.n, n.id", (book, *names, *names))]


def reject_note(data, note_id):
    """The user says a finding is wrong."""
    with store(data) as db:
        note = db.execute("SELECT * FROM note WHERE id = ?", (note_id,)).fetchone()
        if note:
            db.execute("UPDATE note SET status = 'rejected', reason = 'you said it is wrong' WHERE id = ?", (note_id,))
            for b in db.execute("SELECT chapter_id, first, lines FROM brief WHERE book = ?", (note["book"],)).fetchall():
                lines = json.loads(b["lines"])
                if any(l.get("note") == note_id for l in lines):
                    db.execute("UPDATE brief SET lines = ? WHERE book = ? AND chapter_id = ? AND first = ?", (
                        json.dumps([l for l in lines if l.get("note") != note_id], ensure_ascii=False), note["book"], b["chapter_id"], b["first"]))
            mark_users(db, note["book"], {note_id}, note["last"])


def names_trail(data, book, chapter_id):
    with store(data) as db:
        row = db.execute("SELECT log FROM trail WHERE book = ? AND chapter_id = ?", (book, chapter_id)).fetchone()
    return json.loads(row["log"]) if row else []


def take_names(data, book, chapter_id):
    """The names of a chapter are looked for again the next time. Returns how far it was, so that it can be put back."""
    with store(data) as db:
        taken = {"log": names_trail(data, book, chapter_id), "listed": names_listed(data, book, chapter_id),
                 "pages": [dict(r) for r in db.execute("SELECT * FROM page WHERE book = ? AND chapter_id = ?", (book, chapter_id))],
                 "says": [dict(r) for r in db.execute("SELECT * FROM says WHERE book = ? AND chapter_id = ?", (book, chapter_id))]}
        for table in ("listed", "trail", "page", "says"):
            db.execute(f"DELETE FROM {table} WHERE book = ? AND chapter_id = ?", (book, chapter_id))
    return taken


def put_names(data, book, chapter_id, taken):
    with store(data) as db:
        for table in ("listed", "trail", "page", "says"):
            db.execute(f"DELETE FROM {table} WHERE book = ? AND chapter_id = ?", (book, chapter_id))
        db.execute("INSERT INTO trail VALUES (?,?,?)", (book, chapter_id, json.dumps(taken["log"], ensure_ascii=False)))
        for table, rows in (("page", taken.get("pages", ())), ("says", taken.get("says", ()))):
            for row in rows:
                db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    if taken.get("listed", True):
        names_done(data, book, chapter_id)


KEPT = ("brief", "part", "note", "point", "people")


def take_research(data, book, text, chapter_id, unit=None):
    """Remove the research on a chapter, or on one scene of it, and return it, so that it can be put back. What later
    scenes wrote with its notes is marked."""
    own = [l["n"] for l in unit or text if l["chapter_id"] == chapter_id]
    if not own:
        return {}
    first, last, taken = own[0], own[-1], {}
    with store(data) as db:
        for table in KEPT:
            where = f"book = ? AND last >= ? AND first <= ?"
            taken[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE {where}", (book, first, last))]
            db.execute(f"DELETE FROM {table} WHERE {where}", (book, first, last))
        mark_users(db, book, {n["id"] for n in taken["note"]}, last)
    return taken


def put_rows(db, table, rows):
    for r in rows:
        db.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))


def put_research(data, book, text, chapter_id, taken):
    take_research(data, book, text, chapter_id)
    with store(data) as db:
        for table, rows in taken.items():
            put_rows(db, table, rows)


def forget_book(data, book):
    with store(data) as db:
        forget(db, book)


def rename(data, book, old, new):
    """A new spelling, also inside the briefs already written."""
    pattern = re.compile(r"(?<!\w)" + re.escape(old) + r"(?!\w)")
    with store(data) as db:
        for b in db.execute("SELECT chapter_id, first, lines FROM brief WHERE book = ?", (book,)).fetchall():
            lines = [{**l, "text": pattern.sub(lambda _: new, l["text"])} for l in json.loads(b["lines"])]
            db.execute("UPDATE brief SET lines = ? WHERE book = ? AND chapter_id = ? AND first = ?", (json.dumps(lines, ensure_ascii=False), book, b["chapter_id"], b["first"]))
