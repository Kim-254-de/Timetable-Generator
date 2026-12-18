/**
 * Reading the tables out of a Word (.docx), LibreOffice (.odt) or PDF document in the browser,
 * for the import dialogs. Word and LibreOffice files are zips of XML, so they need no library and
 * no upload: this unzips the one part that holds the text and reads every table. A PDF has no
 * tables, only text placed on the page, so its columns are rebuilt from where the heading row
 * sits (the PDF reader loads only when a PDF is picked). The rows kept are those under a
 * heading row that names our columns. Title rows between them ("YEAR 1 SEMESTER 2 – 80 students")
 * and repeated heading rows are left out. A copy of this file is in the other web app: change both.
 */

/** A file that can't be read, with a message to show as it is. */
export class ImportError extends Error {}

/** A column the import fills, as the dialogs describe it. */
export interface ImportColumn {
  key: string
  label: string
  /** Other headings that mean this column in people's own documents, e.g. "Course code". */
  aliases?: string[]
}

/** "Staff number" and "staff_number" both name the staff_number column. */
export const headerKey = (h: string) => h.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')

/** The column a heading names (by its key, label or an alias), or undefined. */
export function columnFor(heading: string, columns: ImportColumn[]): ImportColumn | undefined {
  const h = headerKey(heading)
  if (!h) return undefined
  return columns.find((c) => c.key === h || headerKey(c.label) === h || (c.aliases ?? []).some((a) => headerKey(a) === h))
}

/** How many of our columns a row names. */
export function namedColumns(row: string[], columns: ImportColumn[]): number {
  return new Set(row.map((cell) => columnFor(cell, columns)?.key).filter(Boolean)).size
}

const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const PDF_TYPE = 'application/pdf'
const DOCX_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
const ODT_TYPE = 'application/vnd.oasis.opendocument.text'

/** What the import button offers in the file picker. */
export const IMPORT_ACCEPT = ['.xlsx', '.csv', '.txt', '.docx', '.odt', '.xls', '.doc', '.pdf', XLSX_TYPE, DOCX_TYPE, ODT_TYPE, PDF_TYPE, 'text/csv', 'text/plain'].join(',')

export type ImportKind = 'spreadsheet' | 'text' | 'docx' | 'odt' | 'pdf'

/** How a chosen file is read, or the plain message saying why it can't be. */
export function importKind(file: { name: string; type: string }): { kind: ImportKind } | { message: string } {
  const name = file.name.toLowerCase()
  const ext = name.includes('.') ? name.slice(name.lastIndexOf('.')) : ''
  if (ext === '.xlsx' || file.type === XLSX_TYPE) return { kind: 'spreadsheet' }
  if (ext === '.docx' || file.type === DOCX_TYPE) return { kind: 'docx' }
  if (ext === '.odt' || file.type === ODT_TYPE) return { kind: 'odt' }
  if (ext === '.pdf' || file.type === PDF_TYPE) return { kind: 'pdf' }
  if (ext === '.csv' || ext === '.txt' || ext === '.tsv' || file.type.startsWith('text/')) return { kind: 'text' }
  if (ext === '.xls') return { message: 'This is an old Excel file (.xls). In Excel, use File > Save As > Excel Workbook (.xlsx), then import that.' }
  if (ext === '.doc') return { message: 'This is an old Word file (.doc). In Word, use File > Save As > Word Document (.docx), then import that.' }
  return { message: 'This kind of file can\'t be imported. Use an Excel, CSV or Word file.' }
}

export const MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
/** What the text part may unpack to, so a small file can't expand without limit. */
const MAX_UNPACKED_BYTES = 40 * 1024 * 1024

const NOT_READABLE = 'This document could not be read. Open it in Word, save it again as .docx, and import that.'

