import { Check, ChevronLeft, ChevronRight, Pencil, Play, RotateCcw, Search, Square, Undo2, X } from "lucide-react"
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react"
import { findNames, type FullBook, type FullChapter, getBook, getChapter, type Job, type JobKind, recall, remember, renameChapter, research, reset, type Reset, type Scene, stop, translate, undoReset } from "./api"
import { Card, SmallCard } from "./card"
import { ChapterNames } from "./chapter-names"
import { type Doing, type LineWork, Row } from "./line"
import { type Act, colourOf, mainName } from "./names"
import { type Finder, finder, inEnglish } from "./names-in"
import { Furigana, Problem, RailEdge, Top } from "./parts"
import { PHASES, Trail, type Watched, worthWatching } from "./trail"
import { Button, IconButton } from "./ui/button"
import { EditLine, onKeys } from "./ui/edit"
import { Input, Select } from "./ui/field"
import { useCard } from "./use-card"
import { useLoaded } from "./use-loaded"

/** The problem of the last job, once it was closed. The app keeps it until the next job. */
let closedProblem = ""

export function ChapterPage({ book: bookId, id, name }: { book: number; id: number; name: number | null }) {
  const { data, job, busy, act, problem, setProblem } = useLoaded(() => Promise.all([getBook(bookId), getChapter(id)]))
  const [english, setEnglish] = useState(() => !!recall<boolean>("english"))
  const [renaming, setRenaming] = useState(false)
  const [closed, setClosed] = useState(closedProblem)
  const close = (text: string) => { closedProblem = text; setClosed(text) }
  const [book, chapter] = data ?? []
  const pane = useRef<HTMLElement>(null), panel = useRef<HTMLElement>(null), listAt = useRef(0)
  const findJa = useMemo(() => finder(book?.entries ?? [], "ja"), [book?.entries])
  const findEn = useMemo(() => finder(book?.entries ?? [], "en"), [book?.entries])

  useEffect(() => { if (chapter) remember(`chapter-${bookId}`, id) }, [bookId, id, !chapter])
  useEffect(() => { if (job && !job.error) close("") }, [job])

  // The place in it, for as long as this tab is open.
  const place = `novel-place-${id}`
  useLayoutEffect(() => {
    if (!chapter || !pane.current) return
    pane.current.scrollTop = Number(sessionStorage.getItem(place) ?? 0)
    pane.current.focus({ preventScroll: true })
  }, [!chapter, place])

  // What Gemma does with a line. The same object for as long as nothing changes, so that the text isn't drawn again each time the page looks.
  const [taught, setTaught] = useState(0)
  const what = (kind: JobKind) => {
    const at = job?.current?.kind === kind ? job.current : job?.waiting.find((j) => j.kind === kind)
    return [at?.line ?? 0, at !== job?.current ? "Waiting" : job?.live?.loading ? "Loading Gemma" : "Thinking"] as const
  }
  const suggesting = useDoing(...what("suggest")), learning = useDoing(...what("learn"))
  const about = job?.result?.line === taught ? job.result.about : undefined
  const learned = useDoing(about ? taught : 0, about?.length ? `New in ${about.join(", ")}` : "Nothing for the rest of the book")
  const work = useMemo(() => ({ suggesting, learning, learned, onLearn: setTaught }), [suggesting, learning, learned])

  const card = useCard(pane, useMemo(() => data && [data, english], [data, english]), name)
  const entry = book?.entries.find((e) => e.id === card.id && e.status !== "rejected"), whole = !!entry && !card.isSmall
  const [tab, setTab] = useState<"names" | "trail">("names")
  const [watched, setWatched] = useState<Watched | null>(null) // null: whatever is running
  const side = whole ? "card" : tab
  // Back in the list, its place is kept
  useLayoutEffect(() => {
    if (panel.current) panel.current.scrollTop = side === "names" ? listAt.current : 0
  }, [side])
  function watch(what: Watched | null, goThere = false) {
    if (whole) card.close()
    setTab("trail")
    setWatched(what)
    if (goThere) panel.current?.scrollIntoView() // in a narrow window it is below the text
  }
  // The same function each time, so that the text isn't drawn again
  const watching = useRef(watch)
  watching.current = watch
  const onWatch = useCallback((what: Watched | null, goThere?: boolean) => watching.current(what, goThere), [])

  const back = <IconButton label="The book" asChild><a href={`#/book/${bookId}`}><ChevronLeft /></a></IconButton>
  const problems = <Problem text={problem || (job && job.error !== closed ? job.error : "")} onClose={() => { setProblem(""); close(job?.error ?? "") }} />
  if (!book || !chapter) return <><Top>{back}</Top>{problems}</>

  const at = book.chapters.findIndex((c) => c.id === id), before = book.chapters[at - 1], after = book.chapters[at + 1]
  const some = chapter.lines.some((l) => l.en), field = chapter.title_en ? "title_en" : "title", look = chapter.title_en ? "font-serif" : "font-ja"
  const working = [job?.current, ...(job?.waiting ?? [])].some((j) => j?.chapter === id && (j.kind === "translate" || j.kind === "research"))
  const scene = job?.busy && job.scene?.chapter === id ? job.scene : null // the last one stays there when it is finished
  const shown = watched === "names" || chapter.scenes.some((s) => s.first === watched) ? watched! : worthWatching(chapter, job)
  const language = (only: boolean) => { setEnglish(only); remember("english", only) }

  return (
    <div className="panes flex min-h-dvh flex-col min-[1040px]:h-dvh">
      <Top>
        {back}
        <div className="flex min-w-0 flex-[1_1_260px] items-center">
          <span className="mr-3 text-xl font-semibold text-muted-foreground">{chapter.position}</span>
          {renaming ? (
            <EditLine label="Title" lang={field === "title" ? "ja" : "en"} value={chapter[field]} mayBeEmpty busy={busy} className={`${look} text-lg`} onClose={() => setRenaming(false)} onSave={(text) => act(() => renameChapter(id, { [field]: text }))} />
          ) : (
            <>
              <h1 lang={field === "title" ? "ja" : "en"} title={chapter[field]} className={`${look} min-w-0 truncate text-xl font-semibold`}><Furigana text={chapter[field]} /></h1>
              <IconButton label="Rename" onClick={() => setRenaming(true)}><Pencil /></IconButton>
              {before && <IconButton label={`Chapter ${before.position}`} asChild><a href={`#/book/${bookId}/${before.id}`}><ChevronLeft /></a></IconButton>}
              {after && <IconButton label={`Chapter ${after.position}`} asChild><a href={`#/book/${bookId}/${after.id}`}><ChevronRight /></a></IconButton>}
            </>
          )}
        </div>
        {some && (
          <div role="group" aria-label="Languages shown" className="flex rounded-lg bg-background p-0.5">
            {([[false, "あ A", "Japanese and English"], [true, "A", "English only"]] as const).map(([only, text, title]) => (
              <button key={text} type="button" title={title} aria-label={title} aria-pressed={english === only} className="h-10 min-w-11 rounded-md px-3 font-medium text-muted-foreground aria-pressed:bg-foreground aria-pressed:text-background" onClick={() => language(only)}>{text}</button>
            ))}
          </div>
        )}
        {chapter.lines.some((l) => l.japanese) && <Actions book={book} chapter={chapter} job={job} busy={busy} act={act} onWatch={onWatch} />}
      </Top>
      <div className="flex min-h-0 flex-1 flex-wrap min-[1040px]:flex-nowrap">
        <div className="relative min-w-0 basis-full min-[1040px]:min-h-0 min-[1040px]:basis-0 min-[1040px]:grow-[999]">
          <main ref={pane} tabIndex={-1} className="px-7 pt-3 pb-16 outline-none min-[1040px]:h-full min-[1040px]:overflow-y-auto" onClick={(e) => card.click(e.target)}
            onScroll={(e) => sessionStorage.setItem(place, String(e.currentTarget.scrollTop))}>
            <div className="relative">
              <Text chapter={chapter} only={english && some} findJa={findJa} findEn={findEn} busy={busy} act={act}
                now={scene?.first ?? 0} doing={scene ? PHASES[scene.phase] : ""} working={working} work={work} onWatch={onWatch} />
              {entry && <style>{`[data-name="${entry.id}"] { background: ${colourOf(entry)}55 }`}</style>}
              {entry && card.isSmall && (
                <div ref={card.small} data-card role="dialog" aria-label={mainName(entry).en} tabIndex={-1} className="absolute z-[5] max-w-full outline-none">
                  <SmallCard key={entry.id} book={book} entry={entry} act={act} places={card.places} onClose={card.close} onOpen={card.whole} />
                </div>
              )}
            </div>
          </main>
          {entry && (
            <div aria-hidden className="pointer-events-none absolute inset-y-0 max-[1039px]:hidden" style={{ right: card.marks.right }}>
              {card.marks.list.map((m, n) => <span key={n} className={`absolute right-0 h-[3px] rounded-full ${m.now ? "w-3.5" : "w-2"}`} style={{ top: `${100 * m.top}%`, background: colourOf(entry) }} />)}
            </div>
          )}
        </div>
        <RailEdge />
        <aside ref={panel} onScroll={(e) => { if (side === "names") listAt.current = e.currentTarget.scrollTop }} className="w-full scroll-mt-32 border-border bg-card px-5 pt-3 pb-8 max-[1039px]:border-t min-[1040px]:w-[clamp(300px,var(--rail),50vw)] min-[1040px]:shrink-0 min-[1040px]:overflow-y-auto min-[1040px]:border-l">
          {whole && <Card key={entry.id} book={book} entry={entry} act={act} chapter={chapter.position} places={card.places} onPick={card.pick} onClose={card.close} />}
          {!whole && (
            <div role="group" aria-label="Beside the text" className="mb-1 flex w-fit rounded-lg bg-background p-0.5">
              {([["names", "Names"], ["trail", "Trail"]] as const).map(([key, text]) => (
                <button key={key} type="button" aria-pressed={tab === key} className="h-9 rounded-md px-3.5 text-sm font-medium text-muted-foreground hover:text-foreground aria-pressed:bg-track aria-pressed:text-foreground" onClick={() => setTab(key)}>{text}</button>
              ))}
            </div>
          )}
          {side === "trail" && <Trail book={book} chapter={chapter} job={job} shown={shown} find={findJa} onWatch={onWatch} />}
          <div className={side === "names" ? "" : "hidden"}><ChapterNames book={book} chapter={chapter} find={findJa} busy={busy} act={act} onProblem={setProblem} onPick={card.pick} /></div>
        </aside>
      </div>
      {problems}
    </div>
  )
}

