import { ArrowDown, ArrowUp, Check, ChevronDown, ChevronLeft, ChevronRight, Pencil, Plus, Star, Trash2, Undo2, Unlink, X } from "lucide-react"
import { type ComponentProps, type ReactNode, useEffect, useRef, useState } from "react"
import {
  accept, addLines, addRelation, answerFinding, answerSuggestion, changeLine, changeName, type Entry, type FullBook, getProfile, join, type Profile, reject,
  removeLine, removeRelation, removeSays, separate, unjoin,
} from "./api"
import { type Act, GROUPS, groupOf, hit, KindIcon, mainName, toCheck } from "./names"
import { Ask } from "./ui/ask"
import { Button, IconButton } from "./ui/button"
import { onKeys, SavedField } from "./ui/edit"
import { Input, Select } from "./ui/field"
import { cn } from "cn"

/** Where the name is in the text: at is the place shown now, counted from 0. */
export type Places = { at: number; of: number; go: (by: number) => void }
type Shared = { book: FullBook; entry: Entry; act: Act; places?: Places; onClose: () => void }

/* ---------- what both cards have ---------- */

/** Text that can be changed looks like text. Its box shows when the mouse is on it or while typing in it. */
const QUIET = "-mx-2 w-[calc(100%+1rem)] border-transparent bg-transparent px-2 hover:border-input focus:bg-background"
const PICKED = "aria-pressed:bg-track aria-pressed:text-foreground"
const NUMBER = "min-w-6 rounded bg-background px-1.5 text-center text-[13px]/6 text-muted-foreground"
const Small = ({ className, ...props }: ComponentProps<typeof IconButton>) => <IconButton className={cn("size-9 [&_svg:not([class*='size-'])]:size-4", className)} {...props} />

function Steps({ at, of, go }: Places) {
  return (
    <div className="flex items-center">
      <Small label="Place before" onClick={() => go(-1)}><ArrowUp /></Small>
      <span className="min-w-11 text-center text-[13px] text-muted-foreground">{at + 1} of {of}</span>
      <Small label="Next place" onClick={() => go(1)}><ArrowDown /></Small>
    </div>
  )
}

const Right = ({ entry, act }: { entry: Entry; act: Act }) => toCheck(entry) && <Button variant="ghost" className="h-9 gap-1.5 px-2.5 text-sm text-good" onClick={() => act(() => accept(entry.id))}><Check />Right</Button>

