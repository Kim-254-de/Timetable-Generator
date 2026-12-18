/**
 * The text of a PDF and where it sits on each page, read with Mozilla's PDF reader. Only
 * documentTables imports this, and only when a PDF is picked, so the reader is a separate
 * download. A copy of this file is in the other web app: change both.
 */
import { getDocument, GlobalWorkerOptions } from 'pdfjs-dist'
import PdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?worker'
import { ImportError, type PdfItem } from './documentTables'

// Bundled as a plain same-origin .js worker, which the site's content security policy and
// nginx's file types both allow (a .mjs file or a blob: worker would be refused). One is enough.
GlobalWorkerOptions.workerPort = new PdfWorker()

const MAX_PAGES = 80

export async function pdfItems(data: Uint8Array): Promise<PdfItem[]> {
  const task = getDocument({ data })
  let doc
  try {
    doc = await task.promise
  } catch (err) {
    if ((err as { name?: string }).name === 'PasswordException') {
      throw new ImportError('This PDF is locked with a password. Remove the password, or import the Word version instead.')
    }
    throw new ImportError('This PDF could not be read. Import the Word or Excel version of the same document instead.')
  }
  try {
    if (doc.numPages > MAX_PAGES) throw new ImportError(`This PDF has more than ${MAX_PAGES} pages. Keep only the pages with the tables you need.`)
    const items: PdfItem[] = []
    for (let page = 1; page <= doc.numPages; page++) {
      const content = await (await doc.getPage(page)).getTextContent()
      for (const it of content.items) {
        if (!('str' in it) || !it.str.trim()) continue
        const [, , c = 0, d = 0, x = 0, y = 0] = it.transform as number[]
        items.push({ page, x, y, width: it.width, size: Math.hypot(c, d) || it.height || 10, text: it.str })
      }
    }
    if (!items.length) throw new ImportError('This PDF has no text to read: it is probably a scan. Import the Word or Excel version instead.')
    return items
  } finally {
    void task.destroy()
  }
}