/** One file out of a zip: stored or deflated, the two methods Word and LibreOffice use. */
async function unzipEntry(bytes: Uint8Array, wanted: string): Promise<Uint8Array> {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  let end = -1
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 22 - 0xffff); i--) {
    if (view.getUint32(i, true) === 0x06054b50) { end = i; break }
  }
  if (end < 0) throw new ImportError(NOT_READABLE)
  const count = view.getUint16(end + 10, true)
  let at = view.getUint32(end + 16, true)
  const decoder = new TextDecoder()
  for (let n = 0; n < count && at + 46 <= bytes.length; n++) {
    if (view.getUint32(at, true) !== 0x02014b50) break
    const method = view.getUint16(at + 10, true)
    const packed = view.getUint32(at + 20, true)
    const size = view.getUint32(at + 24, true)
    const nameLength = view.getUint16(at + 28, true)
    const skip = nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true)
    const local = view.getUint32(at + 42, true)
    const name = decoder.decode(bytes.subarray(at + 46, at + 46 + nameLength))
    at += 46 + skip
    if (name !== wanted) continue
    if (size > MAX_UNPACKED_BYTES) throw new ImportError('This document is too large to read. Remove pictures from it, or keep only the tables you need.')
    const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true)
    const data = bytes.subarray(start, start + packed)
    if (method === 0) return data
    if (method !== 8 || typeof DecompressionStream === 'undefined') throw new ImportError(NOT_READABLE)
    const inflate = new DecompressionStream('deflate-raw')
    const writer = inflate.writable.getWriter()
    void writer.write(data as Uint8Array<ArrayBuffer>).then(() => writer.close()).catch(() => undefined)
    try {
      return new Uint8Array(await new Response(inflate.readable).arrayBuffer())
    } catch {
      throw new ImportError(NOT_READABLE)
    }
  }
  throw new ImportError(NOT_READABLE)
}

const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
const TABLE = 'urn:oasis:names:tc:opendocument:xmlns:table:1.0'
const TEXT = 'urn:oasis:names:tc:opendocument:xmlns:text:1.0'

const clean = (s: string) => s.replace(/\s+/g, ' ').trim()
const childrenNamed = (el: Element, ns: string, name: string) =>
  Array.from(el.children).filter((c) => c.namespaceURI === ns && c.localName === name)

/** The text of a Word paragraph. */
const wordText = (p: Element) =>
  Array.from(p.getElementsByTagNameNS(W, '*'))
    .map((r) => (r.localName === 't' ? r.textContent ?? '' : r.localName === 'tab' || r.localName === 'br' ? ' ' : ''))
    .join('')

/** Cells of a Word row, including those inside content controls; a merged cell keeps its columns. */
function wordCells(row: Element): string[] {
  const cells: string[] = []
  const visit = (el: Element) => {
    for (const child of Array.from(el.children)) {
      if (child.namespaceURI !== W) continue
      if (child.localName === 'sdt' || child.localName === 'sdtContent') visit(child)
      if (child.localName !== 'tc') continue
      cells.push(clean(Array.from(child.getElementsByTagNameNS(W, 'p')).map(wordText).join(' ')))
      const span = Number(child.getElementsByTagNameNS(W, 'gridSpan')[0]?.getAttributeNS(W, 'val') ?? 1)
      for (let i = 1; i < Math.min(span, 60); i++) cells.push('')
    }
  }
  visit(row)
  return cells
}

/** Cells of a LibreOffice row; repeated empty cells (a row's blank tail) are kept short. */
function odtCells(row: Element): string[] {
  const cells: string[] = []
  for (const cell of Array.from(row.children)) {
    if (cell.namespaceURI !== TABLE || (cell.localName !== 'table-cell' && cell.localName !== 'covered-table-cell')) continue
    const text = clean(Array.from(cell.getElementsByTagNameNS(TEXT, 'p')).map((p) => p.textContent ?? '').join(' '))
    const repeat = Math.min(Number(cell.getAttributeNS(TABLE, 'number-columns-repeated') ?? 1), text ? 60 : 1)
    for (let i = 0; i < repeat; i++) cells.push(text)
  }
  return cells
}

