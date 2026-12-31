# Novel translator

A local web app that translates Japanese novels into English. `README.md` says how it is used, `docs/translation.md` how a book is
translated and why, `docs/development.md` how the code, the page and the requests work. Keep them true when something changes.

## Rules

- One question per request to a small model, with the context it needs, and a short answer.
- Local models only, one at a time. The server listens on 127.0.0.1 unless the user sets `NOVEL_HOST`.
- The server is Python's standard library only. Sudachi is optional and lives in the data folder. The page uses the packages in `page/package.json`. Before adding one:
  exact version, maintained, checked for known vulnerabilities.
- The page loads nothing from the internet.
- It must work for any novel: no word lists and no cases taken from one book.
- Text of a real novel never goes into code, prompts, tests, documents or git. Examples are made up.
- What the user wrote, approved or rejected is never overwritten, and what they rejected isn't suggested again.
- PLaMo is told only what the story has shown by then, and only what a Japanese line proves or the user wrote.
- Nothing starts by itself. What runs can be stopped, and a reset can be undone.
- Little text in the page. No warnings about lines.
- One way to do each thing. Fix causes, and remove what a change makes unnecessary.
- Existing libraries must keep working: new columns go in `NEW_COLUMNS`, one-time changes use `PRAGMA user_version`.
- Never test on a real library. Set `NOVEL_DATA` to a temporary folder.
