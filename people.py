"""Finds he where it has to be she, and the other way round, after PLaMo has translated a scene. PLaMo mostly ignores what it is told
about the people, and Gemma mostly finds nothing when it is asked to look for mistakes. So the work is divided: the code finds the
words, Gemma says from the Japanese who is meant, the code compares that with the card, and Gemma writes only that line again."""

import json
import re

import research
from engine import occurring

SYSTEM = """You keep the notes on a Japanese novel for its translator. Use only what the text and the notes say. Write in English, but names in Japanese, as they are in the text. Call whoever says I by name, if it is known."""
BRIEF = """Write a brief on the scene for its translator, in Japanese. The Japanese often leaves out who does or says something, so say who.
語り手: the person in the story who says I, or 物語の外の人
人物: everybody who is in the scene or is talked about: man or woman if it is known, who it is, and by which words the scene calls them. Not somebody the scene keeps unknown at first
出来事: what happens, in two to four short sentences, in the order of the scene, with who does it. Somebody unknown stays unknown until the scene says who it is"""
BRIEF_FIELDS = ("語り手", "人物", "出来事")
WHO = """Who is meant by each word in [ ]? Go by the Japanese and the notes. The English can have he and she wrong.
{}

Answer each number with the name, or with a few words for somebody without one. Then man, woman or can't tell."""
FIX = """{}
{}

Here {}. Write the English again with that corrected, and everything else as it is."""


def page(notes, before, scene, question):
    return f"Notes:\n{notes or 'none'}\n\nBefore the scene:\n{before or 'nothing, the novel begins here'}\n\nThe scene:\n{scene}\n\n{question}"


# Made up, like the examples in research.py. Never take one from a real novel. One scene is told by somebody in the story and one
# isn't, so that the model doesn't take either for the rule.
SHOP = ("黒瀬隼人: person, man. A swordsman of 蒼弓隊.\nミレイユ: person, woman.\n三日月堂: place. A bookshop.",
        "三日月堂の戸を叩くと、ミレイユが顔を出した。\n「入って、隼人」\n俺は雨に濡れた外套を脱いだ。",
        "「また怪我をしたの」\n黙って腕を出す。包帯を巻く手は、いつもより荒い。\n「隊長には言わないでくれ」\n「言わないわよ。友達だもの」と店主は笑った。\n戸が開き、頭巾をかぶった女が入ってきた。\n「探したぞ、黒瀬」\n頭巾の下から現れたのは、蒼弓隊の副隊長、千早だった。")
HARBOUR = ("", "", "港は朝から騒がしかった。\n志乃は積み荷の陰に身を隠した。足音が二つ、近づいてくる。\n「いたか」\n「いや、こっちにはいない」\n息を止めた。見つかれば、弟の薬は届かない。")
BRIEF_EXAMPLES = [
    (page(*SHOP, BRIEF), """語り手: 黒瀬隼人（俺）
人物: 黒瀬隼人は男性で、蒼弓隊の剣士。ミレイユは女性で、三日月堂の店主。「店主」はミレイユのこと。
出来事: 黒瀬隼人が黙って怪我をした腕を出し、ミレイユが包帯を巻く。黒瀬隼人は隊長に言わないでくれと頼み、ミレイユは約束する。黒瀬隼人を探していた頭巾の女が入ってくる。女が頭巾を取ると、蒼弓隊の副隊長、千早だった。"""),
    (page(*HARBOUR, BRIEF), """語り手: 物語の外の人
人物: 志乃には薬を待つ弟がいる。
出来事: 志乃が積み荷の陰に隠れる。二人の追っ手が志乃を探すが、見つけられない。志乃は息を止めている。"""),
]
WHO_EXAMPLES = [
    (page(SHOP[0] + "\n語り手: 黒瀬隼人（俺）", SHOP[1], SHOP[2], WHO.format("""1: 黙って腕を出す。包帯を巻く手は、いつもより荒い。
   Silently, [he] held out an arm. Her hands were rougher than usual as they wound the bandage.
2: 黙って腕を出す。包帯を巻く手は、いつもより荒い。
   Silently, he held out an arm. [Her] hands were rougher than usual as they wound the bandage.
3: 「言わないわよ。友達だもの」と店主は笑った。
   “I won't. We're friends,” the shopkeeper said with a smile on [his] face.
4: 「探したぞ、黒瀬」
   “Kurose, I looked for [him].”""")), "1: 黒瀬隼人, man\n2: ミレイユ, woman\n3: ミレイユ, woman\n4: 黒瀬隼人, man"),
    (page(*HARBOUR, WHO.format("""1: 志乃は積み荷の陰に身を隠した。足音が二つ、近づいてくる。
   Shino hid [herself] behind the cargo. Two pairs of footsteps were coming closer.
2: 「いや、こっちにはいない」
   “No, [she]'s not over here.”""")), "1: 志乃, can't tell\n2: 志乃, can't tell"),
]
FIX_EXAMPLES = [
    (FIX.format("「言わないわよ。友達だもの」と店主は笑った。", "“I won't. We're friends,” the shopkeeper said with a smile on [his] face.", "[his] is a woman"),
     "“I won't. We're friends,” the shopkeeper said with a smile on her face."),
    (FIX.format("老人は帽子を取り、孫に手を振った。", "The old man took off [her] hat. [She] waved to his grandchild.", "[her] is a man and [She] is a man"),
     "The old man took off his hat. He waved to his grandchild."),
]
# For a book that has a name of the examples itself
OTHER_NAMES = {**research.OTHER_NAMES, "千早": "小雪", "志乃": "佐和", "Shino": "Sawa", "Hayato": "Toma", "Mikazukido": "Nanakusado", "Chihaya": "Koyuki"}


