"""Reads novels from .txt, .epub or pasted text, and writes the English as .epub."""

import html
import io
import posixpath
import re
import uuid
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote
from xml.etree import ElementTree

from engine import JAPANESE, plain

HEADING = re.compile(
    r"^[\s　]*(第[\s　]*[0-9０-９一二三四五六七八九十百千〇]+[\s　]*[章話回部幕節巻]|"
    r"プロローグ|エピローグ|序章|終章|幕間|間章|番外編|[0-9０-９]+[\s　]*[章話])")
BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "section", "article", "tr", "hr", "body"}


KANJI = "\u3400-\u9fff\uf900-\ufaff々〆ヶ"
# The ways furigana is written in plain text: ｜word《reading》, |word(reading), 漢字《かんじ》 and, only where the text has no 《》 at
# all, 漢字（かんじ）. Other words in 《》, such as the name of a skill, belong to the text.
WRITTEN = re.compile(
    r"[|｜](?P<word>[^|｜《》（）()\n]{1,40})(?:《(?P<r1>[^《》\n]*)》|（(?P<r2>[^（）\n]*)）|\((?P<r3>[^()\n]*)\))"
    rf"|(?P<kanji>[{KANJI}]+)《(?P<r4>[^《》\n{KANJI}]*)》"
    rf"|(?P<loose>[{KANJI}]+)[（(](?P<r5>[ぁ-ゖー]+)[）)]"
    r"|《(?P<words>[^《》\n]*)》")


class ImportProblem(Exception):
    pass


def furigana(before, word, reading):
    """One word with its reading, in the form the app stores. before: the text in front of it."""
    word, reading = word.strip(), "".join(reading.split())
    if not word or not reading.strip("・•●○◦﹅﹆﹑、.．"):  # dots beside the letters are emphasis
        return word
    clear = re.fullmatch(f"[{KANJI}]+", word) and not re.search(f"[{KANJI}]$", before) and not re.search(f"[{KANJI}]", reading)
    return f"{'' if clear else '｜'}{word}《{reading}》"


def one_form(text, loose=False):
    """Text with furigana in any of the known ways → in the form the app stores."""
    text, out, at = re.sub(r"《《([^《》\n]+)》》", r"\1", text), "", 0  # emphasis
    for m in WRITTEN.finditer(text):
        out += text[at:m.start()]
        at = m.end()
        if m["words"] is not None:
            out += f"≪{m['words']}≫"
        elif m["loose"]:
            out += furigana(out, m["loose"], m["r5"]) if loose else m[0]
        else:
            out += furigana(out, m["word"] or m["kanji"], next(r for r in (m["r1"], m["r2"], m["r3"], m["r4"]) if r is not None))
    return out + text[at:]


def all_in_one_form(chapters):
    loose = not any("《" in line for _, lines in chapters for line in lines)
    return [(title, [one_form(line, loose) for line in lines]) for title, lines in chapters]


def clean_lines(text):
    lines = (line.strip(" \t\u3000\r") for line in text.replace("\r\n", "\n").split("\n"))
    return [line for line in lines if line]


def split_chapters(text):
    """Split at lines like 第一章 or プロローグ. Returns [(title, lines)], without a title where there is no such line."""
    chapters = []
    current, lines = "", []
    for line in clean_lines(text):
        if HEADING.match(line) and len(line) <= 40:
            if lines:
                chapters.append((current, lines))
            current, lines = plain(line), []
        else:
            lines.append(line)
    if lines:
        chapters.append((current, lines))
    return all_in_one_form(chapters)


def read_txt(data):
    marked = data[:2] in (b"\xff\xfe", b"\xfe\xff")
    readable = []
    # EUC-JP before Shift-JIS (cp932): Shift-JIS can hardly be read as EUC-JP, but the other way round gives nonsense without an error.
    # euc_jis_2004 has signs such as ①, which euc_jp doesn't.
    for encoding in ("utf-16",) if marked else ("utf-8-sig", "euc_jp", "euc_jis_2004", "cp932"):
        try:
            readable.append(data.decode(encoding))
        except UnicodeError:
            pass
    if not readable:
        raise ImportProblem("This file could not be read as text.")
    text = next((text for text in readable if JAPANESE.search(text)), readable[0])
    if "《" in text and "［＃" in text or re.search(r"^底本：", text, re.M):  # Aozora Bunko
        text = re.sub(r"^-{20,}\r?\n.*?^-{20,}\r?\n", "", text, flags=re.S | re.M)
        text = re.split(r"^底本：", text, flags=re.M)[0]
        text = re.sub(r"※?［＃[^］]*］", "", text)
    return split_chapters(text)


