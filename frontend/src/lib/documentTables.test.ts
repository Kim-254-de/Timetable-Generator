import { classesText, columnFor, documentClasses, documentText, importKind, pdfTables, readDocumentTables, takesClasses, type PdfItem } from './documentTables'
import { zipFile } from '@/test/zipFile'

const W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
const cell = (text: string, span = 1) =>
  `<w:tc>${span > 1 ? `<w:tcPr><w:gridSpan w:val="${span}"/></w:tcPr>` : ''}<w:p><w:r><w:t>${text}</w:t></w:r></w:p></w:tc>`
const row = (...cells: string[]) => `<w:tr>${cells.join('')}</w:tr>`
const wordXml = (...tables: string[][]) =>
  `<?xml version="1.0"?><w:document ${W}><w:body><w:p><w:r><w:t>COURSE ALLOCATION</w:t></w:r></w:p>${tables.map((t) => `<w:tbl>${t.join('')}</w:tbl>`).join('')}</w:body></w:document>`

const columns = [
  { key: 'unit_code', label: 'Unit code', aliases: ['Course code'] },
  { key: 'unit_title', label: 'Unit title', aliases: ['Course title'] },
  { key: 'lecturer', label: 'Lecturer' },
]

describe('reading a Word document', () => {
  const allocation = wordXml(
    [
      row(cell('YEAR 1 SEMESTER 2 – (80 Students)', 4)),
      row(cell('Course code'), cell('Course Title'), cell('LECTURER'), cell('PHONE NO.')),
      row(cell('COSC 102'), cell('Discrete Structures'), cell('Muriithi Njoroge (FT)'), cell('0720 000000')),
      row(cell('TOTAL'), cell(''), cell(''), cell('')),
    ],
    [
      row(cell('YEAR 2 SEMESTER 1', 4)),
      row(cell('Course code'), cell('Course Title'), cell('LECTURER'), cell('PHONE NO.')),
      row(cell('COSC 201'), cell('Data Structures &amp; Algorithms'), cell('Purity Karega (FT)'), cell('0708 000000')),
    ],
  )

  it('reads every table, deflated or stored, and keeps only rows under our headings', async () => {
    for (const deflate of [true, false]) {
      const file = await zipFile({ 'word/document.xml': allocation, '[Content_Types].xml': '<Types/>' }, deflate)
      const tables = await readDocumentTables(file, 'docx', columns)
      // The title paragraph, then the two tables.
      expect(tables).toHaveLength(3)
      expect(tables[0]).toEqual([['COURSE ALLOCATION']])
      expect(tables[1]?.[0]).toEqual(['YEAR 1 SEMESTER 2 – (80 Students)', '', '', ''])
      const found = documentText(tables, columns)
      expect(found).toEqual({
        text: 'Unit code\tUnit title\tLecturer\nCOSC 102\tDiscrete Structures\tMuriithi Njoroge (FT)\nCOSC 201\tData Structures & Algorithms\tPurity Karega (FT)',
        rows: 2,
        tables: 2,
        leftOut: ['PHONE NO.'],
      })
    }
  })

  it('finds nothing in a document with no matching headings', () => {
    expect(documentText([[['Name', 'Phone'], ['A', '1']]], columns).rows).toBe(0)
  })

  it('reads the columns of each table by its own heading row', () => {
    const found = documentText([
      [['Course code', 'Lecturer'], ['COSC 102', 'A']],
      [['Lecturer', 'Course code'], ['B', 'COSC 201']],
    ], columns)
    expect(found.text).toBe('Unit code\tLecturer\nCOSC 102\tA\nCOSC 201\tB')
  })

  it('says plainly when the file is not a document', async () => {
    await expect(readDocumentTables(new Blob(['not a zip']), 'docx', columns)).rejects.toThrow(/could not be read/)
  })
})

