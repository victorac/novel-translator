"""How Japanese names are read, and how a reading is written in English. No model is asked: small ones make readings up.
Three free dictionaries of the Electronic Dictionary Research and Development Group (www.edrdg.org, CC BY-SA 4.0): JMnedict, with
names, KANJIDIC2, with every reading of a single kanji, and JMdict, with ordinary words. What is usual comes from the Japanese
Personal Name Dataset (github.com/shuheilocale/japanese-personal-name-dataset, MIT): the most common surnames and first names.
They are downloaded once and kept in dictionary.db, next to the books."""

import csv
import gzip
import itertools
import re
import sqlite3
import urllib.request
from functools import lru_cache
from xml.etree import ElementTree

NAMES = ("https://ftp.edrdg.org/pub/Nihongo/JMnedict.xml.gz", "http://ftp.edrdg.org/pub/Nihongo/JMnedict.xml.gz")
KANJI = ("https://www.edrdg.org/kanjidic/kanjidic2.xml.gz", "http://ftp.edrdg.org/pub/Nihongo/kanjidic2.xml.gz")
WORDS = ("https://ftp.edrdg.org/pub/Nihongo/JMdict_e.gz", "http://ftp.edrdg.org/pub/Nihongo/JMdict_e.gz")
USUAL = "https://raw.githubusercontent.com/shuheilocale/japanese-personal-name-dataset/main/japanese_personal_name_dataset/dataset/"
USUAL_FILES = {"s": "last_name_org.csv", "m": "first_name_man_opti.csv", "f": "first_name_woman_opti.csv"}
VERSION = 3  # of dictionary.db. An older one is made again
MOST = 6     # readings of a name that the user can choose from

IS_KANJI = re.compile(r"[\u3400-\u9fff\uf900-\ufaff々]")
VOICED = {**dict(zip("かきくけこさしすせそたちつてとはひふへほ", "がぎぐげござじずぜぞだぢづでどばびぶべぼ")), "う": "ゔ"}
HALF = dict(zip("はひふへほ", "ぱぴぷぺぽ"))


def hiragana(text):
    return "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in text)


# ---------- getting the files ----------

def fetch(addresses, target, what, say, check_stop):
    problem = None
    for address in addresses:
        try:
            with urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": "novel-translator"}), timeout=60) as response, open(target, "wb") as file:
                size = 0
                while chunk := response.read(1 << 18):
                    check_stop()
                    file.write(chunk)
                    size += len(chunk)
                    say(f"Downloading {what}: {size / 1e6:.0f} MB")
            return
        except OSError as error:
            problem = error
    raise OSError(f"{what} could not be downloaded: {problem}")


def names_in(path):
    """(name, reading, what kind of name) from JMnedict: surname, for a man, for a woman, given to either, place, other."""
    with gzip.open(path) as file:
        for _, entry in ElementTree.iterparse(file):
            if entry.tag != "entry":
                continue
            kinds = "".join(sorted({"s" if "surname" in t.text else "p" if "place" in t.text or "station" in t.text else "f" if "female given" in t.text else "m" if "male given" in t.text else "g" if "given" in t.text or "unclassified" in t.text else "o"
                                    for t in entry.iter("name_type") if t.text}))
            written = [k.text for k in entry.iter("keb") if k.text and IS_KANJI.search(k.text)]
            for r in entry.iter("r_ele"):
                only = [x.text for x in r.iter("re_restr")]
                for name in written:
                    if r.findtext("reb") and (not only or name in only):
                        yield name, hiragana(r.findtext("reb")), kinds
            entry.clear()


def kanji_in(path):
    """(kanji, reading, whether it is the Chinese one) from KANJIDIC2: 白 → はく, and しろ, しら."""
    with gzip.open(path) as file:
        for _, character in ElementTree.iterparse(file):
            if character.tag != "character":
                continue
            for kind in ("ja_on", "ja_kun", "nanori"):
                for reading in character.iter("nanori") if kind == "nanori" else (r for r in character.iter("reading") if r.get("r_type") == kind):
                    stem = hiragana(reading.text or "").strip("-").partition(".")[0]
                    if stem:
                        yield character.findtext("literal"), stem, int(kind == "ja_on")
            character.clear()


