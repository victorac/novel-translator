import { Check, ChevronDown, ChevronRight, MapPin, MessageSquare, Plus, Search, Undo2, User, Users, X } from "lucide-react"
import { useState } from "react"
import { addName, bringBack, type Entry, type FullBook, type Kind } from "./api"
import { Button, IconButton } from "./ui/button"
import { onKeys } from "./ui/edit"
import { Input } from "./ui/field"

const COLOURS = ["#8ec5f0", "#f3b48a", "#d9b3f0", "#8fd6b0", "#f2a6bb", "#f0d27c", "#8adbd8", "#c8d98a", "#b9c6e8", "#e8b9a0", "#a8d5a0", "#e0a8d8"]
export const GROUPS = [
  { kind: "character", one: "Person", all: "People", Icon: User },
  { kind: "place", one: "Place", all: "Places", Icon: MapPin },
  { kind: "group", one: "Group", all: "Groups", Icon: Users },
  { kind: "term", one: "Term", all: "Terms", Icon: MessageSquare },
] as const
// Two more kinds a name can have, shown with these.
export const groupOf = (kind: Kind) => GROUPS.find((g) => g.kind === ({ institution: "group", slang: "term" } as Record<string, string>)[kind] || g.kind === kind) ?? GROUPS[3]

export const mainName = (e: Entry) => {
  const name = e.names.find((n) => n.ja === e.main) ?? e.names[0]
  return { ja: name?.ja ?? "", en: name?.en || name?.ja || "" }
}
export const hit = (e: Entry, text: string) => !text || e.names.some((n) => n.ja.includes(text) || n.en.toLowerCase().includes(text.toLowerCase())) || e.readings.some((r) => r.includes(text))
export const toCheck = (e: Entry) => e.status === "proposed" || !!e.guess
export const colourOf = (e: Entry) => COLOURS[e.id % COLOURS.length]
/** As they first appear in the book. A name never moves because something about it changed. */
const inOrder = (a: Entry, b: Entry) => (a.chapters[0] ?? Infinity) - (b.chapters[0] ?? Infinity) || a.id - b.id || 0

export function KindIcon({ entry }: { entry: Entry }) {
  const { one, Icon } = groupOf(entry.kind)
  return <span role="img" aria-label={one} title={one} className="shrink-0" style={{ color: colourOf(entry) }}><Icon className="size-[18px]" /></span>
}

export type Act = (what: () => Promise<unknown>) => Promise<boolean>

export function Names({ book, busy, act, onProblem, onPick }: { book: FullBook; busy: boolean; act: Act; onProblem: (text: string) => void; onPick: (entry: number) => void }) {
  const [query, setQuery] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)
  const [adding, setAdding] = useState(false)
  const [showGone, setShowGone] = useState(false)
  const text = query?.trim() ?? ""
  const live = book.entries.filter((e) => e.status !== "rejected").sort(inOrder), open = live.filter(toCheck).length
  const gone = book.entries.filter((e) => e.status === "rejected" && hit(e, text)).sort(inOrder)
  const shown = live.filter((e) => hit(e, text) && (!checking || !open || toCheck(e)))

  return (
    <section>
      <div className="flex min-h-11 items-center">
        <h2 className="font-semibold">Names</h2>
        <span className="flex-1" />
        {open > 0 && <Button variant={checking ? "default" : "secondary"} aria-pressed={checking} className="mr-2" onClick={() => setChecking(!checking)}>{open} to check</Button>}
        <IconButton label="Search" aria-pressed={query !== null} onClick={() => setQuery(query === null ? "" : null)}><Search /></IconButton>
        <IconButton label="Add a name" aria-pressed={adding} onClick={() => setAdding(!adding)}><Plus /></IconButton>
      </div>
      {query !== null && (
        <Input autoFocus type="search" aria-label="Search the names" className="mt-2" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onKeys(() => {}, () => setQuery(null))} />
      )}
      {adding && <NewName busy={busy} onClose={() => setAdding(false)} onSave={async (ja, en) => {
        let known = false
        const worked = await act(async () => { known = (await addName(book.id, ja, en)).known })
        if (known) onProblem(`${ja} is already there.`)
        return worked && !known
      }} />}
      {GROUPS.map((group) => {
        const own = shown.filter((e) => groupOf(e.kind) === group)
        return !!own.length && (
          <section key={group.kind}>
            <h3 className="pt-3.5 pb-1 text-[13px] font-medium text-muted-foreground">{group.all}</h3>
            <ul>{own.map((e) => <li key={e.id}><Name entry={e} onPick={() => onPick(e.id)} /></li>)}</ul>
          </section>
        )
      })}
      {!!gone.length && (
        <>
          <button type="button" aria-expanded={showGone} className="mt-3 flex min-h-11 items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground" onClick={() => setShowGone(!showGone)}>
            {gone.length} rejected{showGone ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
          {showGone && <ul>{gone.map((e) => {
            const { ja, en } = mainName(e)
            return (
              <li key={e.id} className="flex min-h-11 items-center gap-2.5 border-b border-border text-muted-foreground">
                <span className="wrap-anywhere">{en}</span><span lang="ja" className="font-ja text-sm">{ja}</span><span className="flex-1" />
                <IconButton label="Bring back" disabled={busy} onClick={() => act(() => bringBack(e.id))}><Undo2 /></IconButton>
              </li>
            )
          })}</ul>}
        </>
      )}
    </section>
  )
}

function Name({ entry, onPick }: { entry: Entry; onPick: () => void }) {
  const { ja, en } = mainName(entry)
  return (
    <button type="button" className="flex min-h-11 w-full items-center text-left gap-2.5 border-b border-border py-1.5 hover:bg-card" onClick={onPick}>
      <KindIcon entry={entry} />
      <span className="font-medium wrap-anywhere">{en}{!!entry.guess && <span title="The reading is a guess" className="font-semibold text-due"> ?</span>}</span>
      <span lang="ja" className="font-ja text-sm text-muted-foreground">{ja}</span>
      <span className="flex-1" />
      {entry.news && <span role="img" aria-label="Something new" title="Something new" className="size-2 shrink-0 rounded-full bg-due" />}
      {entry.status === "proposed" && <span className="text-[13px] font-semibold text-primary">New</span>}
    </button>
  )
}

export function NewName({ word = "", busy, onSave, onClose }: { word?: string; busy: boolean; onSave: (ja: string, en: string) => Promise<boolean>; onClose: () => void }) {
  const [ja, setJa] = useState(word)
  const [en, setEn] = useState("")
  const ready = !!ja.trim() && !!en.trim() && !busy
  const keys = onKeys(save, onClose)
  async function save() {
    if (ready && (await onSave(ja.trim(), en.trim()))) onClose()
  }
  return (
    <div className="mt-2 flex items-center gap-1" onKeyDown={keys}>
      <Input autoFocus={!word} lang="ja" aria-label="Japanese" placeholder="Japanese" className="font-ja" value={ja} onChange={(e) => setJa(e.target.value)} />
      <Input autoFocus={!!word} lang="en" aria-label="English" placeholder="English" value={en} onChange={(e) => setEn(e.target.value)} />
      <IconButton label="Add (Enter)" className="text-good" disabled={!ready} onClick={save}><Check /></IconButton>
      <IconButton label="Cancel (Escape)" onClick={onClose}><X /></IconButton>
    </div>
  )
}