/** One of a few. */
function Choice<T>({ label, options, now, onPick }: { label: string; options: readonly (readonly [T, string, string?])[]; now: T; onPick: (value: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-fit rounded-lg bg-background p-0.5">
      {options.map(([value, text, title]) => (
        <button key={text} type="button" title={title} aria-pressed={value === now} className={`h-8 min-w-9 rounded-md px-2.5 text-sm font-medium text-muted-foreground hover:text-foreground ${PICKED}`} onClick={() => value !== now && onPick(value)}>{text}</button>
      ))}
    </div>
  )
}

/** The main name in both languages, how else it can be read, and he or she or how strictly it is used. */
function NameFields({ book, entry, act, children }: Omit<Shared, "onClose"> & { children?: ReactNode }) {
  const [taken, setTaken] = useState<Entry | null>(null) // the card that has the Japanese that was typed
  const { ja, en } = mainName(entry), person = groupOf(entry.kind).kind === "character"
  const change = (what: Parameters<typeof changeName>[1]) => act(() => changeName(entry.id, what))
  async function rewrite(text: string) {
    let other: number | undefined
    const worked = await act(async () => { other = (await changeName(entry.id, { name: ja, ja: text })).taken })
    if (other) setTaken(book.entries.find((e) => e.id === other) ?? null)
    return worked
  }
  const english = entry.names.find((n) => n.ja === entry.ja)?.en
  return (
    <div className="flex flex-col">
      <SavedField lang="en" aria-label="English" title="English" className={`${QUIET} h-10 text-[22px] font-semibold`} value={en} onSave={(text) => change({ name: ja, en: text })} />
      <SavedField lang="ja" aria-label="Japanese" title="Japanese" className={`${QUIET} h-8 font-ja text-base text-muted-foreground focus:text-foreground`} value={ja} onSave={rewrite} />
      {entry.choices.length > 1 && (
        <div role="group" aria-label="How it is read" className="mt-2.5 flex w-fit max-w-full flex-wrap rounded-lg bg-background p-0.5">
          {entry.choices.map(([reading, text]) => (
            <button key={text} type="button" lang="en" title={reading} aria-pressed={text === english} className={`min-h-8 rounded-md px-2.5 text-sm font-medium text-muted-foreground hover:text-foreground ${PICKED}`} onClick={() => change({ name: entry.ja, en: text })}>{text}</button>
          ))}
        </div>
      )}
      <div className="mt-2.5 flex flex-wrap items-center gap-x-1 gap-y-2">
        {person ? (
          <>
            <Choice<Entry["gender"]> label="He or she" now={entry.gender} options={[["male", "He"], ["female", "She"], ["unknown", "?", "Not known"]]} onPick={(gender) => change({ gender })} />
            {entry.gender !== "unknown" && (!!children || entry.from_chapter > (entry.chapters[0] ?? entry.found_chapter)) && <Known chapter={entry.from_chapter} onSave={(from_chapter) => change({ from_chapter })} />}
          </>
        ) : <Choice label="Wording" now={!!entry.fixed} options={[[true, "Exact", "Always written this way"], [false, "Flexible", "Adapted to the sentence"]]} onPick={(fixed) => change({ fixed })} />}
        {children}
      </div>
      {taken && (
        <Ask title={<><span lang="ja" className="font-ja">{mainName(taken).ja}</span> has its own card</>} text={`Is ${mainName(entry).en} the same as ${mainName(taken).en}? Then the two become one card. You can take that back.`} action="Join them" calm
          onClose={() => setTaken(null)} onAction={() => act(() => join(entry.id, taken.id))} />
      )}
    </div>
  )
}

/** The chapter from which the reader knows something. A click changes it. */
function Known({ chapter, onSave }: { chapter: number; onSave: (chapter: number) => Promise<boolean> }) {
  const [open, setOpen] = useState(false)
  const label = `Known from chapter ${chapter}`
  if (!open) return <button type="button" title={label} aria-label={label} className="grid size-9 shrink-0 place-items-center" onClick={() => setOpen(true)}><span className={NUMBER}>{chapter}</span></button>
  const save = async (text: string) => {
    const number = Number(text)
    const worked = !Number.isInteger(number) || number < 1 || number === chapter || (await onSave(number))
    if (worked) setOpen(false)
    return worked
  }
  return <SavedField autoFocus inputMode="numeric" aria-label="Known from chapter" className="h-9 w-12 px-1 text-center" value={String(chapter)} onSave={save} onDone={() => setOpen(false)} />
}

/* ---------- the small card, at the name in the text ---------- */

export function SmallCard({ onOpen, ...card }: Shared & { onOpen: () => void }) {
  const { entry, act, places, onClose } = card
  return (
    <div className="flex w-[320px] max-w-full flex-col rounded-xl border border-track bg-card px-4 pt-1.5 shadow-2xl">
      <div className="-mr-2.5 flex items-center gap-1">
        <KindIcon entry={entry} />
        {places && places.of > 0 && <Steps {...places} />}
        <span className="flex-1" />
        <Right entry={entry} act={act} />
        <Small label="Close" onClick={onClose}><X /></Small>
      </div>
      <NameFields {...card} />
      <button type="button" title="The whole card" className="-mx-4 mt-3.5 flex min-h-11 items-center gap-2 rounded-b-xl border-t border-border px-4 py-2 text-left text-sm text-muted-foreground hover:bg-secondary hover:text-foreground" onClick={onOpen}>
        <span className="line-clamp-2 flex-1">{entry.about || "About"}</span><ChevronRight className="size-4 shrink-0" />
      </button>
    </div>
  )
}

/* ---------- the whole card ---------- */

/** chapter: the one being read. What is written here is known from there. */
export function Card({ chapter, onPick, ...card }: Shared & { chapter?: number; onPick: (entry: number) => void }) {
  const { book, entry, act, places, onClose } = card, id = entry.id
  const [profile, setProfile] = useState<Profile | null>(null)
  const [picking, setPicking] = useState<"same" | "knows" | null>(null)
  const [knows, setKnows] = useState<Entry | null>(null) // who is being added
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let here = true
    getProfile(id).then((found) => here && setProfile(found), () => {}) // the page shows what goes wrong
    return () => { here = false }
  }, [id, book])
  useEffect(() => { top.current?.scrollIntoView({ block: "nearest" }) }, [])

  const others = book.entries.filter((e) => e.status !== "rejected" && e.id !== id), other = (n: number) => others.find((e) => e.id === n)
  const person = groupOf(entry.kind).kind === "character", from = chapter ?? entry.found_chapter, first = entry.chapters[0] ?? entry.found_chapter, own = mainName(entry)
  const back = profile?.joined.filter((j) => j.names.length) ?? [], more = entry.names.filter((n) => n.ja !== own.ja)
  const links = profile?.suggestions.filter((s) => s.kind === "link" && s.to && other(s.to)) ?? [], asked = profile?.suggestions.filter((s) => s.kind !== "link") ?? []
  const relations = profile?.relations.filter((r) => other(r.to)) ?? []

  return (
    <div ref={top} className="flex flex-col">
      <div className="-mx-2.5 flex min-h-11 items-center">
        <Small label="All names" onClick={onClose}><ChevronLeft /></Small>
        <span className="flex-1" />
        {places && places.of > 0 && <Steps {...places} />}
        <Right entry={entry} act={act} />
        <Small label="Not a name" onClick={() => act(() => reject(id))}><Trash2 /></Small>
      </div>
      <NameFields {...card}>
        <span className="ml-auto flex items-center"><KindIcon entry={entry} />
        <Select aria-label="What it is" className="h-9 w-auto border-transparent bg-transparent px-1 text-sm hover:border-input" value={groupOf(entry.kind).kind} onChange={(e) => act(() => changeName(id, { kind: e.target.value as Entry["kind"] }))}>
          {GROUPS.map((g) => <option key={g.kind} value={g.kind}>{g.one}</option>)}
        </Select></span>
      </NameFields>
      {profile && (
        <>
          <Part title="About">
            {profile.who && <Line text={profile.who} chapter={entry.found_chapter} first={first} onSave={(text) => act(() => addLines(id, text, entry.found_chapter, true))} onChapter={(n) => act(() => addLines(id, profile.who, n, true))} onRemove={() => act(() => changeName(id, { who: "" }))} />}
            {profile.facts.map((f) => <Line key={f.id} mine={!f.gemma} text={f.text} chapter={f.from_chapter} first={first} onSave={(text) => act(() => changeLine(f.id, { text }))} onChapter={(n) => act(() => changeLine(f.id, { from_chapter: n }))} onRemove={() => act(() => removeLine(f.id))} />)}
            {asked.map((s) => (
              <Maybe key={s.id} proof={s.quote} onRight={() => act(() => answerSuggestion(s.id, true))} onWrong={() => act(() => answerSuggestion(s.id, false))}>
                {s.kind === "gender" ? (s.value === "female" ? "She" : "He") : s.kind === "spelling" ? <><span lang="ja" className="font-ja">{s.name}</span> = {s.value}</> : s.value}
              </Maybe>
            ))}
            {profile.findings.map((f) => f.checked
              ? <Found key={f.id} chapter={f.chapter} proof={f.quote} onWrong={() => act(() => answerFinding(f.id))}>{f.text}</Found>
              : <Maybe key={f.id} proof={f.quote} onRight={() => act(() => answerFinding(f.id, { ...f, entry: id }))} onWrong={() => act(() => answerFinding(f.id))}>{f.text}</Maybe>)}
            {profile.questions.map((q) => <Found key={q.id} chapter={q.chapter} open={!q.answer} proof={q.answer}>{q.text}</Found>)}
            <NewLine onSave={(text) => act(() => addLines(id, text, from))} />
            <Later says={profile.says} act={act} />
          </Part>
          <Part title={person ? "Same person" : "Same thing"} add={person ? "Another name of this person" : "Another name of it"} open={picking === "same"} onAdd={() => setPicking(picking === "same" ? null : "same")}>
            {picking === "same" && <Pick entries={others} onClose={() => setPicking(null)} onPick={(e) => { setPicking(null); void act(() => join(id, e.id)) }} />}
            {links.map((s) => {
              const e = other(s.to!)!
              return <Maybe key={s.id} proof={s.quote} onRight={() => act(() => answerSuggestion(s.id, true, id))} onWrong={() => act(() => answerSuggestion(s.id, false))}>{mainName(e).en}? <span lang="ja" className="font-ja text-sm text-muted-foreground">{mainName(e).ja}</span></Maybe>
            })}
            {more.map((n) => {
              const joined = back.find((j) => j.names.includes(n.ja))
              return (
                <div key={n.ja} className="-mr-1.5 flex items-center">
                  <SavedField lang="ja" aria-label="Japanese" className={`${QUIET} mx-0 -ml-2 h-9 w-[30%] shrink-0 font-ja`} value={n.ja} onSave={(ja) => act(() => changeName(id, { name: n.ja, ja }))} />
                  <SavedField lang="en" aria-label={`English for ${n.ja}`} className={`${QUIET} mx-0 h-9 w-full`} value={n.en} onSave={(en) => act(() => changeName(id, { name: n.ja, en }))} />
                  <Small label="Make this the main name" onClick={() => act(() => changeName(id, { main: n.ja }))}><Star /></Small>
                  {joined ? <Small label="Undo: its own card again" onClick={() => act(() => unjoin(id, joined.id))}><Undo2 /></Small>
                    : <Small label={person ? "Somebody else: its own card" : "Something else: its own card"} onClick={() => act(() => separate(id, n.ja))}><Unlink /></Small>}
                </div>
              )
            })}
          </Part>
          {person && (
            <Part title="Knows" add="Somebody they know" open={picking === "knows" || !!knows} onAdd={() => { setKnows(null); setPicking(picking === "knows" || knows ? null : "knows") }}>
              {picking === "knows" && <Pick entries={others.filter((e) => groupOf(e.kind).kind === "character")} onClose={() => setPicking(null)} onPick={(e) => { setPicking(null); setKnows(e) }} />}
              {knows && <NewRelation of={mainName(knows).en} to={own.en} onClose={() => setKnows(null)} onSave={(text) => act(() => addRelation(id, knows.id, text, chapter ?? Math.max(entry.found_chapter, knows.found_chapter)))} />}
              {profile.knows.map((r) => {
                const e = other(r.to), [a, b] = r.mine ? [own.en, e && mainName(e).en] : [e && mainName(e).en, own.en]
                return e && <Knows key={`mine-${r.id}`} entry={e} text={`${a} is ${b}’s ${r.text}`} mine onPick={onPick} onRemove={() => act(() => removeRelation(r.id))} />
              })}
              {relations.map((r) => <Knows key={r.id} entry={other(r.to)!} text={r.text + (r.checked ? "" : "?")} proof={r.quote} onPick={onPick} onRemove={() => act(() => answerFinding(r.id))} />)}
            </Part>
          )}
          <Part title="Chapters">
            <div className="flex flex-wrap gap-1">
              {book.chapters.filter((c) => entry.chapters.includes(c.position)).map((c) => (
                <Button key={c.id} variant={c.position === chapter ? "default" : "secondary"} className="h-8 min-w-8 rounded-md px-2 text-[13px]" asChild><a aria-label={`Chapter ${c.position}`} href={`#/book/${book.id}/${c.id}/name/${id}`}>{c.position}</a></Button>
              ))}
            </div>
          </Part>
        </>
      )}
    </div>
  )
}

