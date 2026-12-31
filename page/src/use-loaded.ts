import { useCallback, useEffect, useRef, useState } from "react"
import { getJob, type Job, message } from "./api"

/** What a page shows, loaded again after each change, when the page is opened again, and when the app itself changed something.
 *  job: what the app is doing meanwhile. */
export function useLoaded<T>(get: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState("")
  const getter = useRef(get), asked = useRef(0), version = useRef<number | null>(null), looked = useRef(0)
  const unloaded = useRef("") // why loading failed. Only that goes away by loading again, not what a click brought up
  getter.current = get

  const load = useCallback(async () => {
    const mine = ++asked.current
    try {
      const answer = await getter.current()
      if (mine !== asked.current) return // a later one is on its way
      setData(answer)
      setProblem((shown) => (shown === unloaded.current ? "" : shown))
    } catch (error) {
      if (mine === asked.current) setProblem((unloaded.current = message(error)))
    }
  }, [])

  /** Looks what the app is doing. Tells whether it is busy. */
  const look = useCallback(async () => {
    const mine = ++looked.current
    try {
      const now = await getJob()
      if (mine !== looked.current) return now.busy
      setJob((before) => (JSON.stringify(before) === JSON.stringify(now) ? before : now))
      if (now.version !== version.current) void load() // the first time too, so that nothing falls between
      version.current = now.version
      return now.busy
    } catch (error) {
      if (version.current === null) setProblem((unloaded.current = message(error))) // later on, the app may only be starting again
      return false
    }
  }, [load])

  useEffect(() => {
    let timer = 0, here = true
    async function next() {
      const running = !document.hidden && (await look())
      if (here) timer = window.setTimeout(next, running ? 900 : 4000)
    }
    // Coming back, or something that was just started: at once
    function again() {
      clearTimeout(timer)
      timer = window.setTimeout(next)
    }
    function focus() { void load(); again() }
    void next()
    addEventListener("focus", focus)
    addEventListener("novel-look", again)
    return () => { here = false; clearTimeout(timer); removeEventListener("focus", focus); removeEventListener("novel-look", again) }
  }, [load, look])

  /** Does one thing at a time, then shows how it is now. Tells whether it worked. */
  const act = useCallback(async (what: () => Promise<unknown>) => {
    setBusy(true)
    setProblem("")
    try {
      await what()
      await load()
      dispatchEvent(new Event("novel-look"))
      return true
    } catch (error) {
      setProblem(message(error))
      return false
    } finally {
      setBusy(false)
    }
  }, [load])

  return { data, job, busy, act, problem, setProblem }
}
