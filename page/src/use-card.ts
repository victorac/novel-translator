import { type RefObject, useEffect, useLayoutEffect, useRef, useState } from "react"

type Open = { id: number; small: boolean; at: number }
export type Marks = { list: { top: number; now: boolean }[]; right: number }

/** The card that is open, small at the name or whole beside the text, and where its name is in the text.
 *  text: what is drawn there, so that it is looked at again when that changes. */
export function useCard(pane: RefObject<HTMLElement | null>, text: unknown, start: number | null) {
  const [open, setOpen] = useState<Open | null>(null)
  const [tops, setTops] = useState<{ tops: number[]; right: number }>({ tops: [], right: 0 }) // of every place, as a part of the height
  const anchor = useRef<HTMLElement | null>(null), small = useRef<HTMLDivElement>(null), up = useRef<boolean | null>(null), started = useRef(false)
  const id = open?.id

  /** Each place once: in the Japanese, or in the English if that is alone. */
  function places(name: number) {
    const all = [...(pane.current?.querySelectorAll<HTMLElement>(`[data-name="${name}"]`) ?? [])], ja = all.filter((e) => e.closest('[lang="ja"]'))
    return ja.length ? ja : all
  }
  function show(name: number, at: number, isSmall: boolean) {
    const element = places(name)[at] ?? null
    anchor.current = element
    up.current = null
    setOpen({ id: name, at, small: isSmall })
    if (!element || !pane.current) return
    const box = element.getBoundingClientRect(), head = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0
    if (box.top < head || box.bottom > innerHeight) element.scrollIntoView({ block: "center" })
  }
  /** From a list: the next place from the place in the text. */
  function pick(name: number) {
    const head = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0
    const at = places(name).findIndex((e) => e.getBoundingClientRect().top >= head)
    show(name, Math.max(0, at), false)
  }
  function go(by: number) {
    if (!open) return
    const of = places(open.id).length
    if (of) show(open.id, (open.at + by + of) % of, open.small)
  }
  /** A click on a name in the text, in either language. */
  function click(target: EventTarget) {
    const element = (target as HTMLElement).closest<HTMLElement>("[data-name]")
    if (!element) return
    const name = Number(element.dataset.name), all = places(name), line = element.closest("[data-line]")
    anchor.current = element
    up.current = null
    setOpen({ id: name, small: true, at: Math.max(0, all.includes(element) ? all.indexOf(element) : all.findIndex((e) => e.closest("[data-line]") === line)) })
  }

  // The link to a chapter from a card
  useLayoutEffect(() => {
    if (!text || started.current) return
    started.current = true
    if (start) show(start, 0, false)
  })

  useEffect(() => {
    const inside = pane.current?.firstElementChild
    if (!id || !inside) return
    const look = () => {
      const box = pane.current!, zero = box.getBoundingClientRect().top - box.scrollTop
      setTops({ tops: places(id).map((e) => (e.getBoundingClientRect().top - zero) / box.scrollHeight), right: box.offsetWidth - box.clientWidth })
    }
    const watch = new ResizeObserver(look)
    watch.observe(inside)
    look()
    return () => watch.disconnect()
  }, [id, text])

  // Next to its name, below if there is room. It stays on that side.
  useLayoutEffect(() => {
    const card = small.current, inside = card?.offsetParent
    if (!open?.small || !card || !inside) return
    if (!anchor.current?.isConnected) anchor.current = places(open.id)[open.at] ?? null
    const name = anchor.current
    if (!name) return
    const box = name.getClientRects()[0] ?? name.getBoundingClientRect(), zero = inside.getBoundingClientRect(), head = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0
    up.current ??= box.bottom + card.offsetHeight + 16 > innerHeight && box.top - card.offsetHeight - 16 > head
    card.style.top = `${up.current ? box.top - zero.top - card.offsetHeight - 8 : box.bottom - zero.top + 8}px`
    card.style.left = `${Math.max(0, Math.min(box.left - zero.left, zero.width - card.offsetWidth))}px`
  })
  useEffect(() => {
    if (open?.small) small.current?.focus({ preventScroll: true })
  }, [open?.small, id])

  // A click elsewhere closes the small card, and so does Escape, unless it was for a field.
  useEffect(() => {
    if (!open?.small) return
    const click = (e: MouseEvent) => {
      if (!(e.target as Element).closest("[data-name], [data-card], [role=alertdialog], [role=alert]") && !document.querySelector("[role=alertdialog]")) setOpen(null)
    }
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || e.isComposing) return
      anchor.current?.focus({ preventScroll: true })
      setOpen(null)
    }
    document.addEventListener("click", click, true)
    document.addEventListener("keydown", key)
    return () => { document.removeEventListener("click", click, true); document.removeEventListener("keydown", key) }
  }, [open?.small])

  const of = tops.tops.length, at = Math.min(open?.at ?? 0, Math.max(0, of - 1))
  const marks: Marks = { list: open ? tops.tops.map((top, n) => ({ top, now: n === at })) : [], right: tops.right }
  return { id, isSmall: !!open?.small, small, places: { at, of, go }, marks, click, pick, whole: () => setOpen((now) => now && { ...now, small: false }), close: () => setOpen(null) }
}