function Part({ title, add, open, onAdd, children }: { title: string; add?: string; open?: boolean; onAdd?: () => void; children: ReactNode }) {
  return (
    <section className="mt-3.5 flex flex-col gap-1 border-t border-border pt-1.5">
      <div className="flex min-h-9 items-center text-[13px] font-medium text-muted-foreground">
        <h3 className="flex-1">{title}</h3>
        {add && <Small label={add} aria-expanded={open} className="-mr-1.5" onClick={onAdd}>{open ? <X /> : <Plus />}</Small>}
      </div>
      {children}
    </section>
  )
}

/** One statement. A click opens it. Its chapter shows if it isn't the first one with the name, and while it is open. */
function Line({ text, mine = false, chapter, first, onSave, onChapter, onRemove }: {
  text: string; mine?: boolean; chapter: number; first: number; onSave: (text: string) => Promise<boolean>; onChapter: (chapter: number) => Promise<boolean>; onRemove: () => void
}) {
  const [open, setOpen] = useState(false)
  if (open) {
    return (
      <div className="flex items-start gap-1">
        <SavedField lines autoFocus aria-label="About" value={text} onSave={async (now) => { const worked = await onSave(now); if (worked) setOpen(false); return worked }} onDone={() => setOpen(false)} stay />
        <Known chapter={chapter} onSave={onChapter} />
        <Small label="Remove" className="-mr-1.5" onClick={onRemove}><X /></Small>
      </div>
    )
  }
  return (
    <div className="flex items-start gap-1">
      <button type="button" title="Click to change" className="min-w-0 flex-1 py-1 text-left wrap-anywhere hover:text-white" onClick={() => setOpen(true)}>{text}</button>
      {mine && <span role="img" aria-label="Written by you" title="Written by you" className="grid h-8 place-items-center text-primary/70"><Pencil className="size-3.5" /></span>}
      {chapter > first && <span className="-my-0.5 -mr-1.5"><Known chapter={chapter} onSave={onChapter} /></span>}
    </div>
  )
}

