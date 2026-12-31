import { Copy, Download, Pencil, Play, Plus, Trash2 } from "lucide-react"
import { useState } from "react"
import { type Book, copyBook, deleteBook, englishFile, getBooks, nextChapter, renameBook } from "./api"
import { Bar, Problem, Top } from "./parts"
import { Ask } from "./ui/ask"
import { Button, IconButton } from "./ui/button"
import { EditLine } from "./ui/edit"
import { useLoaded } from "./use-loaded"

export function Books() {
  const { data: books, busy, act, problem, setProblem } = useLoaded(getBooks)
  const [renaming, setRenaming] = useState<number | null>(null)
  const [deleting, setDeleting] = useState<Book | null>(null)

  const add = <Button asChild><a href="#/add"><Plus />Book</a></Button>
  return (
    <>
      <Top>
        <h1 className="text-xl font-semibold">Books</h1>
        <span className="flex-1" />
        {books?.length !== 0 && add}
      </Top>
      <main className="mx-auto w-full max-w-[1240px] overflow-x-auto px-7 py-8">
        {books?.length === 0 && <div className="flex justify-center py-24">{add}</div>}
        {!!books?.length && (
          <table className="w-full min-w-[860px] table-fixed border-separate border-spacing-0">
            <thead>
              <tr className="text-left text-[13px] text-muted-foreground *:border-b *:border-border *:px-3 *:pb-2.5 *:font-medium">
                <th scope="col" className="w-2/5">Title</th>
                <th scope="col">Translated</th>
                <th scope="col">Go on with</th>
                <td />
              </tr>
            </thead>
            <tbody>
              {books.map((book) => (
                <tr key={book.id} className="*:border-b *:border-border *:px-3 *:py-2.5">
                  <th scope="row" className="text-left font-normal">
                    {renaming === book.id ? (
                      <EditLine label="Title" value={book.title} busy={busy} className="font-ja text-lg" onClose={() => setRenaming(null)} onSave={(title) => act(() => renameBook(book.id, title))} />
                    ) : (
                      <div className="flex items-center gap-1">
                        <a href={`#/book/${book.id}`} lang="ja" className="min-w-0 py-2 font-ja text-lg wrap-anywhere hover:text-white">{book.title}</a>
                        <IconButton label="Rename" onClick={() => setRenaming(book.id)}><Pencil /></IconButton>
                      </div>
                    )}
                  </th>
                  <td><Progress book={book} /></td>
                  <td><GoOn book={book} /></td>
                  <td>
                    <div className="flex justify-end">
                      {book.chapters.some((c) => c.begun)
                        ? <IconButton label="Save the English as an EPUB" asChild><a href={englishFile(book.id)} download><Download /></a></IconButton>
                        : <IconButton label="Save the English as an EPUB" disabled><Download /></IconButton>}
                      <IconButton label="Start again in a copy" disabled={busy} onClick={() => act(() => copyBook(book.id))}><Copy /></IconButton>
                      <IconButton label="Delete" disabled={busy} onClick={() => setDeleting(book)}><Trash2 /></IconButton>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </main>
      {deleting && (
        <Ask title={<>Delete <span lang="ja" className="font-ja">{deleting.title}</span>?</>} text="Its English, names and notes go too. This can’t be undone." action="Delete"
          onClose={() => setDeleting(null)} onAction={() => act(() => deleteBook(deleting.id))} />
      )}
      <Problem text={problem} onClose={() => setProblem("")} />
    </>
  )
}

function Progress({ book }: { book: Book }) {
  const done = book.chapters.filter((c) => c.done).length, all = book.chapters.length
  if (!all) return <span className="text-muted-foreground" title="Nothing to translate">—</span>
  return (
    <div className="flex flex-col gap-1.5">
      <span>{done} <span className="text-muted-foreground">of {all} {all === 1 ? "chapter" : "chapters"}</span></span>
      <Bar part={all ? done / all : 0} />
    </div>
  )
}

function GoOn({ book }: { book: Book }) {
  const next = nextChapter(book)
  if (!next) return null
  return <Button variant="secondary" asChild><a href={`#/book/${book.id}/${next.id}`}><Play className="size-[15px]" />Chapter {next.position}</a></Button>
}
