import { ChevronDown, ChevronRight, LoaderCircle, Search } from "lucide-react"
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react"
import { type FullBook, type FullChapter, getNamesTrail, getTrail, type Job, type LogStep, type SceneTrail } from "./api"
import { swapped } from "./line"
import { KindIcon } from "./names"
import { type Finder, inEnglish } from "./names-in"

/** What can be looked at: how the names were found, or a scene by its first line. */
export type Watched = "names" | number
export const PHASES = { translate: "Translating", people: "He and she", open: "Checking", research: "Researching" }

/** The parts of the brief on a scene that Gemma writes, in Japanese, before it checks he and she (BRIEF_FIELDS in people.py). */
const BRIEF: Record<string, string> = { 語り手: "Who tells it", 人物: "Who is there", 出来事: "What happens" }

/** What is worth looking at if nothing was chosen: what is running, otherwise the last scene that was begun. */
export function worthWatching(chapter: FullChapter, job: Job | null): Watched {
  if (job?.busy && job.scene?.chapter === chapter.id) return job.scene.first
  if (job?.current?.kind === "names" && job.current.chapter === chapter.id) return "names"
  return chapter.scenes.findLast((s) => s.started)?.first ?? (chapter.named || chapter.begun ? "names" : chapter.scenes[0]?.first ?? "names")
}

