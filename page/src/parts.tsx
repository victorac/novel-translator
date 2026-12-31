import { X } from "lucide-react"
import { Fragment, type ReactNode, useRef } from "react"
import { recall, remember } from "./api"
import { IconButton } from "./ui/button"

export function Top({ children }: { children: ReactNode }) {
  return <header className="sticky top-0 z-10 flex min-h-[69px] flex-wrap items-center gap-x-3 gap-y-2 border-b border-border bg-card px-7 py-3">{children}</header>
}

export function Bar({ part }: { part: number }) {
  return <span aria-hidden className="block h-1 overflow-hidden rounded-full bg-track"><span className="block h-full bg-primary" style={{ width: `${100 * part}%` }} /></span>
}

/** What went wrong, until it is closed or something works again. */
export function Problem({ text, onClose }: { text: string; onClose: () => void }) {
  if (!text) return null
  return (
    <div role="alert" className="fixed bottom-6 left-1/2 z-40 flex max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-2 rounded-xl border border-destructive bg-card py-1 pr-1 pl-4 shadow-2xl">
      {text}
      <IconButton label="Close" onClick={onClose}><X /></IconButton>
    </div>
  )
}

/** 渉《わたる》 with its reading above. The app writes a ｜ where the word begins, if it isn't only kanji. */
export function Furigana({ text }: { text: string }) {
  return text.split(/(｜[^｜《》]+《[^》]+》|(?:[\u3400-\u9fff\uf900-\ufaff々〆ヶ]+|[ァ-ヿ]+)《[^》]+》)/).map((part, n) => {
    const found = /^｜?(.+)《(.+)》$/.exec(part)
    return found ? <ruby key={n}>{found[1]}<rt>{found[2]}</rt></ruby> : <Fragment key={n}>{part}</Fragment>
  })
}

const NARROW = 300, RAIL = 380
const setRail = (width: number) => document.documentElement.style.setProperty("--rail", `${width}px`)
setRail(recall<number>("rail") ?? RAIL)

/** The left edge of the names: dragged, or moved with the arrow keys. A double click puts it back. The width is kept in this browser. */
export function RailEdge({ className = "" }: { className?: string }) {
  const edge = useRef<HTMLDivElement>(null)
  const rail = () => edge.current!.parentElement!.nextElementSibling!
  function to(width: number, keep = true) {
    const now = Math.round(Math.max(NARROW, Math.min(width, innerWidth / 2)))
    setRail(now)
    if (keep) remember("rail", now)
  }
  return (
    <div className={`relative z-[4] w-0 max-[1039px]:hidden ${className}`}>
      <div ref={edge} role="separator" aria-orientation="vertical" aria-label="Width of the names" title="Drag to resize" tabIndex={0}
        className="absolute inset-y-0 left-0 w-2 cursor-col-resize touch-none border-l-2 border-transparent hover:border-primary focus-visible:border-primary focus-visible:outline-none active:border-primary"
        onPointerDown={(e) => { if (e.button === 0) { e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId) } }}
        onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) to(rail().getBoundingClientRect().right - e.clientX, false) }}
        onLostPointerCapture={() => to(rail().getBoundingClientRect().width)}
        onDoubleClick={() => to(RAIL)}
        onKeyDown={(e) => {
          const by = { ArrowLeft: 20, ArrowRight: -20 }[e.key]
          if (by) { e.preventDefault(); to(rail().getBoundingClientRect().width + by) }
        }} />
    </div>
  )
}
