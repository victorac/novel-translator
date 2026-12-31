import { Check, X } from "lucide-react"
import { type ComponentProps, type FocusEvent, type KeyboardEvent, useEffect, useRef, useState } from "react"
import { IconButton } from "./button"
import { Input, Textarea } from "./field"

/** Enter saves and Escape cancels, in every field. While typing Japanese, both belong to the list of words. */
export function onKeys(save: () => void, cancel: () => void) {
  return (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return
    if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); save() }
    if (event.key === "Escape") { event.preventDefault(); cancel() }
  }
}

/** One line of text being changed. It closes when it is saved, and stays open if that didn't work. */
export function EditLine({ label, value, lang = "ja", busy, className, mayBeEmpty = false, onSave, onClose }: {
  label: string; value: string; lang?: string; busy: boolean; className?: string; mayBeEmpty?: boolean; onSave: (text: string) => Promise<boolean>; onClose: () => void
}) {
  const [text, setText] = useState(value)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => field.current?.select(), [])
  async function save() {
    const now = text.trim()
    if (busy) return
    if (now === value || (!now && !mayBeEmpty) || (await onSave(now))) onClose()
  }
  return (
    <div className="flex min-w-0 flex-1 items-center gap-1">
      <Input ref={field} lang={lang} aria-label={label} className={className} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKeys(save, onClose)} />
      <IconButton label="Save (Enter)" className="text-good" disabled={busy} onClick={save}><Check /></IconButton>
      <IconButton label="Cancel (Escape)" onClick={onClose}><X /></IconButton>
    </div>
  )
}

type Saved = Omit<ComponentProps<"input">, "value" | "onChange" | "onBlur" | "onKeyDown"> & {
  value: string; lines?: boolean; stay?: boolean; onSave: (text: string) => Promise<boolean>; onDone?: () => void
}
/** A field that is always open. Enter saves, and so does leaving it; Escape puts back what was there. What is typed is never replaced by what is
 *  loaded meanwhile. lines: Shift and Enter starts a new one. onDone: it was left, or there was nothing to save. stay: only leaves with Escape or saving. */
export function SavedField({ value, lines = false, stay = false, onSave, onDone, className, ...props }: Saved) {
  const [shown, setShown] = useState<string | null>(null)
  const typed = useRef<string | null>(null) // what isn't saved yet
  const box = useRef<HTMLSpanElement>(null)
  function type(text: string | null) {
    typed.current = text
    setShown(text)
  }
  async function save(left: boolean) {
    const text = typed.current?.trim() ?? ""
    if (!text || text === value) {
      type(null)
      if (!left || !stay || !box.current?.parentElement?.contains(document.activeElement)) onDone?.()
      return
    }
    const mine = typed.current
    typed.current = null
    const worked = await onSave(text)
    if (typed.current !== null) return // typing went on
    if (worked) setShown(null)
    else typed.current = mine
  }
  const keys = onKeys(() => { void save(false); if (!lines) leave() }, () => { type(null); leave(); onDone?.() })
  const leave = () => (box.current?.firstElementChild as HTMLElement | null)?.blur()
  const shared = {
    value: shown ?? value, onChange: (e: { target: { value: string } }) => type(e.target.value), onKeyDown: keys,
    // A click on a button next to it is still about this line
    onBlur: (e: FocusEvent) => { if (!(stay && box.current?.parentElement?.contains(e.relatedTarget))) void save(true) },
  }
  return (
    <span ref={box} className="contents">
      {lines ? <Textarea rows={1} className={`field-sizing-content min-h-11 resize-none px-3 py-2 ${className ?? ""}`} {...(props as ComponentProps<"textarea">)} {...shared} /> : <Input className={className} {...props} {...shared} />}
    </span>
  )
}