it('reads a LibreOffice document', async () => {
  const content = `<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
    <office:body><office:text><table:table>
      <table:table-header-rows><table:table-row><table:table-cell><text:p>Course code</text:p></table:table-cell><table:table-cell><text:p>Lecturer</text:p></table:table-cell></table:table-row></table:table-header-rows>
      <table:table-row><table:table-cell><text:p>COSC 102</text:p></table:table-cell><table:table-cell><text:p>A</text:p></table:table-cell><table:table-cell table:number-columns-repeated="1000"/></table:table-row>
    </table:table></office:text></office:body></office:document-content>`
  const tables = await readDocumentTables(await zipFile({ 'content.xml': content }), 'odt', columns)
  expect(tables).toEqual([[['Course code', 'Lecturer'], ['COSC 102', 'A', '']]])
})

describe('the file picked', () => {
  it.each([
    ['units.xlsx', 'spreadsheet'], ['units.csv', 'text'], ['ALLOCATION V1.DOCX', 'docx'], ['units.odt', 'odt'], ['allocation.pdf', 'pdf'],
  ])('reads %s as %s', (name, kind) => {
    expect(importKind({ name, type: '' })).toEqual({ kind })
  })

  it.each([['old.xls', /Excel Workbook/], ['old.doc', /Word Document/], ['photo.png', /can't be imported/]])(
    'explains why %s cannot be read', (name, message) => {
      const how = importKind({ name, type: '' })
      expect('message' in how && how.message).toMatch(message)
    })
})

it('matches headings by key, label or alias', () => {
  expect(columnFor('COURSE  CODE', columns)?.key).toBe('unit_code')
  expect(columnFor('unit_title', columns)?.key).toBe('unit_title')
  expect(columnFor('Phone', columns)).toBeUndefined()
})

describe('reading a PDF', () => {
  // Pieces of text as a PDF holds them: x from the left, y up from the bottom, 10 pt letters.
  let page = 1
  const at = (x: number, y: number, text: string, width = text.length * 5): PdfItem => ({ page, x, y, width, size: 10, text })
  const heading = (y: number) => [at(120, y, 'Course code'), at(186, y, 'Course Title'), at(342, y, 'L'), at(435, y, 'LECTURER'), at(516, y, 'PHONE NO.')]
  const footer = () => at(88, 49, 'TUN is ISO 9001:2015 Certified')

  const items = (() => {
    page = 1
    const first = [
      at(120, 760, 'JAN-APR 2027 COURSE ALLOCATION', 290),
      at(120, 416, 'YEAR 1 SEMESTER 2 – (80 Students) – Samuel 0794 000000', 300),
      ...heading(399),
      // a row whose title and lecturer wrap onto a second line
      at(120, 386, 'DIIT 0281'), at(182, 386, 'Research Methods in Information', 135), at(430, 386, 'Luke'), at(458, 386, 'Mwema'), at(510, 386, '0798 000000'),
      at(182, 374, 'Technology'), at(430, 374, '(FT)'),
      // a row whose lecturer runs over the page break
      at(120, 70, 'DIIT 0283'), at(182, 70, 'Object-', 35), at(430, 70, 'Luke Mwema'),
      footer(),
    ]
    page = 2
    const second = [
      at(120, 760, 'JAN-APR 2027 COURSE ALLOCATION', 290),
      at(182, 732, 'Oriented'), at(430, 732, '(FT)'),
      // a code centred lower in its row than the lecturer's first line
      at(430, 718, 'Dr. Joseph'), at(337, 718, '30'),
      at(120, 712, 'COSC 802'), at(182, 712, 'Computer use in education', 120), at(430, 706, 'Kithinji (PT)'),
      at(120, 690, 'TOTAL'), at(337, 690, '60'),
      footer(),
    ]
    return [...first, ...second]
  })()

  it('rebuilds the rows under the heading, joining wrapped text and leaving out titles and footers', () => {
    const found = documentText(pdfTables(items, columns), columns)
    expect(found.text.split('\n')).toEqual([
      'Unit code\tUnit title\tLecturer',
      'DIIT 0281\tResearch Methods in Information Technology\tLuke Mwema (FT)',
      'DIIT 0283\tObject-Oriented\tLuke Mwema (FT)',
      'COSC 802\tComputer use in education\tDr. Joseph Kithinji (PT)',
    ])
    expect(found.leftOut).toEqual(['L', 'PHONE NO.'])
  })

  it('finds nothing when no line names our columns', () => {
    expect(documentText(pdfTables([at(120, 700, 'Name'), at(300, 700, 'Phone')], columns), columns).rows).toBe(0)
  })
})

describe('classes from the headings', () => {
  const heading = (text: string) => [[text]]
  const unitRow = [['Course code', 'Course Title'], ['COSC 102', 'Discrete Structures']]

  it('reads the programme, year, semester and number of students', () => {
    const classes = documentClasses([
      heading('BACHELOR OF SCIENCE IN COMPUTER SCIENCE'),
      [['YEAR 1 SEMESTER 2- (80 Students) - Samuel 0794238715/ Grace 0715531494', ''], ...unitRow],
      [['YEAR 3 SEMESTER 1 –Kyalo 0795327617 Students'], ['Group A: Becky 0794261302 (164-STUDENTS)']],
      heading('1.DEPARTMENT OF BASIC SCIENCE'),
      [['BACHELOR OF SCIENCE IN ACTUARIAL SCIENCE YEAR 1 SEMESTER 2 GSS SEP 2026 INTAKE (20 STUDENTS) class rep 0786017970']],
      [['MASTER OF ARTS IN (ENGLISH LANGUAGES AND LINGUISTICS) Y1S2 8 students']],
      [['BACHELOR OF EDUCATION(ARTS): Y1S2 N=2000 INTAKE: SEP 2025 C:']],
      [['CERTIFICATE IN ANIMAL HEALTH AND PRODUCTION Y2S2 MAY 2023 INTAKE – (3 STUDENTS) ALFRED 0743926984']],
      // the same class again, further down
      [['BACHELOR OF SCIENCE IN COMPUTER SCIENCE YEAR 1 SEMESTER 2 (79 students)']],
    ])
    expect(classes).toEqual([
      { programme: 'BACHELOR OF SCIENCE IN COMPUTER SCIENCE', year: 1, semester: 2, students: 80 },
      // a phone number is never the number of students
      { programme: 'BACHELOR OF SCIENCE IN COMPUTER SCIENCE', year: 3, semester: 1, students: null },
      { programme: 'BACHELOR OF SCIENCE IN ACTUARIAL SCIENCE', year: 1, semester: 2, students: 20 },
      { programme: 'MASTER OF ARTS IN (ENGLISH LANGUAGES AND LINGUISTICS)', year: 1, semester: 2, students: 8 },
      { programme: 'BACHELOR OF EDUCATION(ARTS)', year: 1, semester: 2, students: 2000 },
      { programme: 'CERTIFICATE IN ANIMAL HEALTH AND PRODUCTION', year: 2, semester: 2, students: 3 },
    ])
  })

  it('finds the number on the next line when a heading wraps', () => {
    expect(documentClasses([[['BACHELOR OF COMMERCE Y1S2 (75'], ['STUDENTS) class rep 0700000000']]])).toEqual([
      { programme: 'BACHELOR OF COMMERCE', year: 1, semester: 2, students: 75 },
    ])
  })

  it('writes them under the dialog\'s columns', () => {
    const columns = [
      { key: 'programme', label: 'Programme' }, { key: 'year', label: 'Year' }, { key: 'semester', label: 'Semester' },
      { key: 'sub_class', label: 'Sub class' }, { key: 'students', label: 'Students' },
    ]
    expect(takesClasses(columns)).toBe(true)
    expect(takesClasses([{ key: 'unit_code', label: 'Unit code' }])).toBe(false)
    expect(classesText([{ programme: 'BACHELOR OF COMMERCE', year: 1, semester: 2, students: null }], columns))
      .toBe('Programme\tYear\tSemester\tStudents\nBACHELOR OF COMMERCE\t1\t2\t')
  })
})
