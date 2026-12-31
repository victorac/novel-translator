# Novel translator

Translates Japanese novels into English on your own computer, with local models. It finds the names in a book and keeps track of
them, translates scene by scene, and makes it quick to read and correct the result.

![A chapter in Japanese and English, with its names](docs/chapter.png)

- **Names first.** A model finds the people, places, groups and terms of a chapter. You check them once, and they are spelled the same in the whole book.
- **He and she.** After a scene is translated, a second model checks who is meant and corrects the pronouns.
- **Corrections count.** What you correct is never overwritten, and is used from there on. If a scene relied on something you changed, you are offered to update it.
- **Suggestions and research.** For a line that sounds wrong, get up to three other versions. For a scene, ask a question, and the earlier chapters are searched for the answer.
- **Nothing hidden.** The trail shows what the models were told and asked, and what they answered.
- **Private.** Books stay on your computer. The models, the dictionaries and the optional tools are downloaded once.

Nothing starts by itself, and everything that runs can be stopped.

## What you need

- [Python](https://www.python.org) 3.9 or later
- [llama.cpp](https://github.com/ggml-org/llama.cpp), with `llama-server` on the path. On Windows: `winget install llama.cpp`
- [Node.js](https://nodejs.org) 22.12 or later, only to build the page
- A graphics card. It was made for one with 8 GB, and 16 GB of memory. One model is loaded at a time
- About 18 GB of disk space for the three models

## Start

Build the page once:

    cd page
    npm ci
    npm run build
    cd ..

Then start the app and open http://localhost:8765:

    python app.py

A model is downloaded the first time it is needed.

Optional, with the app closed: Sudachi, a Japanese dictionary with grammar, helps to find names.

    python install_tools.py

It is installed in the app's data folder and nowhere else, after a check for known vulnerabilities.

## Use

1. **Add a book:** an EPUB, a text file or pasted text. You see how it will be read before it is added. Furigana is kept.
2. **Find names.** Correct what is wrong. Suggested names are used as they are, so you don't have to approve them. A yellow "?" means that the reading is a guess.
3. **Next scene, or Whole chapter.**
4. **Read and correct.** Double-click a line to change it, in either language. Click a name to change its spelling, he or she, or what is known about it.
5. **Ask.** The magnifier next to a scene starts research. A "?" there shows what the scene leaves open.
6. **Save the English as an EPUB.**

| | |
|---|---|
| ![The card of a name, opened in the text](docs/small-card.png) | ![Correcting a line, with suggestions](docs/line.png) |
| ![The trail of a scene](docs/trail.png) | ![A book with its chapters and names](docs/book.png) |

## Settings

Environment variables, all optional:

| | |
|---|---|
| `NOVEL_DATA` | Where books are kept. Otherwise `NovelTranslator` in your home folder. Not in a synced folder: syncing an open database can damage it |
| `NOVEL_PORT` | Otherwise 8765 |
| `NOVEL_HOST` | `0.0.0.0` lets other computers on your home network open the app. It has no password. Otherwise only this computer can |
| `HF_HOME` | Where the models are kept, as for other Hugging Face tools |

`library.db` in the data folder has your books, names and English: that is the file to back up. `research.db` has what the models found out.

## The models

| Model | Does | Licence |
|---|---|---|
| [PLaMo 3 Translate 8B](https://huggingface.co/pfnet/plamo-3-translate-8b-GGUF) | Translates | [PLaMo Community License](https://plamo.preferredai.jp/info/plamo-community-license-en). It has terms of its own: read them, above all before any commercial use |
| [Gemma 4 12B](https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf) | Names, he and she, suggestions, research | Apache 2.0 |
| [Qwen3.5 9B](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF) | Divides a chapter into scenes. Can also find the names | Apache 2.0 |

## Dictionaries

How names and kanji are read comes from JMnedict, KANJIDIC2 and JMdict. They are the property of the
[Electronic Dictionary Research and Development Group](https://www.edrdg.org) and are used in conformance with its
[licence](https://www.edrdg.org/edrdg/licence.html). The most common names come from the
[Japanese Personal Name Dataset](https://github.com/shuheilocale/japanese-personal-name-dataset) (MIT). Sudachi is
[SudachiPy with SudachiDict](https://github.com/WorksApplications/sudachi.rs) (Apache 2.0). None of them is part of this repository: the app downloads them.

## More

- [How a book is translated](docs/translation.md): what each model is asked, and why
- [Development](docs/development.md): how the code is divided, the page, and every request

Only translate and share what you have the right to.

## Licence

The code is under the [MIT licence](LICENSE). The models and dictionaries have their own, listed above.
