import { ArrowRight, Check, LoaderCircle, Pencil, Square, Undo2, X } from "lucide-react"
import { type ReactNode, useEffect, useRef, useState } from "react"
import { learn, type Line, saveLine, stop, suggest, takeBackPerson } from "./api"
import type { Act } from "./names"
import { English, type Finder, inEnglish, Japanese } from "./names-in"
import { Button, IconButton } from "./ui/button"
import { onKeys } from "./ui/edit"
import { Input, Textarea } from "./ui/field"

/** What Gemma does with one line, and how far it is. */
export type Doing = { line: number; text: string } | null
export type LineWork = {
  suggesting: Doing; learning: Doing
  learned: Doing // what came of the correction used for the rest of the book
  onLearn: (line: number) => void
}
type Shared = { line: Line; findJa: Finder; findEn: Finder; busy: boolean; act: Act; work: LineWork }

/** The words that are different since he or she was corrected. */
export function swapped(line: Pick<Line, "person" | "en">) {
  const a = line.person.split(/\b/), b = line.en.split(/\b/)
  return a.length === b.length ? a.flatMap((was, n) => (was !== b[n] ? [[was, b[n]!] as const] : [])) : []
}

/** Each line keeps for itself whether it is open, so that opening another one loses nothing. */
export function Row({ both, only, ...shared }: Shared & { both: boolean; only: boolean }) {
  const { line, findJa, findEn, busy, act, work } = shared
  const [open, setOpen] = useState<"ja" | "en" | null>(null)
  const pencil = useRef<HTMLButtonElement>(null), back = useRef(false)
  useEffect(() => {
    if (!open && back.current) pencil.current?.focus({ preventScroll: true })
    back.current = !!open
  }, [open])
  if (open) return <Editor {...shared} start={open} onClose={() => setOpen(null)} />

  const changed = !!line.person && !line.edited && !!line.en, mine = !!line.edited || !!line.original
  const learning = work.learning?.line === line.id ? work.learning.text : "", learned = line.edited && line.learned && work.learned?.line === line.id ? work.learned.text : ""
  const below = "flex min-h-9 items-center gap-1.5 text-[13px] font-medium"
  return (
    <div data-line className={`group grid items-start gap-x-7 py-2 ${both ? "grid-cols-[minmax(0,1fr)_minmax(0,1fr)_44px]" : "grid-cols-[minmax(0,1fr)_44px]"}`}
      onDoubleClick={(e) => { const at = e.target as Element; if (!at.closest("button")) setOpen(at.closest('[lang="ja"]') ? "ja" : "en") }}>
      {!only && <p lang="ja" className="font-ja text-[17px]/[1.95] wrap-anywhere"><Japanese text={line.ja} find={findJa} /></p>}
      {(both || only) && (
        <div>
          <p lang="en" className="font-serif text-[19px]/[1.65] wrap-anywhere"><English text={line.en} find={findEn} /></p>
          {changed && (
            <button type="button" title="Take it back" disabled={busy} className={`${below} text-muted-foreground hover:text-foreground`} onClick={() => act(() => takeBackPerson(line.id))}>
              {swapped(line).map(([was, is], n) => <span key={n}><s>{was}</s> <span className="text-foreground">{is}</span></span>)}<Undo2 className="size-[15px]" />
            </button>
          )}
          {learning ? (
            <button type="button" title="Stop" className={`${below} text-muted-foreground hover:text-foreground`} onClick={() => act(() => stop("learn"))}><Square className="size-3 fill-current" />{learning}<Spinner /></button>
          ) : learned ? <p className={`${below} text-muted-foreground`}><span><English text={learned} find={findEn} /></span></p>
            : !!line.edited && !line.learned && !!line.en && (
              <button type="button" title="Gemma looks for what holds everywhere, such as a spelling or he and she" disabled={busy} className={`${below} text-primary hover:text-foreground`}
                onClick={() => act(async () => { await learn(line.id); work.onLearn(line.id) })}>Use for the rest of the book<ArrowRight className="size-[15px]" /></button>
            )}
        </div>
      )}
      <IconButton ref={pencil} label="Correct this line" className={`-my-1 ${mine ? "text-primary" : "opacity-45 group-hover:opacity-100 focus-visible:opacity-100"}`} onClick={() => setOpen("en")}><Pencil /></IconButton>
    </div>
  )
}

const Spinner = () => <LoaderCircle aria-hidden className="size-3.5 animate-spin" />

