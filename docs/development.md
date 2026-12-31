# Development

## The code

| | |
|---|---|
| `app.py` | The database, the web server, and the jobs a click starts |
| `research.py` | Scenes, names and their cards, research, and learning from a corrected line |
| `people.py` | The check of he and she |
| `engine.py` | Downloads and runs the models with `llama-server`, and has PLaMo's prompt format |
| `dictionary.py` | How Japanese names are read, and how that is written in English |
| `grammar.py` | Suggests names with Sudachi. `install_tools.py` installs it |
| `books.py` | Reads and writes EPUB and text |
| `knowledge.py` | Reads what the user decided |
| `page/` | The page: React, TypeScript, Vite, Tailwind and shadcn. Built into `static/`, which isn't in git |

There is one worker, so one job runs at a time. Finding names steps aside for the others. `library.db` has the books, names and English, `research.db` what was
read and found out.

## Running it without the models

    NOVEL_DATA=/tmp/novel python3 app.py

This starts it with an empty library. Books, names, corrected lines and the export work without a model. For the rest, put a stand-in for `llama-server` first on the path, or answer
`/api/…` from `docs/example.json`, which has real answers about a made-up story. How good a translation is can only be judged with the real models.

## The page

    cd page
    npm ci
    npm run dev      # shows changes at once, with the app running next to it
    npm run build    # checks the types and writes static/

Install scripts are off (`page/.npmrc`), and versions are exact. A change in `page/` needs a build and a reload, a change in a `.py` file a restart of the app.

| Address | File | |
|---|---|---|
| `#/` | `books.tsx` | All books: open, rename, save, copy, delete |
| `#/add`, `#/book/3/add` | `add-book.tsx`, `add-chapters.tsx`, `new-text.tsx` | Pasting or a file, and what it becomes |
| `#/book/3` | `book.tsx`, `names.tsx` | Chapters, story notes, and all names |
| `#/book/3/12` | `chapter.tsx`, `line.tsx`, `chapter-names.tsx`, `trail.tsx` | Reading, translating and correcting |
| `…/name/45` | `card.tsx`, `use-card.ts` | The card of a name, on the last two |

- `api.ts` has every request and its types. `use-loaded.ts` loads what a page shows again after each change and when `version` of `GET job` changes. It asks every 0.9 seconds while something runs, otherwise every 4.
- `names-in.tsx` finds the names in a line and shows its furigana. A name inside a longer one doesn't count.
- `ui/edit.tsx` has the keys for every field: Enter saves, Shift and Enter starts a new line, Escape cancels, and none of them while Japanese is being typed.
- A line is only drawn again when something about it changes, because a chapter can have hundreds. Keep what is passed to it stable.
- From 1040 px on, the text and the right side scroll apart, and the edge between them can be dragged. Below that, the right side is under the text (`docs/narrow.png`).
- In the trail, a check that found nothing says "Nothing", and one that wasn't made "Not checked yet".
- Yellow means: look here. Blue is what is running or can be clicked, green is done.
- Rules about the translation belong in the server, not in the page.

Look at a change at 1280 and 1920 px, with a chapter of several hundred lines, and while a job runs.

## Requests

`app.py`, JSON both ways, `Content-Type: application/json` for everything but GET. An error is status 400 with `{"error": "a sentence for the user"}`. If nothing
else is said, the answer is `{"ok": true}`. `docs/example.json` has real answers. An answer of `null` or a missing field is written here with "?".

**Books**

| Request | Body | Answer |
|---|---|---|
| `GET books` | | `[{id, title, chapters: [{id, position, begun, done}]}]`, newest first. A chapter without any Japanese isn't in the list |
| `POST preview` | `file` (base64), `filename`, or `title`, `text` | `{title, chapters: [{title, lines, first}], readings, start: [line]}`. For a file, `title` is the one it has. A chapter without a heading has no title. `first` is its first line |
| `POST marked` | `page`: HTML from the clipboard | `{text}`, with its furigana |
| `POST books` | as for preview. A `title` counts before the one of the file | `{id}` |
| `GET book/N` | | `{id, title, notes, reader, chapters, entries, loose}` |
| `POST book/N` | `notes`, `title` | |
| `DELETE book/N` | | refused while something runs |
| `POST book/N/copy` | | `{id}` |
| `POST book/N/chapters` | as for preview, `titles`: one for each chapter, `after`: the chapter before them | Without `after` they go to the end. In between, the later ones get higher numbers, with everything known about them; that is refused while something runs. A title can be empty |
| `POST book/N/entries` | `ja`, `en` | `{id, known?}`. `known`: it is there already, and nothing was changed. A rejected name comes back, with this English |
| `GET book/N/export`, `GET book/N/japanese` | | an EPUB |

- `chapters`: `{id, position, title, title_en, lines, translated, done}`. `lines` counts the Japanese ones. A chapter without any has nothing to translate, and is `done`.
- `entries`: every name, the rejected ones too: `{id, ja, en, names: [{ja, en}], main, kind, type, gender, status, who, guess, choices: [[reading, English]], readings,
  chapters: [position], from_chapter, found_chapter, fixed, news, note}`. `status` is proposed, approved or rejected. `gender` is male, female or unknown. `kind` is character, place,
  group or term. Two more can occur: institution, shown as group, and slang, shown as term.
- `loose`: suggested spellings of words that aren't in the list yet: `{id, ja, value, reason, …}`.

**A chapter**

