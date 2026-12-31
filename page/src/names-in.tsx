import type { ReactNode } from "react"
import type { Entry } from "./api"
import { colourOf } from "./names"

export const plain = (text: string) => text.replace(/《[^》]*》/g, "").replace(/｜/g, "")

type Found = { start: number; end: number; entry: Entry }
export type Finder = (text: string) => Found[]

/** Finds the names in a text. The longest counts, and none inside another. In English only as whole words. */
export function finder(entries: Entry[], language: "ja" | "en"): Finder {
  const known = new Map<string, [string, Entry][]>()
  for (const entry of entries) {
    if (entry.status === "rejected") continue
    for (const name of entry.names) {
      const text = name[language], first = text[0]
      if (first) known.set(first, [...(known.get(first) ?? []), [text, entry]])
    }
  }
  for (const list of known.values()) list.sort((a, b) => b[0].length - a[0].length)
  const letter = /[\p{L}\p{N}]/u, inside = (c: string | undefined) => language === "en" && !!c && letter.test(c)
  return (text) => {
    const found: Found[] = []
    for (let at = 0; at < text.length;) {
      const match = known.get(text[at]!)?.find(([name]) => text.startsWith(name, at) && !inside(text[at - 1]) && !inside(text[at + name.length]))
      if (match) found.push({ start: at, end: at + match[0].length, entry: match[1] })
      at += match ? match[0].length : 1
    }
    return found
  }
}

// The page listens for clicks, so that a long chapter doesn't have to be drawn again for a card.
function NameButton({ entry, children }: { entry: Entry; children: ReactNode }) {
  return <button type="button" data-name={entry.id} className="rounded-t-[3px] border-b-2 px-0.5 hover:bg-secondary" style={{ borderColor: colourOf(entry) }}>{children}</button>
}

export function English({ text, find }: { text: string; find: Finder }) {
  const parts: ReactNode[] = []
  let at = 0
  for (const { start, end, entry } of find(text)) {
    parts.push(text.slice(at, start), <NameButton key={start} entry={entry}>{text.slice(start, end)}</NameButton>)
    at = end
  }
  return <>{parts}{text.slice(at)}</>
}

/** What a model wrote, with the names in English. */
export function inEnglish(text: string, find: Finder) {
  let written = "", at = 0
  for (const { start, end, entry } of find(text)) {
    written += text.slice(at, start) + (entry.names.find((n) => n.ja === text.slice(start, end))?.en || text.slice(start, end))
    at = end
  }
  return written + text.slice(at)
}

type Piece = { text: string; reading: string; start: number; end: number }

/** 渉《わたる》は in pieces: each letter, or a word with its reading. */
function pieces(raw: string) {
  const found: Piece[] = []
  let at = 0, length = 0
  const push = (text: string, reading = "") => { found.push({ text, reading, start: length, end: length + text.length }); length += text.length }
  for (const m of raw.matchAll(/(?:｜([^｜《》]+)|([\u3400-\u9fff\uf900-\ufaff々〆ヶ]+|[ァ-ヿ]+))《([^》]*)》/g)) {
    for (const c of plain(raw.slice(at, m.index))) push(c)
    push(m[1] ?? m[2] ?? "", m[3])
    at = m.index + m[0].length
  }
  for (const c of plain(raw.slice(at))) push(c)
  return found
}
const show = (list: Piece[]) => {
  const parts: ReactNode[] = []
  for (const p of list) {
    if (p.reading) parts.push(<ruby key={p.start}>{p.text}<rt>{p.reading}</rt></ruby>)
    else if (typeof parts.at(-1) === "string") parts.push(parts.pop() + p.text)
    else parts.push(p.text)
  }
  return parts
}

/** Japanese with its furigana. A name can cover several readings, so it is never cut inside one. */
export function Japanese({ text, find }: { text: string; find: Finder }) {
  const all = pieces(text), parts: ReactNode[] = []
  let i = 0
  for (const { start, end, entry } of find(all.map((p) => p.text).join(""))) {
    let from = i
    while (from < all.length && all[from]!.end <= start) from++
    let to = from
    while (to < all.length && all[to]!.start < end) to++
    if (from === to) continue // it is in the same piece as the name before
    parts.push(...show(all.slice(i, from)).map((p, n) => <span key={`${i}-${n}`}>{p}</span>), <NameButton key={`name-${start}`} entry={entry}>{show(all.slice(from, to))}</NameButton>)
    i = to
  }
  return <>{parts}{show(all.slice(i))}</>
}