function useDoing(line: number, text: string): Doing {
  return useMemo(() => (line ? { line, text } : null), [line, text])
}

/* ---------- finding names and translating ---------- */

function Actions({ book, chapter, job, busy, act, onWatch }: { book: FullBook; chapter: FullChapter; job: Job | null; busy: boolean; act: Act; onWatch: (what: Watched | null) => void }) {
  const [reader, setReader] = useState(book.reader)
  const { id, scenes } = chapter
  const running = (kind: JobKind) => job?.current?.kind === kind && job.current.chapter === id
  const waiting = (kind: JobKind) => !!job?.waiting.some((j) => j.kind === kind && j.chapter === id)
  const go = (reach: "scene" | "chapter") => act(async () => { await translate(id, { reach }); onWatch(null) })
  const stale = scenes.filter((s) => s.stale).length, ready = scenes.filter((s) => s.done).length
  const done = !!book.chapters.find((c) => c.id === id)?.done
  const begun = chapter.lines.some((l) => l.en && !l.edited) || scenes.some((s) => s.researched)
  const again = (what: Reset, label: string, started: boolean) => started
    ? <IconButton label={`Reset ${label}`} disabled={busy} onClick={() => act(() => reset(id, what))}><RotateCcw /></IconButton>
    : chapter.undo.includes(what) && <IconButton label={`Bring back ${label}`} disabled={busy} onClick={() => act(() => undoReset(id, what))}><Undo2 /></IconButton>
  const loading = (text: string) => /(?:Loading|Downloading) .*/.exec(job?.message ?? "")?.[0] ?? text // a model, which can take long

  const nth = scenes.findIndex((s) => s.first === job?.scene?.first) + 1
  const left = job?.left != null ? `, ${job.left < 60 ? "under a minute" : `about ${Math.round(job.left / 60)} min`}` : ""
  return (
    <>
      <div className="flex items-center">
        {running("names") || waiting("names") ? (
          <Stop kind="names" busy={busy} act={act} part={running("names") && job?.total ? job.done / job.total : 0}
            text={waiting("names") ? "Waiting" : loading(job?.total ? `page ${Math.min(Math.floor(job.done) + 1, job.total)} of ${job.total}` : "Names")} />
        ) : (
          <>
            {chapter.named ? <Finished text="Names" /> : (
              <>
                <Select aria-label="Model that finds the names" title="Model that finds the names" className="mr-1.5 w-auto" value={reader} onChange={(e) => setReader(e.target.value)}>
                  <option>Gemma</option><option>Qwen</option>
                </Select>
                <Button disabled={busy} onClick={() => act(async () => { await findNames(id, reader); onWatch("names") })}><Search />{chapter.begun ? "Continue names" : "Find names"}</Button>
              </>
            )}
            {again("names", "the names", chapter.named || chapter.begun)}
          </>
        )}
      </div>
      <div className="flex items-center">
        {running("research") || waiting("research") ? (
          <Stop kind="research" busy={busy} act={act} part={0} text={waiting("research") ? "Waiting" : loading("Researching")} />
        ) : running("translate") || waiting("translate") ? (
          <Stop kind="translate" busy={busy} act={act} part={running("translate") && scenes.length ? ready / scenes.length : 0}
            text={waiting("translate") ? "Waiting" : loading(nth ? `scene ${nth} of ${scenes.length}${left}` : "Getting ready")} />
        ) : (
          <>
            {done && !stale ? <Finished text="Translated" /> : done ? (
              <Button disabled={busy} onClick={() => go("chapter")}><Play />Update {stale} {stale === 1 ? "scene" : "scenes"}</Button>
            ) : (
              <div className="flex gap-1.5">
                <Button variant={chapter.named ? "default" : "secondary"} title="Translate the next scene" disabled={busy} onClick={() => go("scene")}><Play />Next scene</Button>
                <Button variant="secondary" title="Translate the whole chapter" disabled={busy} onClick={() => go("chapter")}><Play />Whole chapter</Button>
              </div>
            )}
            {again("translation", "the translation", begun)}
          </>
        )}
      </div>
    </>
  )
}