/**
 * Every table in the document, in order, as rows of text cells. Each paragraph between the
 * tables comes as a table of one cell, so headings such as the programme above a table are
 * kept in their place. A PDF's columns are found from its heading rows, so it needs the
 * columns we look for.
 */
export async function readDocumentTables(file: Blob, kind: 'docx' | 'odt' | 'pdf', columns: ImportColumn[]): Promise<string[][][]> {
  if (file.size > MAX_DOCUMENT_BYTES) throw new ImportError('This document is larger than 10 MB. Remove pictures from it, or keep only the tables you need.')
  const bytes = new Uint8Array(await file.arrayBuffer())
  if (kind === 'pdf') {
    const { pdfItems } = await import('./readPdf')
    return pdfTables(await pdfItems(bytes), columns)
  }
  const xml = new TextDecoder().decode(await unzipEntry(bytes, kind === 'docx' ? 'word/document.xml' : 'content.xml'))
  const doc = new DOMParser().parseFromString(xml, 'application/xml')
  if (doc.getElementsByTagName('parsererror').length) throw new ImportError(NOT_READABLE)
  const inside = (el: Element, ns: string, name: string) => {
    for (let up = el.parentElement; up; up = up.parentElement) if (up.namespaceURI === ns && up.localName === name) return up
    return null
  }
  const blocks: string[][][] = []
  const paragraph = (text: string) => { const t = clean(text); if (t) blocks.push([[t]]) }
  if (kind === 'docx') {
    for (const el of Array.from(doc.getElementsByTagNameNS(W, '*'))) {
      if (el.localName === 'tbl') blocks.push(childrenNamed(el, W, 'tr').map(wordCells))
      else if (el.localName === 'p' && !inside(el, W, 'tbl')) paragraph(wordText(el))
    }
    return blocks
  }
  // Rows can sit in header-row groups; a table inside a cell is its own table, so its rows are skipped here.
  for (const el of Array.from(doc.getElementsByTagNameNS('*', '*'))) {
    if (el.namespaceURI === TABLE && el.localName === 'table') {
      blocks.push(Array.from(el.getElementsByTagNameNS(TABLE, 'table-row')).filter((r) => inside(r, TABLE, 'table') === el).map(odtCells))
    } else if (el.namespaceURI === TEXT && (el.localName === 'p' || el.localName === 'h') && !inside(el, TABLE, 'table') && !inside(el, TEXT, 'p')) {
      paragraph(el.textContent ?? '')
    }
  }
  return blocks
}

/** A class as a heading in the document gives it: "BACHELOR OF … YEAR 1 SEMESTER 2 (80 Students)". */
export interface DocumentClass {
  programme: string
  year: number
  semester: number
  students: number | null
}

const YEAR_SEMESTER = /\bY(?:EAR)?\s*(\d)\s*[,.]?\s*S(?:EM(?:ESTER)?)?\s*(\d)\b/i
const PROGRAMME = /^(?:\d+\s*\.\s*)?(?:BACHELORS?|DIPLOMA|CERTIFICATE|MASTERS?|DOCTOR(?:ATE)?|PHD|B\.?\s?A\b|B\.?\s?SC\b|B\.?\s?ED\b|M\.?\s?SC\b|M\.?\s?A\b)/i
// A count on its own ("(80 Students)", "17- STUDENTS", "N=2000"), never the end of a phone number.
const STUDENTS = /(?<!\d)(\d{1,4})\s*[-–]?\s*STUDENTS?\b|\bN\s*=\s*(\d{1,5})\b/i
// Where a heading's notes start: the intake date, "INTAKE", the class rep, or a phone number.
const NOTES = /\s*(?:\b(?:JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUNE?|JULY?|AUG(?:UST)?|SEPT?(?:EMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)\.?\s*\d{4}\b|\bINTAKE\b|\bCLASS\s+REP\b|\d{7,}).*$/i

/** A programme's name as written, without its numbering, notes, counts in brackets or trailing dashes. */
function programmeName(text: string): string {
  return clean(text
    .replace(/^\d+\s*\.\s*/, '')
    .replace(NOTES, '')
    .replace(/\([^)]*(?:\d|student|intake)[^)]*\)?/gi, ' ')
    .replace(/[\s:,;(–—-]+$/, ''))
}

