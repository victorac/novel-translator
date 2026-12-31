import { Check, X } from "lucide-react"
import { useState } from "react"
import { addBook, message, type Preview } from "./api"
import { Paste, PickFile, useNewText } from "./new-text"
import { Furigana, Problem, Top } from "./parts"
import { Button, IconButton } from "./ui/button"
import { Input } from "./ui/field"

export function AddBook() {
  const [title, setTitle] = useState("")
  const [saving, setSaving] = useState(false)
  const source = useNewText(title)

  async function save() {
    setSaving(true)
    try {
      await addBook(source.body)
      location.hash = "#/"
    } catch (error) {
      source.setProblem(message(error))
      setSaving(false)
    }
  }

  return (
    <>
      <Top>
        <IconButton label="Cancel" asChild><a href="#/"><X /></a></IconButton>
        <h1 className="text-xl font-semibold">Add a book</h1>
        <span className="flex-1" />
        <PickFile source={source} />
        <Button disabled={!source.current || saving} onClick={save}><Check />Add</Button>
      </Top>
      <main className="mx-auto flex w-full max-w-[1400px] flex-wrap gap-8 p-7">
        <div className="flex min-w-0 flex-[1_1_460px] flex-col gap-5">
          <label className="flex flex-col gap-2 font-semibold">
            Title
            <Input lang="ja" className="font-ja text-lg font-normal" placeholder={source.file ? source.preview?.title : ""} value={title} onChange={(e) => setTitle(e.target.value)} />
          </label>
          <Paste source={source} />
        </div>
        <section className="flex min-w-0 flex-[1_1_460px] flex-col gap-2" aria-live="polite">
          {source.preview && <Becomes preview={source.preview} />}
        </section>
      </main>
      <Problem text={source.problem} onClose={() => source.setProblem("")} />
    </>
  )
}

function Becomes({ preview }: { preview: Preview }) {
  return (
    <>
      <div className="flex items-baseline gap-3">
        <h2 className="font-semibold">Becomes</h2>
        <span className="text-[13px] text-muted-foreground">{preview.readings} furigana</span>
      </div>
      <div lang="ja" className="rounded-[10px] bg-card px-4 py-3 font-ja text-base/[2.1]">
        {preview.start.map((line, n) => <p key={n}><Furigana text={line} /></p>)}
      </div>
      <ol className="max-h-[60vh] overflow-y-auto">
        {preview.chapters.map((chapter, n) => (
          <li key={n} className="flex items-baseline gap-3 border-b border-border px-1 py-2.5">
            <span className="min-w-7 font-semibold text-muted-foreground">{n + 1}</span>
            <span lang="ja" className="min-w-0 flex-1 font-ja text-[17px] wrap-anywhere">{chapter.title ? <Furigana text={chapter.title} /> : <span className="text-muted-foreground">—</span>}</span>
            <span className="text-[13px] text-muted-foreground">{chapter.lines} {chapter.lines === 1 ? "line" : "lines"}</span>
          </li>
        ))}
      </ol>
    </>
  )
}
