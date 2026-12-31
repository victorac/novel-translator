import { FileText, X } from "lucide-react"
import { type ClipboardEvent, useEffect, useRef, useState } from "react"
import { markedText, message, type NewText, type Preview, previewText } from "./api"
import { Button, IconButton } from "./ui/button"
import { Textarea } from "./ui/field"

const read = (file: File) => new Promise<string>((done, fail) => {
  const reader = new FileReader()
  reader.onload = () => done(String(reader.result).split(",")[1] ?? "")
  reader.onerror = () => fail(new Error("The file could not be read."))
  reader.readAsDataURL(file)
})

/** A pasted text or a file, and how it will be read. For a new book, and for new chapters. */
export function useNewText(title = "") {
  const [text, setText] = useState("")
  const [file, setFile] = useState<{ filename: string; file: string } | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [current, setCurrent] = useState(false) // whether the preview is of the text as it is now
  const [problem, setProblem] = useState("")
  const area = useRef<HTMLTextAreaElement>(null)
  const empty = !file && !text.trim()
  const body: NewText = { title: title.trim(), text, ...file }

  // How it will be read, a moment after the last change. An answer to an older text is dropped.
  useEffect(() => {
    setCurrent(false)
    if (empty) { setPreview(null); setProblem(""); return }
    let wanted = true
    const timer = setTimeout(async () => {
      try {
        const seen = await previewText({ title: title.trim(), text, ...file })
        if (wanted) { setPreview(seen); setCurrent(true); setProblem("") }
      } catch (error) {
        if (wanted) { setPreview(null); setProblem(message(error)) }
      }
    }, 400)
    return () => { wanted = false; clearTimeout(timer) }
  }, [title, text, file, empty])

  async function pick(chosen: File | undefined) {
    if (!chosen) return
    try {
      setFile({ filename: chosen.name, file: await read(chosen) })
    } catch (error) {
      setProblem(message(error))
    }
  }

  // A web page puts its furigana on the clipboard too, but only in the version with formatting.
  async function paste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const page = event.clipboardData.getData("text/html"), plain = event.clipboardData.getData("text/plain")
    if (!/<ruby[\s>]/i.test(page)) return
    event.preventDefault()
    let pasted = plain
    try {
      pasted = (await markedText(page)).text
    } catch (error) {
      setProblem(message(error))
    }
    const field = area.current
    if (!field) return
    field.setRangeText(pasted, field.selectionStart, field.selectionEnd, "end")
    setText(field.value)
  }

  return { body, text, setText, file, setFile, preview, current, problem, setProblem, area, pick, paste }
}

type Source = ReturnType<typeof useNewText>

export function PickFile({ source }: { source: Source }) {
  const picker = useRef<HTMLInputElement>(null)
  return (
    <>
      <input ref={picker} type="file" accept=".epub,.txt,.md" hidden onChange={(e) => { void source.pick(e.target.files?.[0]); e.target.value = "" }} />
      <Button variant="secondary" onClick={() => picker.current?.click()}><FileText />EPUB or text file</Button>
    </>
  )
}

export function Paste({ source, autoFocus }: { source: Source; autoFocus?: boolean }) {
  if (source.file) {
    return (
      <div className="flex items-center gap-3 rounded-lg bg-card py-1.5 pr-1.5 pl-4">
        <FileText className="size-[18px] shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 wrap-anywhere">{source.file.filename}</span>
        <IconButton label="Use another text" onClick={() => source.setFile(null)}><X /></IconButton>
      </div>
    )
  }
  return (
    <label className="flex flex-col gap-2 font-semibold">
      Paste
      <Textarea ref={source.area} rows={16} autoFocus={autoFocus} lang="ja" className="font-ja text-base/[1.9] font-normal" value={source.text} onChange={(e) => source.setText(e.target.value)} onPaste={source.paste} />
    </label>
  )
}
