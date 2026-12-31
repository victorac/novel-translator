# How a book is translated

PLaMo translates well, but it sees one scene at a time, so it gets people wrong when the answer is elsewhere in the book. The app
finds the names, keeps what is known about them, gives PLaMo what helps it, and checks what it can't know.

## Principles

- **The Japanese is the only proof.** What a model says about the story reaches PLaMo only if a Japanese line shows it, or the user wrote it.
- **The user's decisions win,** and carry on into later scenes and chapters. The model suggests, the user corrects.
- **Nothing is used before the reader learns it.** Everything known has the chapter from which it holds.
- **Nothing starts by itself.** What runs can be stopped and goes on where it was. A reset can be undone.
- **Small questions.** A small model gets one question at a time, with the context it needs, and gives a short answer. The code runs the loop.
- **The code handles facts, the model decides what is uncertain.** There are no word lists and no rules that guess.
- **It works for any novel.** The examples in the prompts are made up. If a book has one of their names, the example gets another.

## Steps

| | Model | |
|---|---|---|
| Find names | Gemma or Qwen, with Sudachi | When the user clicks |
| Divide the chapter into scenes | Qwen | Before the first translation |
| Translate a scene | PLaMo | When the user clicks |
| Check he and she | Gemma | After it |
| Look for open points | Gemma | When the chapter is done |
| Suggest a line, research a scene | Gemma | When the user asks |

## The text

Furigana is part of the text and settles how a name is read. From a web page, an EPUB or a text file, it is brought into one form,
渉《わたる》. Other words in 《》, such as the names of skills, are stored in ≪≫, so that they aren't taken for readings. A reading that
only comes in a later chapter isn't used before: it could give something away.

## Find names

A chapter is read one page of 2,500 characters at a time. Each page is finished and saved before the next, so what the user corrects
counts from the next page on, and a stopped job goes on with the page it was at.

**Finding.** The model lists the names on the page. That finds whole names, such as 三日月堂. Sudachi suggests more words, and the model
says for each what it is: a person, a place, a group, a named thing or no name. That finds short ones. The app only checks facts: whether it is in the text, whether the book
has it already, and whether the user rejected it. What was left out stays in a closed list and can be taken with a click.

**The card.** For a new name, the model sees the page and the cards of names nearby, and answers in four lines: who or what it is, its type, whether
it is somebody known, and man or woman. "Can't tell" is an answer. When the name comes up again, the model is asked what this page adds. That is added
with its chapter, and the card is never rewritten by a model. That two names are one person is only suggested to the user.

**The English.** It is settled in this order:
1. the furigana;
2. the names of this book: a known name inside a new one keeps its spelling;
3. the dictionaries. For a place or a group, Gemma is first asked whether a part is a name or a word, because nearly every kanji is also a surname. Then comes the most usual reading for a surname
   or a first name, a man or a woman;
4. the reading Sudachi gives it in this sentence, or Gemma's choice from the list of readings. It never makes one up.

Foreign names are written by Gemma, with the text around them. A name that no dictionary has is read by PLaMo at the end of the chapter. What isn't
certain is marked "?", with the other readings to choose from.

**Names belong to the book.** A name is decided once, for all chapters, and a chapter shows those that appear in it. A name inside a longer one doesn't count
as that name. A rejected name isn't suggested again, and can be brought back.

## Translate

PLaMo gets for each scene:
- the spelling of the names in it, as its glossary. A wording marked Flexible is only mentioned in the context, because PLaMo follows the glossary to the letter;
- he or she, as far as the reader knows it by then;
- what the user wrote about the names, and what research found with proof;
- the 2,500 Japanese characters before the scene with their English, as the user left it.

The text before does more for PLaMo than a description of the scene, which hardly changes what it writes. A name also counts more than what is said about
somebody, so the English name of a woman should be a woman's name.

Lines the user wrote are kept, and PLaMo sees them. Breaks marked by the author stay. The translation stops after a scene, so that corrections help
the next one, or goes on to the end of the chapter.

## He and she

Japanese often leaves out who does something, so this is where a translation goes wrong most easily. A small model that is asked to find mistakes mostly says
that there are none. So the work is divided:
1. Gemma writes a brief on the scene in Japanese: who tells it, who is there and what happens. It uses the Japanese and the cards, never an earlier brief, because a wrong guess would spread.
2. The code finds every he and she in the English.
3. Gemma says who is meant by each.
4. The code compares that with the card, because the user has seen it. If the card doesn't say, what Gemma answered counts.
5. Gemma writes only the wrong lines again. Nothing but the pronoun may change.

The user sees each correction and can take it back with a click. If a scene has no such words, Gemma isn't loaded.

## Open points and research

When a chapter is done, Gemma is asked for each scene what the translator had to guess. If there is something, the scene gets a "?". It shows where to look, and isn't a warning.

Research runs when the user asks for it:
1. **The question** is the user's, or the open point of the scene, or up to three of Gemma's own.
2. **The words** to look for are suggested by Gemma. The app searches the earlier chapters with them and finds up to four places.
3. **The answer** is one sentence, only from those lines and the scene, or no.
4. **The proof** is the line that shows it. Without one, the answer is shown as doubtful and isn't used.

If something was proven, PLaMo translates the scene again with it, and later scenes get it too.

## Corrections

- **A line.** Both languages can be corrected, and both can go back to what they were. For a suggestion, Gemma looks through the book first. The user's comment says what is meant, and isn't wording to copy.
- **For the rest of the book.** For a corrected line the user picks, Gemma compares the old and the new English and suggests what follows: a spelling, he or she, or a note.
- **What depends on a change** is marked, and only translated again when the user says so. A new spelling is put into every line without a model.

## Further reading

- Researching a searchable text on demand: https://arxiv.org/abs/2511.18423
- Letting code run the loop, not a small model: https://arxiv.org/abs/2605.03312
- Why notes shouldn't be rewritten from themselves: https://arxiv.org/abs/2609.36130
- Checking notes before they are used: https://arxiv.org/abs/2607.22962
- How well models read Japanese names: https://arxiv.org/abs/2607.00664
