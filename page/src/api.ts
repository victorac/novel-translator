export type Chapter = { id: number; position: number; begun: boolean; done: boolean }
export type Book = { id: number; title: string; chapters: Chapter[] }
export type BookChapter = { id: number; position: number; title: string; title_en: string; lines: number; translated: number; done: boolean }
export type Kind = "character" | "place" | "group" | "institution" | "slang" | "term"
export type Entry = {
  id: number; ja: string; names: { ja: string; en: string }[]; main: string; kind: Kind; status: "proposed" | "approved" | "rejected"
  gender: "female" | "male" | "unknown"; guess: number; news: boolean; readings: string[]; chapters: number[]
  choices: [string, string][]; fixed: number; about: string; found_chapter: number; from_chapter: number
}
/** gemma: Gemma wrote it. knows: the name is to’s text if mine, otherwise the other way round. joined: cards that became a part of this one. */
export type Profile = {
  who: string // the first line, by Gemma, until the user changes it
  facts: { id: number; text: string; from_chapter: number; gemma: number }[]
  says: { id: number; chapter: number; says: string }[]
  knows: { id: number; to: number; mine: boolean; text: string; from_chapter: number }[]
  joined: { id: number; names: string[] }[]
  relations: (Finding & { to: number })[]
  findings: Finding[]
  questions: (Finding & { answer: string })[]
  suggestions: { id: number; kind: string; to?: number; value?: string; name?: string; quote: string }[]
}
type Finding = { id: number; text: string; quote: string; chapter: number; checked: boolean }
export type Loose = { id: number; ja: string; value: string }
/** before: PLaMo’s English, if the user corrected it. suggestion: Gemma’s versions, one on each line, with the comment (problem) and why (reason). */
export type Line = { id: number; position: number; ja: string; en: string; japanese: boolean; edited: number; original: string; person: string
  before: string; learned: number; suggestion: string; problem: string; reason: string }
export type Scene = { first: number; last: number; done: boolean; started: boolean; researched: boolean; stale: boolean; point: string }
export type Reset = "names" | "translation"
export type FullChapter = {
  id: number; position: number; title: string; title_en: string; lines: Line[]; scenes: Scene[]
  named: boolean; begun: boolean; not_names: string[]; undo: Reset[]
}
export type JobKind = "names" | "translate" | "research" | "suggest" | "learn"
export type Running = { kind: JobKind; chapter: number; line?: number; first?: number }
export type Job = {
  busy: boolean; current: Running | null; waiting: Running[]; scene: { chapter: number; first: number; phase: "translate" | "people" | "open" | "research" } | null
  message: string; done: number; total: number; live: { model: string; thinking: string; tokens: number; seconds: number; loading?: boolean } | null
  trail: LogStep[]; left: number | null; elapsed: number; error: string; version: number
  result: { line?: number; about?: string[] } | null
}
/** One step of what the models did. It has one of these, and the model if one did it. */
export type LogStep = {
  model?: string
  part?: number[] // first and last line of the page that was read for names, with what came of it in the next step
  names?: { ja: string; en?: string }[]; passed?: { ja: string; why: string }[]; suggested?: { ja: string; kind: string }[]; answers?: { lines: number[]; said: string; cut?: boolean }[]
  decided?: { ja: string; en?: string; read?: string; guess?: number; who?: string; same?: string; asked?: { question: string; answer: string }[] }[]
  not_names?: string[]; added?: { ja: string; says?: string }[]; said?: string
  questions?: string[]; words?: string; blocks?: { chapter: number; line: number; ja: string; used: boolean }[]; open?: string; concluded?: boolean
}
/** sent and terms: what PLaMo was told. before: [Japanese, English] of the text it read before the scene. looked: whether Gemma looked for what is left open. lines: what research found. people: the check of he and she, [line, word, who, what it should be]. */
export type SceneTrail = {
  log: LogStep[]; sent?: string[]; terms?: [string, string][]
  lines?: { text: string; quote: string; status: string; why: string; place?: { chapter: number; line: number } | null }[]
  before?: [string, string][]; looked?: boolean
  people?: { brief: string; asked: [number, string, string, string][]; changed: { line: number; ja: string; was: string; now: string }[] } | null
}
export type FullBook = { id: number; title: string; notes: string; reader: string; loose: Loose[]; chapters: BookChapter[]; entries: Entry[] }
export type NewText = { title: string; text: string; filename?: string; file?: string }
export type Preview = { title: string; chapters: { title: string; lines: number; first: string }[]; readings: number; start: string[] }

async function call<T>(method: "GET" | "POST" | "DELETE", path: string, body?: object): Promise<T> {
  let response: Response
  try {
    response = await fetch("/api/" + path, { method, headers: { "Content-Type": "application/json" }, body: method === "GET" ? undefined : JSON.stringify(body ?? {}) })
  } catch {
    throw new Error("The app isn’t running.")
  }
  const answer = await response.json()
  if (!response.ok) throw new Error(answer.error || "That didn’t work.")
  return answer
}