/**
 * The classes the document's headings name, in order: a heading with a year and semester
 * ("YEAR 1 SEMESTER 2", "Y1S2") is a class, of the programme named in the same heading or in
 * the last programme heading above it ("BACHELOR OF SCIENCE IN …"), with the number of students
 * it gives ("(80 Students)", "N=2000"). Group lines and unit rows are not headings. A class named
 * twice is kept once.
 */
export function documentClasses(tables: string[][][]): DocumentClass[] {
  const classes: DocumentClass[] = []
  let programme = ''
  const rows = tables.flat()
  const single = (cells: string[] | undefined) => {
    const filled = (cells ?? []).filter(Boolean)
    return filled.length === 1 ? filled[0] ?? '' : null
  }
  rows.forEach((cells, i) => {
    const text = single(cells)
    if (text === null) return
    const term = YEAR_SEMESTER.exec(text)
    if (PROGRAMME.test(text)) programme = programmeName(term ? text.slice(0, term.index) : text)
    if (!term || !programme) return
    // A heading that wraps onto the next line ("… (20" / "STUDENTS)") gives its count there;
    // a group line ("Group A: … (164 STUDENTS)") is not part of it.
    const next = single(rows[i + 1])
    const wraps = next && !YEAR_SEMESTER.test(next) && !PROGRAMME.test(next) && !/^\W*(?:GROUP|COMMON)\b/i.test(next)
    const more = wraps ? ` ${next}` : ''
    const count = STUDENTS.exec(text + more)
    const found: DocumentClass = {
      programme,
      year: Number(term[1]),
      semester: Number(term[2]),
      students: count ? Number(count[1] ?? count[2]) : null,
    }
    if (!classes.some((c) => c.programme === found.programme && c.year === found.year && c.semester === found.semester)) classes.push(found)
  })
  return classes
}

/** Whether a dialog takes classes (programme, year and semester) rather than table rows. */
export const takesClasses = (columns: ImportColumn[]) =>
  ['programme', 'year', 'semester'].every((key) => columns.some((c) => c.key === key))

/** The classes as tab-separated text under our column labels, for the class dialogs. */
export function classesText(classes: DocumentClass[], columns: ImportColumn[]): string {
  const value: Record<string, (c: DocumentClass) => string> = {
    programme: (c) => c.programme,
    year: (c) => String(c.year),
    semester: (c) => String(c.semester),
    students: (c) => (c.students == null ? '' : String(c.students)),
  }
  const shown = columns.filter((c) => value[c.key])
  return [shown.map((c) => c.label), ...classes.map((k) => shown.map((c) => value[c.key]?.(k) ?? ''))].map((r) => r.join('\t')).join('\n')
}

/** A piece of text on a PDF page: where it starts, how wide and how big it is. y grows up the page. */
export interface PdfItem {
  page: number
  x: number
  y: number
  width: number
  size: number
  text: string
}

interface PdfLine { page: number; y: number; size: number; items: PdfItem[] }
interface PdfCell { x0: number; x1: number; text: string }

/** Joins pieces of text left to right, with a space only where there is a gap. */
function joinPieces(items: PdfItem[]): string {
  let out = ''
  let end = -Infinity
  for (const it of items) {
    const text = it.text.trim()
    if (!text) continue
    out += out && it.x - end > 0.15 * it.size ? ` ${text}` : text
    end = it.x + it.width
  }
  return out
}

