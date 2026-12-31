"""The names, he or she, and notes the user has decided."""

import json


def sentence(text):
    return text if text.endswith((".", "!", "?")) else text + "."


def load_entries(db, book_id, status="approved"):
    entries = [dict(r) for r in db.execute(
        "SELECT * FROM entry WHERE book_id = ? AND (? = 'any' AND status != 'rejected' OR status = ?) ORDER BY length(ja) DESC, id",
        (book_id, status, status))]
    facts = {}
    for r in db.execute("SELECT f.* FROM fact f JOIN entry e ON e.id = f.entry_id WHERE e.book_id = ? ORDER BY f.found_chapter, f.id", (book_id,)):
        facts.setdefault(r["entry_id"], []).append(dict(r))
    for entry in entries:
        entry["facts"] = facts.get(entry["id"], [])
    return entries


def pairs(text):
    """The other names of an entry, each with its English: [["ハナちゃん", "Hana"]]. Stored as JSON."""
    return json.loads(text) if text else []