def renamed(text):
    for name, other in OTHER_NAMES.items():
        text = text.replace(name, other)
    return text


def asker(engine, book_text, say, stop=lambda: None):
    """How Gemma is asked: the solved examples come before the question, as turns of the same talk."""
    named = renamed if any(name in book_text for name in OTHER_NAMES) else str

    def ask(examples, question, tokens, system=SYSTEM):
        stop()
        talk = [{"role": "system", "content": system}]
        for example, answer in examples:
            talk += [{"role": "user", "content": named(example)}, {"role": "assistant", "content": named(answer)}]
        with engine.lock:
            engine.load("Gemma", say)
            return engine._stream({"messages": [*talk, {"role": "user", "content": question}], "temperature": 0, "seed": 1, "max_tokens": tokens,
                                   "chat_template_kwargs": {"enable_thinking": False}}, lambda *_: None, may_give_up=False).split("</think>")[-1].strip()
    return ask


def is_open(value):
    return bool(re.match(r"(none|nothing|can't tell|unknown|not clear|no new)\b|(なし|不明|特になし)$", value.strip(' "').lower()))


def fields_of(said, names):
    """What was filled in. What stayed open is left out."""
    found = {}
    for line in said.replace("*", "").replace("’", "'").replace("：", ":").splitlines():
        field, _, value = line.partition(":")
        field, value = field.strip(" -"), value.strip().rstrip(".。").strip()
        if field in names and value and not is_open(value):
            found.setdefault(field, value)
    return found


def numbered(said, wanted):
    """The lines of an answer: {number: text}"""
    found = {}
    for line in said.replace("*", "").splitlines():
        if (m := re.match(r"\s*(\d+):\s*(.+)", line)) and int(m[1]) in wanted:
            found.setdefault(int(m[1]), m[2].strip())
    return found


def close(text):
    """For comparing names: Gemma may write another space in 栗島　彰."""
    return "".join(text.split())


def brief_of(said):
    """What can be read of the brief, a line for each part."""
    return "\n".join(f"{field}: {value}" for field, value in fields_of(said, BRIEF_FIELDS).items())


def teller_in(said, names):
    """Which of these names the one who tells the scene has."""
    teller = close(fields_of(said, BRIEF_FIELDS).get("語り手", ""))
    return {ja for ja in names if close(ja) in teller}


WORDS = {**dict.fromkeys(("he", "him", "his", "himself"), "man"), **dict.fromkeys(("she", "her", "hers", "herself"), "woman")}
A_WORD = re.compile(rf"\b({'|'.join(WORDS)})\b", re.I)
AT_ONCE = 8  # words it is asked about together


def without_words(text):
    return [w for w in re.findall(r"\w+", text.lower()) if w not in WORDS]