def words_in(path):
    """Ordinary words with two or more kanji from JMdict, without the names that are in it too."""
    with gzip.open(path) as file:
        for _, entry in ElementTree.iterparse(file):
            if entry.tag != "entry":
                continue
            kinds = " ".join(m.text or "" for m in entry.iter("misc"))
            if not re.search(r"surname|given name|place name|particular person|station|company name|organization name|product name", kinds):
                for k in entry.iter("keb"):
                    if k.text and re.fullmatch(r"[\u3400-\u9fff々]{2,}", k.text):
                        yield k.text
            entry.clear()


def build(folder, say, check_stop):
    """Download them and put them in dictionary.db. It only gets its name when it is complete."""
    names, kanji, words, part = (folder / f"{name}.part" for name in ("names", "kanji", "words", "dictionary"))
    try:
        fetch(NAMES, names, "the dictionary of names", say, check_stop)
        fetch(KANJI, kanji, "the dictionary of kanji", say, check_stop)
        fetch(WORDS, words, "the dictionary of words", say, check_stop)
        part.unlink(missing_ok=True)
        db = sqlite3.connect(part)
        try:
            with db:
                db.execute("CREATE TABLE name (ja TEXT, reading TEXT, kinds TEXT, PRIMARY KEY (ja, reading, kinds)) WITHOUT ROWID")
                db.execute("CREATE TABLE kanji (ja TEXT, reading TEXT, chinese INTEGER, place INTEGER, PRIMARY KEY (ja, reading)) WITHOUT ROWID")
                for n, row in enumerate(names_in(names)):
                    if n % 20000 == 0:
                        check_stop()
                        say(f"Preparing the dictionary: {n:,} names")
                    db.execute("INSERT OR IGNORE INTO name VALUES (?,?,?)", row)
                for n, row in enumerate(kanji_in(kanji)):
                    db.execute("INSERT OR IGNORE INTO kanji VALUES (?,?,?,?)", (*row, n))
                say("Preparing the dictionary: words")
                db.execute("CREATE TABLE word (ja TEXT PRIMARY KEY) WITHOUT ROWID")
                db.executemany("INSERT OR IGNORE INTO word VALUES (?)", ((ja,) for ja in words_in(words)))
                db.execute("CREATE TABLE usual (ja TEXT, reading TEXT, kind TEXT, people INTEGER, PRIMARY KEY (ja, reading, kind)) WITHOUT ROWID")
                db.execute(f"PRAGMA user_version = {VERSION}")
                if not all(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in ("name", "kanji", "word")):
                    raise OSError("the dictionaries were empty")
        finally:
            db.close()
        part.replace(folder / "dictionary.db")
    except (ElementTree.ParseError, EOFError, gzip.BadGzipFile, sqlite3.Error) as error:
        raise OSError(f"the dictionaries could not be read: {error}")
    finally:
        for file in (names, kanji, words, part):
            file.unlink(missing_ok=True)


def add_usual(folder, say, check_stop):
    """The most common names. Without them the rest still works, so they are tried again another time if they can't be had."""
    rows, part = [], folder / "usual.part"
    try:
        for kind, file in USUAL_FILES.items():
            fetch((USUAL + file,), part, "the most common names", say, check_stop)
            with open(part, encoding="utf-8-sig", newline="") as text:
                for row in csv.reader(text):
                    row = [cell.strip() for cell in row]
                    if kind == "s" and len(row) > 2 and row[1].isdigit():  # 佐藤,1887000,さとう,satou
                        rows.append((row[0], hiragana(row[2]), kind, int(row[1])))
                    elif kind != "s":  # あきら,akira,彰,明
                        rows += [(ja, hiragana(row[0]), kind, 1) for ja in row[2:] if IS_KANJI.search(ja)]
    finally:
        part.unlink(missing_ok=True)
    db = sqlite3.connect(folder / "dictionary.db")
    try:
        with db:
            db.executemany("INSERT OR IGNORE INTO usual VALUES (?,?,?,?)", rows)
    finally:
        db.close()