| Request | Body | Answer |
|---|---|---|
| `GET chapter/N` | | `{id, book_id, position, title, title_en, lines, scenes, named, begun, not_names, undo}` |
| `POST chapter/N/find` | `reader`: Gemma or Qwen | starts a job |
| `POST chapter/N/translate` | `reach`: scene or chapter. `first`: only this scene, again | starts a job |
| `POST chapter/N/research` | `first`, `note` | starts a job |
| `POST chapter/N/reset`, `…/undo` | `what`: names or translation | refused while something runs |
| `GET chapter/N/names` | | `{log}`: how the names were found |
| `GET chapter/N/trail/FIRST` | | `{log, lines, sent, terms, before, looked, people?, problem}` |
| `POST chapter/N` | `title`, `title_en` | Only what is sent is changed. Either can be empty. An empty `title_en` is written by PLaMo the next time it translates in the chapter |
| `DELETE chapter/N` | | Only what belongs to it goes. The names it brought stay in the book. Refused while something runs |

- `lines`: `{id, position, ja, en, japanese, edited, original, person, suggestion, problem, reason, learned, …}`. `japanese` is false for breaks and empty lines.
  `ja` has its furigana as 渉《わたる》. `original` is the Japanese before the user corrected it. `person` is PLaMo's English, if he or she was
  corrected. `suggestion` has up to three versions, one on each line, `problem` the user's comment, `reason` why.
- `scenes`: `{first, last, done, started, researched, stale, point}`. `first` and `last` are positions of lines, and `first` is how a scene is
  named everywhere. The list is empty until Translate has divided the chapter. A scene is also `done` if PLaMo was given a line and wrote nothing
  for it: the line stays empty, and is translated again when its Japanese is corrected.
- `named`: names were found to the end. `begun`: only partly. `undo`: which resets can be undone.
- In the trail, `sent` and `terms` are what PLaMo was told, and `before` the text it reads before the scene, `[[ja, en]]`, as it is now. `looked` is whether Gemma looked for what the scene leaves open. `lines` is what research found: `{text, about, quote, status (told or unsure), why, place: {chapter, line}?}`. `people` is the check
  of he and she: `{brief, asked: [[line, word, who, should be]], changed: [{line, ja, was, now}]}`.

**A line**

| Request | Body | |
|---|---|---|
| `POST line/N` | `en`, `ja` | Saves. An empty `en` goes back to PLaMo's English and changes nothing in a line the user didn't correct, an empty `ja` to the original. Without either, only the suggestions go |
| `POST line/N/suggest` | `note` | Starts a job. The result is in the line |
| `POST line/N/learn` | | Starts a job: use this correction for the rest of the book |
| `POST line/N/person` | | Takes back the corrected he or she |

**A name**

| Request | Body | |
|---|---|---|
| `POST entry/N` | any of `status` (approved, rejected), `kind`, `gender`, `from_chapter`, `who`, `fixed`, `main`, or `name` with `en`, `ja` or both | `{taken: id}` if another name already has that Japanese: nothing was changed, and the page asks whether to join them. Any change, or none, also accepts the name, and its "?" goes. The same when names are joined or a suggestion is accepted. New English is put into all lines at once, without a model |
| `POST entry/N/join` | `other` | The other one becomes a name of this one. The lines of both stay |
| `POST entry/N/unjoin` | `id`: one of `joined` in the profile | Takes a join back: each gets its own lines again |
| `POST entry/N/separate` | `name` | `{id}` of the new one |
| `GET entry/N/profile` | | `{who, facts, knows, joined, says, relations, findings, questions, suggestions}`. `who`: the first line, by Gemma. `facts` with `gemma`: hers too, from a joined name. `knows`: what the user said about two people |
| `POST entry/N/facts` | `text`, `from_chapter` | Adds notes of the user, one for each line. With `who: true` they take the place of Gemma's first line. `POST fact/N` with `text` or `from_chapter` changes one, `DELETE fact/N` removes it |
| `POST entry/N/relation` | `other`, `text`, `from_chapter` | Who the other one is to this name: "apprentice". Shown with both. `DELETE relation/N` removes it |
| `DELETE says/N` | | Removes what a chapter added |
| `POST suggestion/N` | `accept`, `into` | Without `accept` it is refused. `into`: the profile that stays when two are joined |
| `POST note/N` | `keep`, `entry`, `text`, `quote`, `chapter` | Makes a finding one of the user's notes. Without `keep` it is wrong and never used again |

**What runs**

`GET job` → `{busy, current: {kind, chapter, line?}?, waiting: [the same], scene: {chapter, first, phase}?, message, done, total, live: {model, thinking, tokens, seconds,
loading?}?, trail, left?, elapsed, error, version, result?}`. `POST stop` with `what`, a kind, or without it for everything.
- `kind`: names, translate, research, suggest, learn. A second one of the same kind is refused. The others wait. Finding names steps aside for them and goes on afterwards.
- `phase`: translate, people (checking he and she), open (looking for open points), research.
- `done` and `total` count pages for names. `left` is an estimate in seconds, if there is one.
- `result` is set after research `{scene, found}` and learn `{line, about: [name]}`.

**Steps of a log** (`log`, and `trail` while it runs). A step has one of these, and `model` if a model did it:
`part` [first, last line of the page], with `names`, `passed` (left out, and why), `suggested` (Sudachi's words and what Gemma said), `answers`; `decided`: names with what was
asked about each; `added`: what a page added to a name; `said`: a remark; `questions`; `words` with `blocks` (places in the book, `used` if they proved something); `open`: a question without an answer; `concluded`.