def wrong_people(ask, notes, before, scene, rows, genders):
    """rows: [(line, Japanese, English)]. genders: {name: man or woman}, of the cards. Returns the lines that were written again,
    {line: English}, and what was asked: for each word [line, word, who is meant, what it has to be if it is wrong]."""
    def marked(text, places):
        cuts = [0, *(at for place in places for at in place), len(text)]
        return "".join(f"[{text[a:b]}]" if k % 2 else text[a:b] for k, (a, b) in enumerate(zip(cuts, cuts[1:])))
    known, words = {close(ja): gender for ja, gender in genders.items() if gender}, [(row, m) for row in rows for m in A_WORD.finditer(row[2])]
    asked, wrong, better = [], {}, {}
    for at in range(0, len(words), AT_ONCE):
        some = words[at:at + AT_ONCE]
        question = WHO.format("\n".join(f"{k}: {ja}\n   {marked(en, [m.span()])}" for k, ((_, ja, en), m) in enumerate(some, 1)))
        said = numbered(ask(WHO_EXAMPLES, page(notes, before, scene, question), 25 * len(some) + 20), range(1, len(some) + 1))
        for k, ((line, ja, en), m) in enumerate(some, 1):
            answer = said.get(k, "")
            who, _, kind = answer.rpartition(",") if "," in answer else (answer, "", "")
            # What the card says counts, because the user has seen it. Without one, what Gemma says here
            gender = known.get(close(who)) or next((g for g in ("woman", "man") if kind.strip(" .").lower() == g), "")
            is_wrong = bool(gender) and gender != WORDS[m[1].lower()]
            asked.append([line, m[1], who.strip(), gender if is_wrong else ""])
            if is_wrong:
                wrong.setdefault(line, (ja, en, []))[2].append((m, gender))
    for line, (ja, en, found) in wrong.items():
        question = FIX.format(ja, marked(en, [m.span() for m, _ in found]), " and ".join(dict.fromkeys(f"[{m[1]}] is a {gender}" for m, gender in found)))
        for more in ("", "\nChange only the words in [ ]."):
            said = " ".join(ask(FIX_EXAMPLES, question + more, 60 + len(en)).replace("[", "").replace("]", "").split())
            if said != en and without_words(said) == without_words(en):  # nothing else may be different
                better[line] = said
                break
    return better, asked


def look(worker, data, book, text, unit, english, story, step):
    """Checks one scene that PLaMo has translated. english: {line: English}, without what the user wrote. Returns {line: English} for
    the lines that were wrong. What was asked is kept for the trail."""
    chapter_id, first, chapter = unit[0]["chapter_id"], unit[0]["n"], unit[0]["chapter"]
    rows = [(l["line"], l["ja"], english[l["line"]]) for l in unit if english.get(l["line"])]
    better, asked, said, teller = {}, [], "", set()
    if any(A_WORD.search(en) for *_, en in rows):
        ask = asker(worker.engine, "".join(l["ja"] for l in text), step.say_loading, worker.engine.check_stop)
        cards = [s for s in research.names_now(data, book, chapter).sheets if s["status"] != "rejected"]
        with research.store(data) as db:
            earlier = db.execute("SELECT teller FROM people WHERE book = ? AND first < ? AND teller != '[]' ORDER BY first DESC LIMIT 1", (book, first)).fetchone()
        told_before = set(json.loads(earlier["teller"])) if earlier else set()  # says I, so often nobody says the name
        scene, before = "\n".join(l["ja"] for l in unit if l["ja"].strip()), research.joined(research.just_before(text, first))
        every = {ja for c in cards for ja in c["names"]}
        there, near = occurring(every, scene) | told_before, occurring(every, before)
        shown = sorted((c for c in cards if (there | near) & set(c["names"])), key=lambda c: not there & set(c["names"]))[:research.NEAR]
        notes = "\n".join([story] * bool(story) + [research.shown(c) + (" Has told scenes as I." if told_before & set(c["names"]) else "") for c in shown])
        said = ask(BRIEF_EXAMPLES, page(notes, before, scene, BRIEF), 500)
        teller = teller_in(said, {ja for c in cards if c["type"] == "person" for ja in c["names"]})
        genders = {ja: {"male": "man", "female": "woman"}.get(c["gender"], "") for c in cards if c["type"] == "person" for ja in c["names"]}
        better, asked = wrong_people(ask, "\n".join(t for t in (notes, brief_of(said)) if t), before, scene, rows, genders)
    changed = [{"line": line, "ja": ja, "was": en, "now": better[line]} for line, ja, en in rows if line in better]
    with research.store(data) as db:
        db.execute("INSERT OR REPLACE INTO people VALUES (?,?,?,?,?,?,?)", (book, chapter_id, first, unit[-1]["n"], json.dumps(sorted(teller), ensure_ascii=False), brief_of(said),
                                                                         json.dumps({"asked": asked, "changed": changed}, ensure_ascii=False)))
    return better


INSIDE = "book = ? AND first <= (SELECT MAX(n) FROM text WHERE book = ? AND chapter_id = ? AND line <= ?) AND last >= (SELECT MIN(n) FROM text WHERE book = ? AND chapter_id = ? AND line >= ?)"


def looked_at(data, book, chapter_id, first, last):
    """What was asked about the scene with these lines, for the trail. None if it wasn't looked at since it was translated."""
    with research.store(data) as db:
        row = db.execute(f"SELECT * FROM people WHERE {INSIDE}", (book, book, chapter_id, last, book, chapter_id, first)).fetchone()
    return {"brief": row["said"], **json.loads(row["log"])} if row else None


def forget(data, book, chapter_id, first, last):
    """These lines are translated again."""
    with research.store(data) as db:
        db.execute(f"DELETE FROM people WHERE {INSIDE}", (book, book, chapter_id, last, book, chapter_id, first))