/** Step by step, what the models were asked and told, and what they found and decided. */
export function Trail({ book, chapter, job, shown, find, onWatch }: { book: FullBook; chapter: FullChapter; job: Job | null; shown: Watched; find: Finder; onWatch: (what: Watched | null) => void }) {
  const [loaded, setLoaded] = useState<{ of: Watched; trail: SceneTrail } | null>(null)
  const end = useRef<HTMLDivElement>(null), before = useRef(0)
  const phase = job?.busy && job.scene?.chapter === chapter.id && job.scene.first === shown ? job.scene.phase : null
  const names = shown === "names" && job?.current?.kind === "names" && job.current.chapter === chapter.id
  const running = !!phase || names
  const waiting = !!job?.waiting.some((j) => j.chapter === chapter.id && (shown === "names" ? j.kind === "names" : j.kind === "research" && j.first === shown))
  useEffect(() => {
    let here = true
    const get = shown === "names" ? getNamesTrail(chapter.id) : getTrail(chapter.id, shown)
    get.then((trail) => here && setLoaded({ of: shown, trail }), () => {}) // the page shows what goes wrong
    return () => { here = false }
  }, [chapter, shown, phase])

  const trail = loaded?.of === shown ? loaded.trail : null
  // While names are found or a scene is researched, what is done so far comes with the job
  const live = names || phase === "research", log = (live ? job?.trail : trail?.log) ?? []
  // What is new comes at the end. It stays in view if the end was in view.
  useLayoutEffect(() => {
    const pane = end.current?.closest("aside")
    if (!pane) return
    if (running && before.current - pane.scrollTop - pane.clientHeight < 80) pane.scrollTop = pane.scrollHeight
    before.current = pane.scrollHeight
  })

  const english = (text: string) => inEnglish(text, find), scene = chapter.scenes.find((s) => s.first === shown)
  const entryOf = (ja: string) => book.entries.find((e) => e.status !== "rejected" && e.names.some((n) => n.ja === ja))
  const later = phase !== "research" && phase !== "translate", own = scene ? chapter.lines.filter((l) => l.japanese && l.en && l.position >= scene.first && l.position <= scene.last).length : 0
  const people = later && phase !== "people" && own ? trail?.people : null
  // The user's sentence about the Japanese words: they stay, or it would explain the English with itself
  const sentence = (text: string) => {
    const at = text.indexOf(" means something like “")
    return at > 0 ? <><Ja>{text.slice(0, at)}</Ja>{english(text.slice(at))}</> : english(text)
  }
  const brief = people?.brief.split("\n").flatMap((line) => { const at = line.indexOf(": "), title = BRIEF[line.slice(0, at)]; return title ? [[title, line.slice(at + 2)]] : [] }) ?? []
  const told = phase !== "research" && !!(trail?.sent?.length || trail?.terms?.length || trail?.before?.length)
  const kept = people?.asked.filter(([, , , be]) => !be) ?? []

  return (
    <>
      <div role="group" aria-label="What to look at" className="flex flex-wrap gap-1 py-3">
        <Chip title="How the names were found" on={shown === "names"} busy={job?.current?.kind === "names" && job.current.chapter === chapter.id} dim={!chapter.named && !chapter.begun} onClick={() => onWatch("names")}><Search className="size-3.5" /></Chip>
        {chapter.scenes.map((s, n) => {
          const now = !!job?.busy && job.scene?.chapter === chapter.id && job.scene.first === s.first
          return <Chip key={s.first} title={`Scene ${n + 1}`} on={shown === s.first} busy={now} dim={!s.started} onClick={() => onWatch(now ? null : s.first)}>{n + 1}</Chip>
        })}
      </div>
      <Log log={log} english={english} trail={live ? null : trail} entryOf={entryOf} />
      {told && (
        <Step title="Told">
          {!!trail?.terms?.length && (
            <ul className="flex flex-col gap-1">
              {trail.terms.map(([ja, en]) => {
                const entry = entryOf(ja)
                return <li key={ja} className="flex items-start gap-2">{entry && <span className="pt-0.5"><KindIcon entry={entry} /></span>}<span className="wrap-anywhere">{en} <Ja>{ja}</Ja></span></li>
              })}
            </ul>
          )}
          {trail?.sent?.map((text) => <p key={text} className="text-muted-foreground wrap-anywhere">{sentence(text)}</p>)}
          {!!trail?.before?.length && <Fold title="Text before">{trail.before.map(([ja, en], n) => ja === en ? <p key={n}>{ja}</p> : <div key={n}><Ja block>{ja}</Ja><p>{en}</p></div>)}</Fold>}
        </Step>
      )}
      {later && own > 0 && <Step title="Translated" model="PLaMo"><p className="text-muted-foreground">{own} {own === 1 ? "line" : "lines"}</p></Step>}
      {brief.length > 0 && <Step title="The scene" model="Gemma">{brief.map(([field, text]) => <div key={field}><p className="text-[13px] text-muted-foreground">{field}</p><p lang="ja" className="font-ja wrap-anywhere">{text}</p></div>)}</Step>}
      {later && phase !== "people" && own > 0 && trail && (
        <Step title="He and she" model={people ? "Gemma" : ""}>
          {!people?.asked.length && <p className="text-muted-foreground">{people ? "Nothing" : "Not checked yet"}</p>}
          {people?.changed.map((c) => (
            <div key={c.line}>
              <Ja block>{c.ja}</Ja>
              <p>
                {[...new Set(people.asked.filter(([line, , , be]) => line === c.line && be).map(([, , who]) => english(who)))].join(", ")}{" "}
                {swapped({ person: c.was, en: c.now }).map(([was, is], n) => <span key={n} className="mr-2"><s className="text-muted-foreground">{was}</s> {is}</span>)}
              </p>
            </div>
          ))}
          {!!kept.length && <Fold title={`${kept.length} left as ${kept.length === 1 ? "it is" : "they are"}`}>{kept.map(([line, word, who], n) => <p key={`${line}-${n}`}>{word} = {who ? english(who) : "?"}</p>)}</Fold>}
        </Step>
      )}
      {later && phase !== "open" && own > 0 && trail && (
        <Step title="Left open" model={trail.looked ? "Gemma" : ""}><p className={scene?.point ? "" : "text-muted-foreground"}>{scene?.point ? english(scene.point) : trail.looked ? "Nothing" : "Not checked yet"}</p></Step>
      )}
      {running ? <Now job={job!} title={phase ? PHASES[phase] : "Finding names"} /> : waiting ? <Step title="Waiting" now />
        : trail && !log.length && !told && !own && <p className="border-t border-border py-3 text-muted-foreground">Nothing yet</p>}
      <div ref={end} />
    </>
  )
}