/** The cells of a line: pieces closer than half a letter's height belong to the same cell. */
function lineCells(items: PdfItem[]): PdfCell[] {
  const groups: PdfItem[][] = []
  let end = -Infinity
  for (const it of items) {
    const last = groups[groups.length - 1]
    if (last && it.x - end <= 0.5 * it.size) last.push(it)
    else groups.push([it])
    end = Math.max(end, it.x + it.width)
  }
  return groups.map((g) => ({ x0: g[0]?.x ?? 0, x1: Math.max(...g.map((i) => i.x + i.width)), text: joinPieces(g) }))
}

/** The PDF's text as lines, page by page and top to bottom, without the running header and footer. */
function pdfLines(items: PdfItem[]): PdfLine[] {
  const byPage = new Map<number, PdfItem[]>()
  for (const it of items) {
    if (!it.text.trim()) continue
    const list = byPage.get(it.page) ?? []
    list.push(it)
    byPage.set(it.page, list)
  }
  const pages = [...byPage.entries()].sort((a, b) => a[0] - b[0]).map(([page, list]) => {
    const lines: PdfLine[] = []
    for (const it of [...list].sort((a, b) => b.y - a.y || a.x - b.x)) {
      const line = lines[lines.length - 1]
      if (line && Math.abs(line.y - it.y) <= 0.4 * Math.max(line.size, it.size)) line.items.push(it)
      else lines.push({ page, y: it.y, size: it.size, items: [it] })
    }
    lines.forEach((l) => l.items.sort((a, b) => a.x - b.x))
    return lines
  })
  // A line among the first or last three of a page, repeated at the same height on most pages,
  // is the letterhead or footer.
  const edge = (lines: PdfLine[]) => [...lines.slice(0, 3), ...lines.slice(-3)]
  const key = (l: PdfLine) => `${Math.round(l.y / 2)}|${joinPieces(l.items)}`
  const seen = new Map<string, number>()
  for (const lines of pages) {
    for (const k of new Set(edge(lines).map(key))) seen.set(k, (seen.get(k) ?? 0) + 1)
  }
  const repeated = (l: PdfLine) => pages.length > 1 && (seen.get(key(l)) ?? 0) >= Math.max(2, pages.length / 2)
  return pages.flatMap((lines) => {
    const edges = new Set(edge(lines))
    return lines.filter((l) => !(edges.has(l) && repeated(l)))
  })
}

/**
 * A PDF's text as table rows. A line naming our columns is a heading row: each heading sets a
 * column, and the lines below are split into those columns (until the next heading row). A
 * column starts a little left of its heading, as centred numbers and cell padding do.
 * Text wrapped onto the next line of a cell (a line with its first column empty, or with much
 * less in it than the row above) is added to the row above; a line above the first column's
 * text (a cell centred in a taller row) is added to the row below. Text that runs across
 * columns is a title.
 */