/** Both languages, and Gemma's help with the English. Only what was changed is saved, so that a translation made meanwhile stays. */
function Editor({ line, start, findJa, busy, act, work, onClose }: Shared & { start: "ja" | "en"; onClose: () => void }) {
  const [ja, setJa] = useState<string | null>(null)
  const [en, setEn] = useState<string | null>(null)
  const [note, setNote] = useState(line.problem)
  const first = useRef<HTMLTextAreaElement>(null), english = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const field = first.current ?? english.current
    field?.focus()
    field?.setSelectionRange(field.value.length, field.value.length)
  }, [])

  const doing = work.suggesting?.line === line.id ? work.suggesting.text : "", offers = line.suggestion ? line.suggestion.split("\n") : []
  function write(text: string) {
    setEn(text)
    english.current?.focus()
  }
  function close() {
    if (doing) void act(() => stop("suggest"))
    onClose()
  }
  async function save() {
    if (busy) return
    const what: { ja?: string; en?: string } = {}
    if (ja !== null && ja.trim() !== line.ja) what.ja = ja
    // PLaMo's own words again are no correction
    if (en !== null && en.trim() !== line.en) what.en = line.edited && en.trim() === line.before ? "" : en
    if (!Object.keys(what).length || (await act(() => saveLine(line.id, what)))) close()
  }
  const ask = () => { if (!busy && !doing) void act(() => suggest(line.id, note.trim())) }
  const field = "field-sizing-content min-h-20 resize-none px-3 py-2", keys = onKeys(save, close)
  return (
    <div data-line className="-mx-3 my-1.5 flex flex-col gap-2.5 rounded-xl bg-card p-3">
      <div className="grid gap-x-4 gap-y-2.5 min-[700px]:grid-cols-2">
        <div>
          <Textarea ref={start === "ja" ? first : undefined} lang="ja" aria-label="Japanese" className={`${field} font-ja text-[17px]/[1.75]`} value={ja ?? line.ja} onChange={(e) => setJa(e.target.value)} onKeyDown={keys} />
          {!!line.original && (ja ?? line.ja) !== line.original && <Back onClick={() => setJa(line.original)}>The original</Back>}
        </div>
        <div>
          <Textarea ref={english} lang="en" aria-label="English" className={`${field} font-serif text-[19px]/[1.5]`} value={en ?? line.en} onChange={(e) => setEn(e.target.value)} onKeyDown={keys} />
          {!!line.edited && !!line.before && (en ?? line.en) !== line.before && <Back onClick={() => write(line.before)}>PLaMo’s English</Back>}
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2">
        {line.en && (
          <>
            <Input aria-label="What’s wrong?" placeholder="What’s wrong?" className="h-10 min-w-40 flex-1" value={note} onChange={(e) => setNote(e.target.value)} onKeyDown={onKeys(ask, close)} />
            {doing
              ? <Button variant="secondary" className="h-10" disabled={busy} onClick={() => act(() => stop("suggest"))}><Square className="size-3.5 fill-current" />Stop<span className="font-normal text-muted-foreground">{doing}</span><Spinner /></Button>
              : <Button variant="secondary" className="h-10" title="Gemma looks through the book and writes the line again" disabled={busy} onClick={ask}>Suggest</Button>}
          </>
        )}
        <IconButton label="Cancel (Escape)" className="size-10" onClick={close}><X /></IconButton>
        <Button className="h-10" title="Save (Enter)" disabled={busy} onClick={save}><Check />Save</Button>
      </div>
      {!!offers.length && !doing && (
        <div>
          {offers.map((text) => <button key={text} type="button" lang="en" title="Use this line" aria-pressed={text === en} className="block w-full border-t border-border px-3 py-2 text-left font-serif text-[18px]/[1.5] wrap-anywhere hover:bg-secondary aria-pressed:bg-secondary" onClick={() => write(text)}>{text}</button>)}
          {line.reason && <p className="border-t border-border px-3 pt-2 text-[13px] text-muted-foreground">{inEnglish(line.reason, findJa)}</p>}
        </div>
      )}
    </div>
  )
}

const Back = ({ onClick, children }: { onClick: () => void; children: ReactNode }) => (
  <button type="button" className="flex min-h-9 items-center gap-1.5 px-1 text-[13px] text-muted-foreground hover:text-foreground" onClick={onClick}><Undo2 className="size-[15px]" />{children}</button>
)