const Finished = ({ text }: { text: string }) => <span className="flex h-11 items-center gap-2 px-2 text-muted-foreground"><Check className="size-[18px] text-good" />{text}</span>

function Stop({ kind, text, part, busy, act }: { kind: JobKind; text: string; part: number; busy: boolean; act: Act }) {
  return (
    <Button variant="secondary" className="relative overflow-hidden" disabled={busy} onClick={() => act(() => stop(kind))}>
      <Square className="size-3.5 fill-current" />Stop<span className="font-normal text-muted-foreground">{text}</span>
      <span aria-hidden className="absolute bottom-0 left-0 h-[3px] bg-primary transition-[width]" style={{ width: `${100 * part}%` }} />
    </Button>
  )
}

/* ---------- the text ---------- */

type TextProps = {
  chapter: FullChapter; only: boolean; findJa: Finder; findEn: Finder; busy: boolean; act: Act
  now: number; doing: string; working: boolean // the scene being worked on, what is done with it, and whether something works on this chapter
  work: LineWork; onWatch: (what: Watched | null, goThere?: boolean) => void
}

const Text = memo(function Text({ chapter, only, findJa, findEn, busy, act, now, doing, working, work, onWatch }: TextProps) {
  const heads = new Map(chapter.scenes.map((s, n) => [s.first, { scene: s, number: n + 1 }]))
  const some = chapter.lines.some((l) => l.en) || working, foreign = !chapter.lines.some((l) => l.japanese)
  return (
    <div className={only || foreign ? "mx-auto max-w-[72ch]" : ""}>
      {chapter.lines.map((l) => {
        const head = heads.get(l.position)
        return (
          <div key={l.id}>
            {head && <Head {...head} find={findJa} doing={now === l.position ? doing : ""} busy={busy} working={working} onTrail={() => onWatch(l.position, true)}
              onAgain={() => act(async () => { await translate(chapter.id, { first: l.position }); onWatch(l.position) })}
              onResearch={(note) => act(async () => { await research(chapter.id, l.position, note); onWatch(l.position) })} />}
            {l.japanese ? (!only || l.en) && <Row line={l} work={work} both={some && !only} only={only} findJa={findJa} findEn={findEn} busy={busy} act={act} />
              : !!l.ja.trim() && <p className={foreign ? "py-2 font-serif text-[19px]/[1.65]" : "py-2 text-center text-muted-foreground"}>{l.ja}</p>}
          </div>
        )
      })}
    </div>
  )
})