# ---------- looking up ----------

class Dictionary:
    def __init__(self, folder, say, check_stop):
        self.path, self.missing = folder / "dictionary.db", ""
        self.names = lru_cache(None)(self.names)  # the same names are looked up again and again
        if not self.path.is_file() or self._all("PRAGMA user_version")[0][0] < VERSION:
            build(folder, say, check_stop)
        if not self._all("SELECT 1 FROM usual LIMIT 1"):
            try:
                add_usual(folder, say, check_stop)
                self.names.cache_clear()
            except (OSError, ValueError) as error:
                self.missing = str(error)

    def _all(self, query, *values):
        db = sqlite3.connect(self.path)
        try:
            return db.execute(query, values).fetchall()
        finally:
            db.close()

    def is_word(self, ja):
        return bool(self._all("SELECT 1 FROM word WHERE ja = ?", ja))

    def names(self, ja, kinds):
        """The readings of a whole name, the most usual first, and whether the first one is certain. kinds: those that fit, as
        s for a surname, and mg for the first name of a man."""
        found = {}
        for reading, its in self._all("SELECT reading, kinds FROM name WHERE ja = ?", ja):
            if fitting := set(its) & set(kinds):
                found.setdefault(reading, set()).update(fitting)
        people = {r: n for r, n in self._all(f"SELECT reading, MAX(people) FROM usual WHERE ja = ? AND kind IN ({','.join('?' * len(kinds))}) GROUP BY reading", ja, *kinds)}
        for reading in people:
            found.setdefault(reading, set())
        chinese = {r for r, c in self._all("SELECT reading, chinese FROM kanji WHERE ja = ?", ja) if c}
        # Usual, then meant for a man or a woman, then the Japanese reading, as あきら before しょう: a first name with one kanji.
        order = sorted(found, key=lambda r: (-people.get(r, 0), not found[r] & set("mf"), r in chinese, r))
        return order, len(order) == 1 or len(people) == 1

    def tied(self, ja, kinds):
        """Whether nothing says which of its readings is the usual one."""
        order, sure = self.names(ja, kinds)
        people = {r: n for r, n in self._all(f"SELECT reading, MAX(people) FROM usual WHERE ja = ? AND kind IN ({','.join('?' * len(kinds))}) GROUP BY reading", ja, *kinds)}
        return len(order) > 1 and not sure and people.get(order[0], 0) == people.get(order[1], 0)

    def proper(self, name):
        """The part of a name that has to be read because it isn't an ordinary word: 秋白 of 秋白高校, 栗島 of 栗島家, and nothing
        of ベスティア王国."""
        for run in re.findall(r"[\u3400-\u9fff\uf900-\ufaff々]+", name):
            left = run
            while word := next((left[i:] for i in range(len(left) - 1) if self.is_word(left[i:])), ""):
                left = left[:-len(word)]
            if left and not (len(left) == 1 and re.search(r"[ぁ-ヺ]", name)):  # a single kanji behind kana says what it is, as 城
                known = (left[:end] for end in range(len(left), 1, -1) if self.names(left[:end], "sp")[0])
                return next(known, left)
        return ""

    def pieces(self, name, gender=""):
        """The name of a person in its parts, each with its readings and whether the first is certain: a surname, a first name, or
        both. Nothing if it isn't made of names."""
        first = {"male": "mg", "female": "fg"}.get(gender, "mfg")
        whole, sure = self.names(name, "s" + first)
        if whole:
            return [(name, whole, sure)]
        for end in range(len(name) - 1, 0, -1):
            surname, given = self.names(name[:end], "s"), self.names(name[end:].strip("・　 "), first)
            if surname[0] and given[0]:
                return [(name[:end], *surname), (name[end:].strip("・　 "), *given)]
        return []

    def readings(self, name, most=MOST):
        """The ways the kanji of a name can be read that no dictionary of names has, the likeliest first."""
        each = []
        for i, c in enumerate(name):
            options = self._all("SELECT reading, chinese FROM kanji WHERE ja = ? ORDER BY place", name[i - 1] if c == "々" and i else c)[:8] if IS_KANJI.search(c) else [(hiragana(c), None)]
            if i:  # inside a name つき may become づき, if there is no such sound in it already
                options = [way for r, chinese in options for way in ((r, chinese), (VOICED.get(r[0], "") + r[1:], 0))
                           if way[0] == r or chinese == 0 and r[0] in VOICED and r[0] != "う" and not set(r) & set(VOICED.values())]
            each.append(options)
        if not all(each) or len(name) > 5:
            return []

        def unlikely(way):  # Chinese readings go with Chinese ones, and Japanese with Japanese ones
            kinds = {chinese for _, chinese in way} - {None}
            return len(kinds) > 1, 0 in kinds, sum(options.index(reading) for options, reading in zip(each, way))
        ways = sorted(itertools.product(*each), key=unlikely)
        return list(dict.fromkeys("".join(reading for reading, _ in way) for way in ways))[:most]

    def english(self, name, reading):
        """A reading in our letters, as English books write it: 栗島, くりしま → Kurishima. Long vowels aren't marked."""
        text = "".join(romaji(part) for part in self._apart(name, reading))
        return re.sub(r"っ(.?)", lambda m: ("t" if m[1] == "c" else m[1]) + m[1], text).capitalize()

    def _apart(self, name, reading):
        """The reading of each kanji, because い/の/うえ is Inoue, but しょ/う within one kanji is Sho."""
        def rest(i, at):
            if i == len(name):
                return [] if at == len(reading) else None
            c = name[i - 1] if name[i] == "々" and i else name[i]
            options = [r for r, in self._all("SELECT reading FROM kanji WHERE ja = ?", c)] if IS_KANJI.search(c) else [hiragana(c)]
            for start in (at, at + 1) if i and reading[at:at + 1] in ("の", "が", "つ") and reading[at:at + 1] else (at,):
                for sound in sorted({s for r in options for s in sounds(r, i == 0)}, key=len, reverse=True):
                    if reading.startswith(sound, start) and (more := rest(i + 1, start + len(sound))) is not None:
                        return [reading[at:start], sound, *more]
            return None
        return rest(0, 0) or [reading]


