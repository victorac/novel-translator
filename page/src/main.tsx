import { StrictMode, useSyncExternalStore } from "react"
import { createRoot } from "react-dom/client"
import { AddBook } from "./add-book"
import { AddChapters } from "./add-chapters"
import { BookPage } from "./book"
import { ChapterPage } from "./chapter"
import { Books } from "./books"
import "./styles.css"

const onHash = (changed: () => void) => {
  addEventListener("hashchange", changed)
  return () => removeEventListener("hashchange", changed)
}

function App() {
  const place = useSyncExternalStore(onHash, () => location.hash)
  const book = /^#\/book\/(\d+)(?:\/(add|\d+))?(?:\/name\/(\d+))?$/.exec(place)
  if (book?.[2] && book[2] !== "add") return <ChapterPage key={place} book={Number(book[1])} id={Number(book[2])} name={Number(book[3]) || null} />
  if (book?.[2]) return <AddChapters key={book[1]} id={Number(book[1])} />
  if (book) return <BookPage key={place} id={Number(book[1])} name={Number(book[3]) || null} />
  return place === "#/add" ? <AddBook /> : <Books />
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>)
