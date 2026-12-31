import { ChevronLeft, Download, Pencil, Play, Plus, Trash2 } from "lucide-react"
import { type ReactNode, useRef, useState } from "react"
import { Card } from "./card"
import { type BookChapter, deleteChapter, englishFile, getBook, japaneseFile, nextChapter, renameBook, renameChapter, saveNotes } from "./api"
import { Names } from "./names"
import { Bar, Furigana, Problem, RailEdge, Top } from "./parts"
import { Ask } from "./ui/ask"
import { Button, IconButton } from "./ui/button"
import { EditLine, onKeys } from "./ui/edit"
import { Textarea } from "./ui/field"
import { useLoaded } from "./use-loaded"

type Field = "title" | "title_en"

export function BookPage({ id, name }: { id: number; name: number | null }) {
  const { data: book, busy, act, problem, setProblem } = useLoaded(() => getBook(id))
  const [renaming, setRenaming] = useState(false)
  const [editing, setEditing] = useState<{ chapter: number; field: Field } | null>(null)
  const [picked, setPicked] = useState(name) // the name whose card is open
  const [deleting, setDeleting] = useState<BookChapter | null>(null)
  const back = <IconButton label="Books" asChild><a href="#/"><ChevronLeft /></a></IconButton>
  if (!book) return <><Top>{back}</Top><Problem text={problem} onClose={() => setProblem("")} /></>

  const entry = book.entries.find((e) => e.id === picked && e.status !== "rejected")
  const next = nextChapter(book), add = `#/book/${id}/add`
  const title = (chapter: BookChapter, field: Field) => {
    const english = field === "title_en", label = `${english ? "English" : "Japanese"} title of chapter ${chapter.position}`, look = english ? "font-serif text-[17px]" : "font-ja text-base"
    if (editing?.chapter === chapter.id && editing.field === field) {
      return <EditLine label={label} lang={english ? "en" : "ja"} value={chapter[field]} mayBeEmpty busy={busy} className={look} onClose={() => setEditing(null)} onSave={(text) => act(() => renameChapter(chapter.id, { [field]: text }))} />
    }
    return (
      <button type="button" title="Click to change" aria-label={`${label}: ${chapter[field] || "none"}`} lang={english ? "en" : "ja"} className={`${look} min-h-11 w-full text-left wrap-anywhere hover:text-white`} onClick={() => setEditing({ chapter: chapter.id, field })}>
        {chapter[field] ? <Furigana text={chapter[field]} /> : <span className="text-muted-foreground">—</span>}
      </button>
    )
  }

  return (
    <>
      <Top>
        {back}
        {renaming ? (
          <div className="flex max-w-xl flex-1"><EditLine label="Title" value={book.title} busy={busy} className="font-ja text-xl" onClose={() => setRenaming(false)} onSave={(text) => act(() => renameBook(id, text))} /></div>
        ) : (
          <>
            <h1 lang="ja" className="min-w-0 font-ja text-xl font-semibold wrap-anywhere">{book.title}</h1>
            <IconButton label="Rename" onClick={() => setRenaming(true)}><Pencil /></IconButton>
          </>
        )}
        <span className="flex-1" />
        <Save label="Save the Japanese as an EPUB" href={book.chapters.length ? japaneseFile(id) : ""}><span lang="ja">あ</span></Save>
        <Save label="Save the English as an EPUB" href={book.chapters.some((c) => c.translated) ? englishFile(id) : ""}>A</Save>
        <Button variant="secondary" asChild><a href={add}><Plus />Chapter</a></Button>
        {next && <Button asChild><a href={`#/book/${id}/${next.id}`}><Play className="size-[15px]" />Chapter {next.position}</a></Button>}
      </Top>
      <div className="mx-auto flex w-full max-w-[1400px] flex-wrap items-start gap-8 p-7">
        <main className="min-w-0 flex-[999_1_560px] overflow-x-auto min-[1040px]:basis-0">
          <h2 className="sr-only">Chapters</h2>
          <table className="w-full min-w-[760px] table-fixed border-separate border-spacing-0">
            <thead>
              <tr className="text-left text-[13px] text-muted-foreground *:border-b *:border-border *:px-3 *:pb-2.5 *:font-medium">
                <th scope="col" className="w-[7%]">No.</th>
                <th scope="col" className="w-[29%]">Japanese</th>
                <th scope="col" className="w-[31%]">English</th>
                <th scope="col" className="w-[13%]">Translated</th>
                <td className="w-[20%]" />
              </tr>
            </thead>
            <tbody>
              {book.chapters.map((c) => (
                <tr key={c.id} className="*:border-b *:border-border *:px-3 *:py-2.5">
                  <th scope="row" className="text-left font-semibold text-muted-foreground">{c.position}</th>
                  <td>{title(c, "title")}</td>
                  <td>{title(c, "title_en")}</td>
                  {c.lines ? <td title={`${c.translated} of ${c.lines} lines`}><Bar part={c.done ? 1 : c.translated / c.lines} /></td> : <td className="text-muted-foreground" title="Nothing to translate">—</td>}
                  <td>
                    <div className="flex justify-end">
                      <Button variant="secondary" asChild><a href={`#/book/${id}/${c.id}`} aria-label={`Chapter ${c.position}`}>{c.done ? "Read" : c.translated ? "Go on" : "Open"}</a></Button>
                      <IconButton label="Delete this chapter" disabled={busy} onClick={() => setDeleting(c)}><Trash2 /></IconButton>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <a href={add} className="mt-4 flex min-h-14 items-center justify-center gap-2 rounded-lg border border-dashed border-input text-muted-foreground hover:text-foreground">
            <Plus className="size-[18px]" />Paste chapter {(book.chapters.at(-1)?.position ?? 0) + 1}
          </a>
        </main>
        <RailEdge className="-mx-4 self-stretch" />
        <aside className="flex max-w-full min-w-0 flex-[1_1_320px] flex-col gap-5 min-[1040px]:flex-[0_0_clamp(300px,var(--rail),50vw)]">
          {entry && <Card key={entry.id} book={book} entry={entry} act={act} onPick={setPicked} onClose={() => setPicked(null)} />}
          <div className={entry ? "hidden" : "contents"}>
            <Notes saved={book.notes} onSave={(notes) => act(() => saveNotes(id, notes))} />
            <Names book={book} busy={busy} act={act} onProblem={setProblem} onPick={setPicked} />
          </div>
        </aside>
      </div>
      {deleting && (
        <Ask title={`Delete chapter ${deleting.position}?`} text="Its Japanese and English go. The names stay in the book. This can’t be undone." action="Delete" onClose={() => setDeleting(null)} onAction={() => act(() => deleteChapter(deleting.id))} />
      )}
      <Problem text={problem} onClose={() => setProblem("")} />
    </>
  )
}

function Save({ label, href, children }: { label: string; href: string; children: ReactNode }) {
  const inside = <><Download />{children}</>
  return href
    ? <Button variant="ghost" className="gap-1 px-3" aria-label={label} title={label} asChild><a href={href} download>{inside}</a></Button>
    : <Button variant="ghost" className="gap-1 px-3" aria-label={label} title={label} disabled>{inside}</Button>
}

/** Enter saves, and so does leaving the field. What is being typed is never replaced by what is loaded meanwhile. */
function Notes({ saved, onSave }: { saved: string; onSave: (notes: string) => Promise<boolean> }) {
  const [shown, setShown] = useState<string | null>(null)
  const typed = useRef<string | null>(null) // what isn't saved yet
  function type(text: string | null) {
    typed.current = text
    setShown(text)
  }
  async function save() {
    const text = typed.current
    if (text === null) return
    typed.current = null
    const worked = text.trim() === saved || (await onSave(text))
    if (typed.current !== null) return // typing went on
    if (worked) setShown(null)
    else typed.current = text
  }
  return (
    <label className="flex flex-col gap-2 font-semibold">
      Story notes
      <Textarea rows={3} className="field-sizing-content min-h-24 px-3 py-2.5 font-normal" value={shown ?? saved} onChange={(e) => type(e.target.value)} onBlur={save}
        onKeyDown={(e) => onKeys(() => { void save(); e.currentTarget.blur() }, () => { type(null); e.currentTarget.blur() })(e)} />
    </label>
  )
}
