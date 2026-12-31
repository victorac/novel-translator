import { Check, X } from "lucide-react"
import { useEffect, useState } from "react"
import { addChapters, type FullBook, getBook, message } from "./api"
import { Paste, PickFile, useNewText } from "./new-text"
import { Furigana, Problem, Top } from "./parts"
import { Button, IconButton } from "./ui/button"
import { onKeys } from "./ui/edit"
import { Input, Select } from "./ui/field"

export function AddChapters({ id }: { id: number }) {
  const [book, setBook] = useState<FullBook | null>(null)
  const [after, setAfter] = useState<number | null>(null)
  // The user's own titles, each with the one it is instead of. If the text is divided differently, that one doesn't fit any more.
  const [titles, setTitles] = useState<Record<number, { found: string; own: string }>>({})
  const [saving, setSaving] = useState(false)
  const source = useNewText(), { setProblem } = source
  const here = `#/book/${id}`

  useEffect(() => {
    getBook(id).then(setBook, (error) => setProblem(message(error)))
  }, [id, setProblem])

  const chapters = source.preview?.chapters ?? [], before = book?.chapters.find((c) => c.id === after) ?? book?.chapters.at(-1)
  const title = (chapter: { title: string }, n: number) => (titles[n]?.found === chapter.title ? titles[n].own : chapter.title)
  const rename = (chapter: { title: string }, n: number, own: string) => setTitles({ ...titles, [n]: { found: chapter.title, own } })

  async function save() {
    setSaving(true)
    try {
      await addChapters(id, { ...source.body, titles: chapters.map(title), after: before?.id })
      location.hash = here
    } catch (error) {
      setProblem(message(error))
      setSaving(false)
    }
  }

  return (
    <>
      <Top>
        <IconButton label="Cancel" asChild><a href={here}><X /></a></IconButton>
        <h1 className="flex min-w-0 flex-wrap items-baseline gap-x-3 text-xl font-semibold">Add to <span lang="ja" className="font-ja font-normal wrap-anywhere">{book?.title}</span></h1>
        <span className="flex-1" />
        <PickFile source={source} />
        <Button disabled={!book || !source.current || !chapters.length || saving} onClick={save}><Check />Add{chapters.length > 1 ? ` ${chapters.length} chapters` : ""}</Button>
      </Top>
      <main className="mx-auto flex w-full max-w-[1400px] flex-wrap gap-8 p-7">
        <div className="min-w-0 flex-[1_1_460px]"><Paste source={source} autoFocus /></div>
        <section className="flex min-w-0 flex-[1_1_460px] flex-col gap-2">
          {book && !!chapters.length && (
            <>
              <div className="flex items-baseline gap-3">
                <h2 className="font-semibold">Becomes</h2>
                <span className="text-[13px] text-muted-foreground">{source.preview?.readings} furigana</span>
              </div>
              <ol className="flex max-h-[62vh] flex-col gap-2 overflow-y-auto">
                {chapters.map((chapter, n) => {
                  const number = (before?.position ?? 0) + n + 1
                  return (
                    <li key={n} className="flex flex-col gap-2 rounded-[10px] bg-card p-4">
                      <div className="flex items-center gap-3">
                        <span className="min-w-6 text-2xl font-semibold">{number}</span>
                        <Input lang="ja" aria-label={`Title of chapter ${number}`} placeholder="Title" className="font-ja text-[17px]" value={title(chapter, n)} onChange={(e) => rename(chapter, n, e.target.value)}
                          onKeyDown={(e) => onKeys(() => e.currentTarget.blur(), () => rename(chapter, n, chapter.title))(e)} />
                        <span className="text-[13px] whitespace-nowrap text-muted-foreground">{chapter.lines} {chapter.lines === 1 ? "line" : "lines"}</span>
                      </div>
                      <p lang="ja" className="ml-9 truncate font-ja text-sm/[2] text-muted-foreground"><Furigana text={chapter.first} /></p>
                    </li>
                  )
                })}
              </ol>
              {!!before && book.chapters.length > 1 && (
                <label className="mt-2 flex items-center gap-2.5 text-muted-foreground">
                  After
                  <Select lang="ja" className="font-ja text-foreground" value={before.id} onChange={(e) => setAfter(Number(e.target.value))}>
                    {book.chapters.toReversed().map((c) => <option key={c.id} value={c.id}>{c.position}　{c.title}</option>)}
                  </Select>
                </label>
              )}
            </>
          )}
        </section>
      </main>
      <Problem text={source.problem} onClose={() => setProblem("")} />
    </>
  )
}