/** What is being done, by which model, how fast and for how long. */
function Now({ job, title }: { job: Job; title: string }) {
  const { live, left, elapsed } = job, thought = useRef<HTMLParagraphElement>(null)
  useLayoutEffect(() => { if (thought.current) thought.current.scrollTop = thought.current.scrollHeight })
  const speed = live && live.tokens && live.seconds > 1 ? `${Math.round(live.tokens / live.seconds)} tokens/s` : ""
  const time = left != null ? (left > 45 ? `about ${Math.ceil(left / 60)} min` : "almost done") : `${Math.floor(elapsed / 60)}:${String(Math.floor(elapsed % 60)).padStart(2, "0")}`
  return (
    <Step title={title} now model={[live?.model, speed].filter(Boolean).join(" · ")}>
      <p className="text-muted-foreground tabular-nums">{live?.loading ? "Loading, " : ""}{time}</p>
      {live?.thinking && <p ref={thought} title="Its thinking" className="max-h-40 overflow-y-auto text-[13px] whitespace-pre-line text-muted-foreground">{live.thinking}</p>}
    </Step>
  )
}

/** The steps of finding names, and of research. */
function Log({ log, trail, english, entryOf }: { log: LogStep[]; trail: SceneTrail | null; english: (text: string) => string; entryOf: (ja: string) => Parameters<typeof KindIcon>[0]["entry"] | undefined }) {
  const found = trail?.lines?.length ? <Found lines={trail.lines} english={english} /> : null
  let part: number[] | undefined
  return (
    <>
      {log.map((s, n) => {
        if (s.part) { part = s.part; return null }
        if (s.names) {
          return (
            <Step key={n} title={part ? `Lines ${part[0]} to ${part[1]}` : "Names"} model={s.model}>
              {s.names.length ? <p className="flex flex-wrap gap-x-3 gap-y-1">{s.names.map((name) => <span key={name.ja}><Ja>{name.ja}</Ja>{name.en ? ` ${name.en}` : ""}</span>)}</p> : <p className="text-muted-foreground">Nothing new</p>}
              {!!s.passed?.length && <Fold title={`${s.passed.length} left out`}>{s.passed.map((p) => <p key={p.ja}><Ja>{p.ja}</Ja> {p.why}</p>)}</Fold>}
              {!!s.suggested?.length && <Fold title={`${s.suggested.length} suggested by Sudachi`}>{s.suggested.map((p, k) => <p key={k}><Ja>{p.ja}</Ja> {p.kind || "no answer"}</p>)}</Fold>}
              {!!s.answers?.length && (
                <Fold title={s.answers.some((a) => a.cut) ? "An answer was cut off" : "Its answers"}>
                  {s.answers.map((a, k) => <div key={k}>{s.answers!.length > 1 && <p>Lines {a.lines[0]} to {a.lines[1]}</p>}<p lang="ja" className="font-ja whitespace-pre-line">{a.said || "No answer"}</p></div>)}
                </Fold>
              )}
            </Step>
          )
        }
        if (s.decided?.length) {
          return s.decided.map((d) => {
            const entry = entryOf(d.ja)
            return (
              <Step key={`${n}-${d.ja}`} model={s.model} title={<span className="inline-flex items-start gap-2">{entry && <span className="pt-0.5"><KindIcon entry={entry} /></span>}<span>{d.en || "No English"}{!!d.guess && <span title="The reading is a guess" className="text-due"> ?</span>} <Ja>{d.ja}{d.read ? `（${d.read}）` : ""}</Ja></span></span>}>
                {d.who && <p>{english(d.who)}</p>}
                {d.same && <p className="text-muted-foreground">The same as {english(d.same)}?</p>}
                {!!d.asked?.length && <Fold title="What was asked">{d.asked.map((q, k) => <div key={k}><p>{q.question}</p><p className="text-foreground">{q.answer || "No answer"}</p></div>)}</Fold>}
              </Step>
            )
          })
        }
        if (s.not_names?.length) return <Step key={n} title="Not a name" model={s.model}><p><Ja>{s.not_names.join("、")}</Ja></p></Step>
        if (s.added) {
          const news = s.added.filter((a) => a.says), quiet = s.added.length - news.length
          return (
            <Step key={n} title="Added to the cards" model={s.model}>
              {news.map((a) => <p key={a.ja}><span className="font-medium">{english(a.ja)}</span> {english(a.says!)}</p>)}
              {quiet > 0 && <p className="text-muted-foreground">Nothing new on {quiet}</p>}
            </Step>
          )
        }
        if (s.said) return <p key={n} className="border-t border-border py-2.5 text-sm text-muted-foreground">{s.said}</p>
        if (s.questions) return <Step key={n} title="Asked" model={s.model}>{s.questions.length ? s.questions.map((q) => <p key={q}>{english(q)}</p>) : <p className="text-muted-foreground">Nothing to look up</p>}</Step>
        if (s.words !== undefined) {
          return (
            <Step key={n} title={<>Searched <span lang="ja" className="font-ja font-normal">{s.words.split(" ").join("、")}</span></>}>
              {s.blocks?.length ? s.blocks.map((b) => <Quote key={`${b.chapter}-${b.line}`} chapter={b.chapter} text={b.ja} dim={!b.used} />) : <p className="text-muted-foreground">Nothing found</p>}
            </Step>
          )
        }
        if (s.open) return <Step key={n} title="No answer in the book so far"><p className="text-muted-foreground">{english(s.open)}</p></Step>
        if (s.concluded && trail && !found && !log.some((other) => other.open)) return <Step key={n} title="Nothing found" />
        return null
      })}
      {found}
    </>
  )
}