def sounds(reading, first):
    """A reading and what it may become inside a word: しま → じま, がく → がっ."""
    found = {reading}
    if not first:
        found |= {table[reading[0]] + reading[1:] for table in (VOICED, HALF) if reading[:1] in table}
    return found | {r[:-1] + "っ" for r in list(found) if len(r) > 1 and r[-1] in "つちくき"}


ROWS = {"": "あいうえお", "k": "かきくけこ", "s": "さしすせそ", "t": "たちつてと", "n": "なにぬねの", "h": "はひふへほ", "m": "まみむめも", "r": "らりるれろ",
        "g": "がぎぐげご", "z": "ざじずぜぞ", "d": "だぢづでど", "b": "ばびぶべぼ", "p": "ぱぴぷぺぽ"}
LETTERS = {**{kana: row + vowel for row, line in ROWS.items() for kana, vowel in zip(line, "aiueo")},
           **dict(zip("しちつふじぢづ", ("shi", "chi", "tsu", "fu", "ji", "ji", "zu"))), "や": "ya", "ゆ": "yu", "よ": "yo", "わ": "wa", "を": "o", "ゐ": "i", "ゑ": "e", "ん": "n", "ゔ": "vu"}


def romaji(reading):
    """One kanji's reading in Hepburn, without marks on long vowels."""
    text = ""
    for c in reading:
        if c in "ゃゅょ" and text.endswith("i"):
            text = text[:-1] + ("" if text.endswith(("shi", "chi", "ji")) else "y") + {"ゃ": "a", "ゅ": "u", "ょ": "o"}[c]
        elif c != "ー":
            text += LETTERS.get(c, "っ" if c == "っ" else "")
    text = re.sub(r"o[ou]|uu", lambda m: m[0][0], text)
    return text