function Head({ scene, number, find, doing, busy, working, onTrail, onAgain, onResearch }: {
  scene: Scene; number: number; find: Finder; doing: string; busy: boolean; working: boolean; onTrail: () => void; onAgain: () => void; onResearch: (note: string) => Promise<boolean>
}) {
  const [note, setNote] = useState<string | null>(null) // what looks wrong, while that is asked
  const point = inEnglish(scene.point, find), asking = note !== null && !doing
  const ask = async () => { if (note !== null && !busy && (await onResearch(note.trim()))) setNote(null) }
  return (
    <div className={number > 1 ? "mt-6" : ""}>
      <div className="flex min-h-11 items-center gap-2 text-[13px] font-semibold text-muted-foreground">
        <h2><button type="button" title="How this scene was translated" className="min-h-9 text-[15px] text-foreground hover:text-primary" onClick={onTrail}>Scene {number}</button></h2>
        {doing ? <span className="text-primary">{doing}</span>
          : scene.stale ? <Button variant="secondary" title="Something it relied on has changed" className="text-[13px]" disabled={busy || working} onClick={onAgain}><RotateCcw className="size-4 text-primary" />Update</Button>
            : scene.done && <><Check className="size-4 text-good" />Done</>}
        {point && !doing && <button type="button" title={point} aria-label={`Left open: ${point}`} aria-expanded={asking} className="grid size-11 place-items-center rounded-lg text-lg font-bold text-due hover:bg-secondary" onClick={() => setNote(asking ? null : "")}>?</button>}
        <span className="h-px flex-1 bg-border" />
        {scene.started && !doing && <IconButton label="Research this scene" aria-expanded={asking} onClick={() => setNote(asking ? null : "")}><Search /></IconButton>}
      </div>
      {asking && (
        <div className="-mx-3 my-1.5 flex flex-col gap-2 rounded-xl bg-card p-3">
          {point && <p className="px-1 text-sm text-muted-foreground">{point}</p>}
          <div className="flex items-center gap-2">
            <Input autoFocus aria-label="What looks wrong?" placeholder={point ? "Look into this, or ask something else" : "What looks wrong?"} className="h-10" value={note} onChange={(e) => setNote(e.target.value)} onKeyDown={onKeys(ask, () => setNote(null))} />
            <IconButton label="Cancel (Escape)" className="size-10" onClick={() => setNote(null)}><X /></IconButton>
            <Button className="h-10" title="Gemma looks through the book (Enter)" disabled={busy} onClick={ask}><Search />Research</Button>
          </div>
        </div>
      )}
    </div>
  )
}