function NewLine({ onSave }: { onSave: (text: string) => Promise<boolean> }) {
  const [made, setMade] = useState(0) // a fresh field after each line, to go on in
  return <SavedField key={made} lines autoFocus={made > 0} aria-label="Add a line" placeholder="Add a line" className={`${QUIET} min-h-9 py-1.5`} value="" onSave={async (text) => { const worked = await onSave(text); if (worked) setMade(made + 1); return worked }} />
}

/** Something a model isn't sure of. */
function Maybe({ children, proof, onRight, onWrong }: { children: ReactNode; proof?: string; onRight: () => void; onWrong: () => void }) {
  return (
    <div className="flex items-center rounded-lg bg-secondary/70 py-0.5 pr-1 pl-3">
      <div className="min-w-0 flex-1 py-1.5 wrap-anywhere">{children}<Proof text={proof} /></div>
      <Small label="Right" className="text-good" onClick={onRight}><Check /></Small>
      <Small label="Wrong" onClick={onWrong}><X /></Small>
    </div>
  )
}

/** What research found, or what it left open. */
function Found({ children, chapter, proof, open = false, onWrong }: { children: ReactNode; chapter: number; proof?: string; open?: boolean; onWrong?: () => void }) {
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1 py-1.5 wrap-anywhere">{open && <span title="Still open" className="font-semibold text-due">? </span>}{children}<Proof text={proof} /></div>
      <span title={`Chapter ${chapter}`} className={`mt-1.5 ${NUMBER}`}>{chapter}</span>
      {onWrong && <Small label="Wrong" className="-mr-1.5" onClick={onWrong}><X /></Small>}
    </div>
  )
}
const Proof = ({ text }: { text?: string }) => !!text && <span lang="ja" className="block font-ja text-sm text-muted-foreground">{text}</span>