function Found({ lines, english }: { lines: NonNullable<SceneTrail["lines"]>; english: (text: string) => string }) {
  return (
    <Step title="Found" model="Gemma">
      {lines.map((l, n) => (
        <div key={n}>
          <p className={l.status === "told" ? "" : "text-muted-foreground"}>{english(l.text)}{l.status === "unsure" && "?"}</p>
          {l.status === "told" ? l.quote && l.place && <Quote chapter={l.place.chapter} text={l.quote} /> : l.why && <p className="text-[13px] text-muted-foreground">{l.why}</p>}
        </div>
      ))}
    </Step>
  )
}

function Step({ title, model = "", now = false, children }: { title: ReactNode; model?: string; now?: boolean; children?: ReactNode }) {
  return (
    <section className="flex flex-col gap-1.5 border-t border-border py-2.5 text-sm">
      <div className="flex items-start gap-2">
        <h3 className={`min-w-0 flex-1 font-semibold wrap-anywhere ${now ? "text-primary" : ""}`}>{title}{now && <LoaderCircle aria-hidden className="ml-2 inline size-3.5 animate-spin" />}</h3>
        <span className="shrink-0 text-[13px]/5 text-muted-foreground tabular-nums">{model}</span>
      </div>
      {children}
    </section>
  )
}

function Fold({ title, children }: { title: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="text-[13px] text-muted-foreground">
      <button type="button" aria-expanded={open} className="flex min-h-8 items-center gap-1 hover:text-foreground" onClick={() => setOpen(!open)}>{title}{open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}</button>
      {open && <div className="flex flex-col gap-1.5 wrap-anywhere">{children}</div>}
    </div>
  )
}

const Quote = ({ chapter, text, dim = false }: { chapter: number; text: string; dim?: boolean }) => (
  <p className={`flex items-start gap-2 ${dim ? "opacity-60" : ""}`}><span title={`Chapter ${chapter}`} className="min-w-6 rounded bg-background px-1.5 text-center text-[13px]/6 text-muted-foreground">{chapter}</span><Ja block>{text}</Ja></p>
)
const Ja = ({ children, block = false }: { children: ReactNode; block?: boolean }) => <span lang="ja" className={`font-ja text-sm text-muted-foreground wrap-anywhere ${block ? "block" : ""}`}>{children}</span>

function Chip({ title, on, busy = false, dim, onClick, children }: { title: string; on: boolean; busy?: boolean; dim: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" title={title} aria-label={title} aria-pressed={on} onClick={onClick}
      className={`grid h-8 min-w-8 place-items-center rounded-md px-2 text-[13px] font-medium aria-pressed:bg-primary aria-pressed:text-primary-foreground ${busy ? "outline-2 outline-offset-1 outline-primary" : ""} ${dim ? "bg-transparent text-muted-foreground hover:bg-secondary" : "bg-secondary hover:bg-secondary/70"}`}>{children}</button>
  )
}