class PageText(HTMLParser):
    """The text of a web page or a page of an EPUB, with its furigana."""

    def __init__(self, titles_apart=True):
        super().__init__()
        self.lines, self.now, self.hidden = [], "", 0
        self.titles_apart, self.heading, self.in_heading = titles_apart, "", False
        self.ours = False  # a chapter this app exported
        self.ruby, self.reading = None, False  # words and readings in the order they come: [is a reading, text]

    def end_line(self):
        self.end_ruby()
        self.lines.append(self.now)
        self.now = ""

    def end_ruby(self):
        parts, self.ruby, self.reading = [p for p in self.ruby or [] if p[1].strip()], None, False
        while parts:
            words, readings = [], []
            while parts and not parts[0][0]:
                words.append(parts.pop(0)[1].strip())
            while parts and parts[0][0]:
                readings.append(parts.pop(0)[1])
            words = [w for w in words if w]
            pairs = zip(words, readings) if len(words) == len(readings) else [("".join(words), "".join(readings))]
            for word, reading in pairs:
                self.now += furigana(self.now, word, reading)

    def handle_starttag(self, tag, attributes):
        if tag == "body":
            self.ours = ("class", "novel-chapter") in attributes
        if tag in ("rp", "script", "style", "title"):
            self.hidden += 1
        elif tag == "ruby":
            self.end_ruby()
            self.ruby = [[False, ""]]
        elif tag in ("rt", "rb") and self.ruby is not None:
            self.reading = tag == "rt"
            self.ruby.append([self.reading, ""])
        elif tag == "br":
            self.end_line()
        elif tag in BLOCKS:
            self.end_line()
            self.in_heading = self.titles_apart and tag in ("h1", "h2", "h3") and not self.heading

    def handle_endtag(self, tag):
        if tag in ("rp", "script", "style", "title"):
            self.hidden = max(0, self.hidden - 1)
        elif tag == "ruby":
            self.end_ruby()
        elif tag == "rt" and self.ruby is not None:
            self.reading = False
            self.ruby.append([False, ""])
        elif tag in BLOCKS:
            self.end_ruby()
            if self.in_heading and tag in ("h1", "h2", "h3"):
                self.heading, self.in_heading = plain(self.now).strip(), False
                self.now = ""
            self.end_line()

    def handle_data(self, data):
        if self.hidden:
            return
        data = re.sub(r"[\r\n\t]+", "", data)
        if self.ruby is not None:
            self.ruby[-1][1] += data
        else:
            self.now += data


def from_page(source):
    """What was copied from a web page → text with its furigana, a line for each paragraph."""
    page = PageText(titles_apart=False)
    page.feed(source)
    page.close()
    page.end_line()
    return "\n".join(clean_lines("\n".join(page.lines)))


def local(element):
    return element.tag.rsplit("}", 1)[-1]


def read_epub(data):
    """Returns (title, [(chapter title, lines)])."""
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
        container = ElementTree.fromstring(book.read("META-INF/container.xml"))
        opf_path = next(e.get("full-path") for e in container.iter() if local(e) == "rootfile")
        opf = ElementTree.fromstring(book.read(opf_path))
    except (zipfile.BadZipFile, KeyError, StopIteration, ElementTree.ParseError):
        raise ImportProblem("This file is not a readable .epub.")
    if "META-INF/encryption.xml" in book.namelist() and b"EncryptedData" in book.read("META-INF/encryption.xml"):
        if any(n in book.namelist() for n in ("META-INF/rights.xml", "META-INF/license.lcpl", "META-INF/sinf.xml")):
            raise ImportProblem("This .epub is copy-protected, so its text can't be read.")
    title = next((e.text for e in opf.iter() if local(e) == "title" and e.text), "").strip()
    items = {e.get("id"): e for e in opf.iter() if local(e) == "item"}
    chapters, others, ours = [], [], False
    for reference in (e for e in opf.iter() if local(e) == "itemref"):
        item = items.get(reference.get("idref"))
        if item is None or "nav" in (item.get("properties") or "").split():
            continue
        path = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), unquote(item.get("href", ""))))
        try:
            page = PageText()
            page.feed(book.read(path).decode("utf-8", errors="replace"))
            page.close()
            page.end_line()
        except KeyError:
            continue
        lines = clean_lines("\n".join(page.lines))
        if not lines:
            continue
        ours = ours or page.ours
        name = page.heading
        if not name and not page.ours and HEADING.match(lines[0]) and len(lines[0]) <= 40:
            name = plain(lines.pop(0))
        if page.ours or sum(bool(JAPANESE.search(line)) for line in lines) >= 3:
            chapters.append((name, lines))
        else:
            others.append((name, lines))  # cover, title page, colophon, unless there is nothing else
    chapters = chapters or others
    return title, chapters if ours else all_in_one_form(chapters)


def read_file(filename, data):
    title = re.sub(r"\.[^.]+$", "", filename)
    if filename.lower().endswith(".epub"):
        found, chapters = read_epub(data)
        return found or title, chapters
    if filename.lower().endswith((".txt", ".md")):
        return title, read_txt(data)
    raise ImportProblem("Use a .txt or .epub file, or paste the text.")


def write_epub(title, chapters, language="en"):
    """chapters = [(number, title, [lines])]. A chapter without a title has its number in the contents. In Japanese, it can be added again
    and gives the same chapters and lines."""
    def page(name, body, kind=""):
        return ('<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
                '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
                f'lang="{language}">'
                f"<head><title>{html.escape(name)}</title></head><body{kind}>{body}</body></html>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        book.writestr("META-INF/container.xml",
                      '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                      '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        links, items, spine = "", "", ""
        for n, (number, title_of, lines) in enumerate(chapters, 1):
            name = title_of or str(number)
            body = (f"<h2>{html.escape(title_of)}</h2>" if title_of else "") + "".join(f"<p>{html.escape(line)}</p>" for line in lines)
            book.writestr(f"c{n}.xhtml", page(name, body, ' class="novel-chapter"'))
            links += f'<li><a href="c{n}.xhtml">{html.escape(name)}</a></li>'
            items += f'<item id="c{n}" href="c{n}.xhtml" media-type="application/xhtml+xml"/>'
            spine += f'<itemref idref="c{n}"/>'
        book.writestr("nav.xhtml", page("Contents", f'<nav epub:type="toc"><h1>Contents</h1><ol>{links}</ol></nav>'))
        book.writestr("book.opf",
                      '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                      '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                      f'<dc:identifier id="id">urn:uuid:{uuid.uuid4()}</dc:identifier><dc:title>{html.escape(title)}</dc:title>'
                      f'<dc:language>{language}</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
                      f'<manifest><item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>{items}</manifest>'
                      f"<spine>{spine}</spine></package>")
    return out.getvalue()
