"""Suggests what may be a name, by the grammar of a sentence, with Sudachi (github.com/WorksApplications/sudachi.rs), a dictionary
tool that splits Japanese into words and says what each one is. It knows common names and places. What it doesn't know can still be
seen: 霧守 falls apart into 霧 and 守, two words that don't make one. It also takes sounds for names, because it knows neither.
Whether something is a name is for the model to say. install_tools.py installs Sudachi. Without it, the model has no suggestions."""

import re
import sys

KANJI = r"[\u3400-\u9fff\uf900-\ufaff々]"
JOINTS = ("・", "＝")  # between the parts of a foreign name


def hiragana(text):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def kinds_of(words):
    """What each word can be in a name. words: (text, what it is, reading, known, where it begins).
    p: of a person, l: a place, n: another name, x: nothing the dictionary knows, e: an ending such as くん or 家."""
    kinds = []
    for text, what, _, known, _ in words:
        if what[0] == "接尾辞":
            kinds.append("e")
        elif what[0] != "名詞":
            kinds.append("")
        elif what[1] == "固有名詞":
            kinds.append({"人名": "p", "地名": "l"}.get(what[2], "n"))
        elif not known and re.search(KANJI + "|[ァ-ヺ]", text):
            kinds.append("x")
        else:
            kinds.append("1" if what[1] == "普通名詞" and re.fullmatch(KANJI, text) else "")
    # Two words of one kanji in a row would be in the dictionary if they were a word, so they are something it doesn't know.
    for i, kind in enumerate(kinds):
        if kind == "1" and (i + 1 < len(kinds) and kinds[i + 1] == "1" or i and kinds[i - 1] == "x" and re.fullmatch(KANJI, words[i - 1][0])):
            kinds[i] = "x"
    return ["" if kind == "1" else kind for kind in kinds]


def names_in(words):
    """The names in a sentence, without endings, each with the reading of its parts: [("田中花子", {"田中": "たなか", …})]."""
    kinds, found, i = kinds_of(words), [], 0
    while i < len(words):
        if kinds[i] not in ("p", "l", "n", "x"):
            i += 1
            continue
        end = i + 1
        while kinds[i] in "px" and end < len(words):
            if kinds[end] and kinds[end] in "px":
                end += 1
            elif words[end][0] in JOINTS and end + 1 < len(words) and re.fullmatch("[ァ-ヺー]+", words[end - 1][0] + words[end + 1][0]):
                end += 2
            else:
                break
        name = "".join(w[0] for w in words[i:end])
        if len(name) > 1 or kinds[i] == "p":
            found.append((name, {w[0]: hiragana(w[2]) for w, kind in zip(words[i:end], kinds[i:end]) if kind in ("p", "l", "n") and w[3]}))
        i = end
    return found


class Grammar:
    def __init__(self, folder):
        """Raises ImportError if Sudachi isn't installed."""
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        from sudachipy import Dictionary
        self.sudachi = Dictionary(dict="core").tokenizer()  # in its longest words: 東京都 stays one

    def words(self, line):
        found = []
        for at in range(0, len(line), 10000):  # it takes 49,149 bytes at a time
            found += [(m.surface(), m.part_of_speech(), m.reading_form(), not m.is_oov(), at + m.begin()) for m in self.sudachi.tokenize(line[at:at + 10000])]
        return found

    def names(self, line):
        return names_in(self.words(line))


def check(folder):
    """Whether it works here. The sentences are made up."""
    try:
        grammar = Grammar(folder)
        names = [name for name, _ in grammar.names("山田さんは東京へ行った。")]
        reading = grammar.names("山田さんは笑った。")[0][1]
        unknown = [name for name, _ in grammar.names("霧守くんは笑った。")]
    except Exception as error:  # whatever it is, it doesn't work
        return f"It doesn't start: {error}"
    if names != ["山田", "東京"] or reading != {"山田": "やまだ"}:
        return f"It reads the test sentence in another way than expected: {names} {reading}"
    print("A made-up name, 霧守くん, is found as", "、".join(unknown) or "nothing")
    return ""


if __name__ == "__main__":
    problem = check(sys.argv[1])
    print(problem or "Sudachi works.")
    sys.exit(bool(problem))