export function pdfTables(items: PdfItem[], columns: ImportColumn[]): string[][][] {
  const lines = pdfLines(items)
  const best = Math.max(0, ...lines.map((l) => namedColumns(lineCells(l.items).map((c) => c.text), columns)))
  const needed = Math.min(2, best)
  const rows: string[][] = []
  let bounds: number[] | null = null
  let previous: { cells: string[]; page: number; y: number; filled: number } | null = null
  let pending: { cells: string[]; page: number; y: number } | null = null
  const flush = () => {
    if (pending) rows.push(pending.cells)
    pending = null
  }
  const merge = (into: string[], cells: string[], after: boolean) =>
    cells.forEach((t, i) => {
      if (!t) return
      const [top, bottom] = after ? [into[i] ?? '', t] : [t, into[i] ?? '']
      // A word broken at its hyphen ("Object-" / "Oriented") joins up again.
      into[i] = !top ? bottom : !bottom ? top : top.endsWith('-') ? `${top}${bottom}` : `${top} ${bottom}`
    })
  let lastPage = 0
  for (const line of lines) {
    const firstOnPage = line.page !== lastPage
    lastPage = line.page
    const cells = lineCells(line.items)
    const texts = cells.map((c) => c.text)
    if (needed > 0 && namedColumns(texts, columns) >= needed) {
      bounds = cells.slice(1).map((c, i) => Math.max(((cells[i]?.x1 ?? c.x0) + c.x0) / 2, c.x0 - line.size))
      flush()
      rows.push(texts)
      previous = null
      continue
    }
    if (!bounds) { rows.push(texts); continue }
    const edges = bounds
    const columnAt = (x: number) => edges.filter((b) => x >= b).length
    const crosses = line.items.some((it) => {
      const next = edges[columnAt(it.x)]
      return next !== undefined && it.x + it.width > next + 1.5 * it.size
    })
    if (crosses) {
      flush()
      rows.push([joinPieces(line.items)])
      previous = null
      continue
    }
    const pieces: PdfItem[][] = Array.from({ length: edges.length + 1 }, () => [])
    for (const it of line.items) pieces[columnAt(it.x)]?.push(it)
    const aligned = pieces.map(joinPieces)
    const filled = aligned.filter(Boolean).length
    // Close below: the next line of the same cell, or the top of the next page when a row runs over it.
    const close = (above: { page: number; y: number } | null) =>
      !!above && ((above.page === line.page && above.y - line.y <= 1.8 * line.size) || (above.page === line.page - 1 && firstOnPage))
    if (close(previous) && previous && (!aligned[0] || filled * 2 < previous.filled)) {
      merge(previous.cells, aligned, true)
      previous.y = line.y
      continue
    }
    if (aligned[0] && pending && close(pending)) {
      merge(aligned, pending.cells, false)
      pending = null
    }
    flush()
    if (!aligned[0] && filled >= 2) {
      pending = { cells: aligned, page: line.page, y: line.y }
      previous = null
      continue
    }
    rows.push(aligned)
    previous = filled >= 2 ? { cells: aligned, page: line.page, y: line.y, filled } : null
  }
  flush()
  return [rows]
}

/** A table's "TOTAL" or "Grand total" line. */
const isTotal = (cells: string[]) => /^(grand\s+)?totals?\b/i.test(cells.find(Boolean) ?? '')

/**
 * The rows of a document's tables, as the same tab-separated text a paste gives, under one
 * heading row of our column labels. A row counts as a heading when it names as many of our
 * columns as the best heading row in the document does (two are enough); each heading row
 * sets which column is which for the rows below it, so tables can order their columns
 * differently. Rows with fewer than two filled cells are titles or gaps, and are left out,
 * as are total lines.
 */
export function documentText(tables: string[][][], columns: ImportColumn[]): { text: string; rows: number; tables: number; leftOut: string[] } {
  const best = Math.max(0, ...tables.flat().map((r) => namedColumns(r, columns)))
  const needed = Math.min(2, best)
  const used = new Set<string>()
  const leftOut = new Set<string>()
  const records: Record<string, string>[] = []
  let tablesUsed = 0
  let mapping: (ImportColumn | undefined)[] | null = null
  if (needed > 0) {
    for (const table of tables) {
      let fromThis = false
      for (const cells of table) {
        if (namedColumns(cells, columns) >= needed) {
          mapping = cells.map((c) => columnFor(c, columns))
          cells.forEach((c, i) => { if (c && !mapping?.[i]) leftOut.add(c) })
          continue
        }
        if (!mapping || cells.filter(Boolean).length < 2 || isTotal(cells)) continue
        const record: Record<string, string> = {}
        mapping.forEach((column, i) => {
          const value = cells[i]
          if (column && value) { record[column.key] = value; used.add(column.key) }
        })
        if (Object.keys(record).length) { records.push(record); fromThis = true }
      }
      if (fromThis) tablesUsed++
    }
  }
  const shown = columns.filter((c) => used.has(c.key))
  const text = records.length
    ? [shown.map((c) => c.label), ...records.map((r) => shown.map((c) => r[c.key] ?? ''))].map((r) => r.join('\t')).join('\n')
    : ''
  return { text, rows: records.length, tables: tablesUsed, leftOut: [...leftOut] }
}