export const getBooks = () => call<Book[]>("GET", "books")
export const getBook = (id: number) => call<FullBook>("GET", `book/${id}`)
export const saveNotes = (id: number, notes: string) => call("POST", `book/${id}`, { notes })
export const renameChapter = (id: number, titles: { title?: string; title_en?: string }) => call("POST", `chapter/${id}`, titles)
export const deleteChapter = (id: number) => call("DELETE", `chapter/${id}`)
export const addName = (book: number, ja: string, en: string) => call<{ id: number; known: boolean }>("POST", `book/${book}/entries`, { ja, en })
export const bringBack = (entry: number) => call("POST", `entry/${entry}`, { status: "approved" })
export const accept = (entry: number) => call("POST", `entry/${entry}`)
export const reject = (entry: number) => call("POST", `entry/${entry}`, { status: "rejected" })
/** into: the card that stays, if two become one. */
export const answerSuggestion = (id: number, right: boolean, into?: number) => call("POST", `suggestion/${id}`, right ? { accept: true, into } : {})
export const getProfile = (entry: number) => call<Profile>("GET", `entry/${entry}/profile`)
/** name: which of its names, in Japanese, gets this English or Japanese. taken: another card has that Japanese, so nothing was changed. */
export const changeName = (entry: number, what: { name?: string; en?: string; ja?: string; main?: string; kind?: Kind; gender?: Entry["gender"]; from_chapter?: number; fixed?: boolean; who?: string }) =>
  call<{ taken?: number }>("POST", `entry/${entry}`, what)
export const join = (entry: number, other: number) => call("POST", `entry/${entry}/join`, { other })
export const unjoin = (entry: number, id: number) => call("POST", `entry/${entry}/unjoin`, { id })
export const separate = (entry: number, name: string) => call("POST", `entry/${entry}/separate`, { name })
/** who: they take the place of the line Gemma wrote. */
export const addLines = (entry: number, text: string, from_chapter: number, who = false) => call("POST", `entry/${entry}/facts`, { text, from_chapter, who })
export const changeLine = (id: number, what: { text?: string; from_chapter?: number }) => call("POST", `fact/${id}`, what)
export const removeLine = (id: number) => call("DELETE", `fact/${id}`)
export const removeSays = (id: number) => call("DELETE", `says/${id}`)
export const addRelation = (entry: number, other: number, text: string, from_chapter: number) => call("POST", `entry/${entry}/relation`, { other, text, from_chapter })
export const removeRelation = (id: number) => call("DELETE", `relation/${id}`)
/** right: it becomes one of the user's lines on this card. Otherwise it is wrong and never used again. */
export const answerFinding = (id: number, right?: Finding & { entry: number }) => call("POST", `note/${id}`, right ? { ...right, keep: true } : {})
export const getChapter = (id: number) => call<FullChapter>("GET", `chapter/${id}`)
export const findNames = (chapter: number, reader: string) => call("POST", `chapter/${chapter}/find`, { reader })
/** first: only the scene that begins with this line, again. */
export const translate = (chapter: number, what: { reach?: "scene" | "chapter"; first?: number }) => call("POST", `chapter/${chapter}/translate`, what)
/** first: the first line of the scene. note: what looks wrong, or nothing for what the scene leaves open. */
export const research = (chapter: number, first: number, note: string) => call("POST", `chapter/${chapter}/research`, { first, note })
export const getTrail = (chapter: number, first: number) => call<SceneTrail>("GET", `chapter/${chapter}/trail/${first}`)
export const getNamesTrail = (chapter: number) => call<SceneTrail>("GET", `chapter/${chapter}/names`)
export const stop = (what: JobKind) => call("POST", "stop", { what })
export const reset = (chapter: number, what: Reset) => call("POST", `chapter/${chapter}/reset`, { what })
export const undoReset = (chapter: number, what: Reset) => call("POST", `chapter/${chapter}/undo`, { what })
/** Only what is given. Empty English goes back to PLaMo’s, empty Japanese to the original. */
export const saveLine = (line: number, what: { ja?: string; en?: string }) => call("POST", `line/${line}`, what)
export const suggest = (line: number, note: string) => call("POST", `line/${line}/suggest`, { note })
export const learn = (line: number) => call("POST", `line/${line}/learn`)
export const takeBackPerson = (line: number) => call("POST", `line/${line}/person`)
/** What the app is doing. version changes with everything it does on its own, such as each translated piece of a scene. */
export const getJob = () => call<Job>("GET", "job")
export const renameBook = (id: number, title: string) => call("POST", `book/${id}`, { title })
export const copyBook = (id: number) => call<{ id: number }>("POST", `book/${id}/copy`)
export const deleteBook = (id: number) => call("DELETE", `book/${id}`)
export const addBook = (text: NewText) => call<{ id: number }>("POST", "books", text)
/** after: the chapter before the new ones, otherwise the last. titles: one for each chapter of the preview. */
export const addChapters = (book: number, text: NewText & { titles: string[]; after?: number }) => call("POST", `book/${book}/chapters`, text)
export const previewText = (text: NewText) => call<Preview>("POST", "preview", text)
/** What was copied from a web page, as text with its furigana. */
export const markedText = (page: string) => call<{ text: string }>("POST", "marked", { page })
export const englishFile = (id: number) => `/api/book/${id}/export`
export const japaneseFile = (id: number) => `/api/book/${id}/japanese`

/** The chapter that was open last, otherwise the first that isn't finished. */
export function nextChapter<C extends { id: number; done: boolean }>(book: { id: number; chapters: C[] }): C | undefined {
  const last = recall<number>(`chapter-${book.id}`)
  return book.chapters.find((c) => c.id === last) ?? book.chapters.find((c) => !c.done) ?? book.chapters[0]
}

/** What is kept in this browser. */
export function recall<T>(key: string): T | null {
  try {
    return JSON.parse(localStorage.getItem("novel-" + key) ?? "null")
  } catch {
    return null
  }
}
export function remember(key: string, value: unknown) {
  try {
    localStorage.setItem("novel-" + key, JSON.stringify(value))
  } catch { /* then it isn't kept */ }
}

export const message = (error: unknown) => (error instanceof Error ? error.message : "That didn’t work.")
