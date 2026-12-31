import { Check, ChevronDown, ChevronRight, Plus, Search, X } from "lucide-react"
import { useMemo, useState } from "react"
import { accept, addName, answerSuggestion, type Entry, type FullBook, type FullChapter, reject } from "./api"
import { type Act, hit, KindIcon, mainName, NewName, toCheck } from "./names"
import { type Finder, plain } from "./names-in"
import { Button, IconButton } from "./ui/button"
import { onKeys } from "./ui/edit"
import { Input } from "./ui/field"

/** The names of the book that are in this chapter, as they first appear in it. */
export function ChapterNames({ book, chapter, find, busy, act, onProblem, onPick }: { book: FullBook; chapter: FullChapter; find: Finder; busy: boolean; act: Act; onProblem: (text: string) => void; onPick: (entry: number) => void }) {
  const [query, setQuery] = useState<string | null>(null)
  const [adding, setAdding] = useState<string | null>(null) // the Japanese it begins with
  const [checking, setChecking] = useState<Set<number> | null>(null) // those that were to check. They stay until the user leaves
  const [showWords, setShowWords] = useState(false)
  const places = useMemo(() => {
    const found = new Map<number, { first: number; times: number }>()
    for (const line of chapter.lines) {
      for (const { entry } of find(plain(line.ja))) {
        const place = found.get(entry.id)
        if (place) place.times++
        else found.set(entry.id, { first: found.size, times: 1 })
      }
    }
    return found
  }, [chapter.lines, find])

  const text = query?.trim() ?? "", first = (e: Entry) => places.get(e.id)?.first ?? Infinity
  const here = book.entries.filter((e) => e.status !== "rejected" && e.chapters.includes(chapter.position)).sort((a, b) => first(a) - first(b) || a.id - b.id || 0)
  const open = here.filter(toCheck), shown = here.filter((e) => hit(e, text) && (!checking || checking.has(e.id) || toCheck(e)))

  return (
    <section>
      <div className="flex min-h-11 items-center">
        <h2 className="font-semibold">Names</h2>
        <span className="flex-1" />
        {(open.length > 0 || checking) && <Button variant={checking ? "default" : "secondary"} aria-pressed={!!checking} className="mr-2" onClick={() => setChecking(checking ? null : new Set(open.map((e) => e.id)))}>{open.length} to check</Button>}
        <IconButton label="Search" aria-pressed={query !== null} onClick={() => setQuery(query === null ? "" : null)}><Search /></IconButton>
        <IconButton label="Add a name" aria-pressed={adding !== null} onClick={() => setAdding(adding === null ? "" : null)}><Plus /></IconButton>
      </div>
      {query !== null && <Input autoFocus type="search" aria-label="Search the names" className="mt-2" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onKeys(() => {}, () => setQuery(null))} />}
      {adding !== null && <NewName key={adding} word={adding} busy={busy} onClose={() => setAdding(null)} onSave={async (ja, en) => {
        let known = false
        const worked = await act(async () => { known = (await addName(book.id, ja, en)).known })
        if (known) onProblem(`${ja} is already there.`)
        return worked && !known
      }} />}
      {book.loose.map((s) => (
        <div key={s.id} className="mt-2 flex items-center rounded-lg border border-dashed border-input pl-3">
          <span className="min-w-0 flex-1 wrap-anywhere"><span lang="ja" className="font-ja">{s.ja}</span> = {s.value}</span>
          <IconButton label="Right" className="text-good" disabled={busy} onClick={() => act(() => answerSuggestion(s.id, true))}><Check /></IconButton>
          <IconButton label="Wrong" disabled={busy} onClick={() => act(() => answerSuggestion(s.id, false))}><X /></IconButton>
        </div>
      ))}
      <ul className="mt-1">
        {shown.map((e) => {
          const { ja, en } = mainName(e), times = places.get(e.id)?.times
          return (
            <li key={e.id} className="flex min-h-12 items-center border-b border-border">
              <button type="button" className="flex min-w-0 flex-1 items-center gap-2.5 self-stretch py-1.5 text-left hover:bg-secondary/50" onClick={() => onPick(e.id)}>
                <KindIcon entry={e} />
                <span className="min-w-0 flex-1 wrap-break-word">
                  <span className="mr-2.5 font-medium">{en}{!!e.guess && <span title="The reading is a guess" className="font-semibold text-due"> ?</span>}</span>
                  <span className="inline-block"><span lang="ja" className="mr-2.5 font-ja text-sm text-muted-foreground">{ja}</span>
                    {e.gender !== "unknown" && <span className="text-[13px] text-muted-foreground">{e.gender === "female" ? "she" : "he"}</span>}</span>
                </span>
                {e.news && <span role="img" aria-label="Something new" title="Something new" className="size-2 shrink-0 rounded-full bg-due" />}
                {e.status === "proposed" && <span className="text-[13px] font-semibold text-primary">New</span>}
              </button>
              {toCheck(e) && <IconButton label="Right" className="text-good" disabled={busy} onClick={() => act(() => accept(e.id))}><Check /></IconButton>}
              {e.status === "proposed" && <IconButton label="Not a name" disabled={busy} onClick={() => act(() => reject(e.id))}><X /></IconButton>}
              <span title="Times in this chapter" className="min-w-7 text-right text-[13px] text-muted-foreground">{times}</span>
            </li>
          )
        })}
      </ul>
      {!!chapter.not_names.length && (
        <>
          <button type="button" aria-expanded={showWords} className="mt-3 flex min-h-11 items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground" onClick={() => setShowWords(!showWords)}>
            {chapter.not_names.length} not names{showWords ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
          {showWords && <div className="flex flex-wrap gap-2">{chapter.not_names.map((ja) => <Button key={ja} variant="secondary" lang="ja" title="Add as a name" className="font-ja font-normal" onClick={() => setAdding(ja)}>{ja}</Button>)}</div>}
        </>
      )}
    </section>
  )
}