/** What later chapters added. Closed, because it can give something away. */
function Later({ says, act }: { says: Profile["says"]; act: Act }) {
  const [open, setOpen] = useState(false)
  if (!says.length) return null
  return (
    <>
      <button type="button" aria-expanded={open} className="flex min-h-9 items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground" onClick={() => setOpen(!open)}>Added by chapters: {says.length}{open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}</button>
      {open && says.map((s) => <Found key={s.id} chapter={s.chapter} onWrong={() => act(() => removeSays(s.id))}>{s.says}</Found>)}
    </>
  )
}

function Knows({ entry, text, proof, mine = false, onPick, onRemove }: { entry: Entry; text: string; proof?: string; mine?: boolean; onPick: (id: number) => void; onRemove: () => void }) {
  return (
    <div className="flex items-start">
      <button type="button" title={proof} className="flex min-h-11 min-w-0 flex-1 items-start gap-2.5 py-1 text-left hover:text-white" onClick={() => onPick(entry.id)}>
        <span className="pt-0.5"><KindIcon entry={entry} /></span>
        <span className="min-w-0 wrap-anywhere"><span className="block font-medium">{mainName(entry).en}</span><span className="block text-sm text-muted-foreground">{text}</span></span>
      </button>
      {mine && <span role="img" aria-label="Written by you" title="Written by you" className="grid h-9 place-items-center text-primary/70"><Pencil className="size-3.5" /></span>}
      <Small label="Remove" className="-mr-1.5" onClick={onRemove}><X /></Small>
    </div>
  )
}

/** Kaoru is Kashiwagi’s … */
function NewRelation({ of, to, onSave, onClose }: { of: string; to: string; onSave: (text: string) => Promise<boolean>; onClose: () => void }) {
  return (
    <label className="flex flex-wrap items-center gap-2">{of} is {to}’s
      <SavedField autoFocus className="min-w-32 flex-1" placeholder="friend, teacher…" value="" onSave={async (text) => { const worked = await onSave(text); if (worked) onClose(); return worked }} onDone={onClose} stay />
    </label>
  )
}

function Pick({ entries, onPick, onClose }: { entries: Entry[]; onPick: (entry: Entry) => void; onClose: () => void }) {
  const [query, setQuery] = useState("")
  const found = entries.filter((e) => hit(e, query.trim())).slice(0, 40)
  return (
    <div>
      <Input autoFocus type="search" aria-label="Search the names" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onKeys(() => { if (query.trim() && found[0]) onPick(found[0]) }, onClose)} />
      <ul className="mt-1 max-h-64 overflow-y-auto">
        {found.map((e) => (
          <li key={e.id}>
            <button type="button" className="flex min-h-11 w-full items-center gap-2.5 rounded-lg px-2 text-left hover:bg-secondary" onClick={() => onPick(e)}>
              <KindIcon entry={e} /><span className="font-medium wrap-anywhere">{mainName(e).en}</span><span lang="ja" className="font-ja text-sm text-muted-foreground">{mainName(e).ja}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
