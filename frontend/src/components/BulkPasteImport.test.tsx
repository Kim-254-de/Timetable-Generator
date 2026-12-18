import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { BulkPaste, type BulkColumn } from './BulkPaste'
import { zipFile } from '@/test/zipFile'
import { ImportError } from '@/lib/documentTables'

// The PDF reader itself needs a browser worker; here it hands back the pieces of text a PDF would.
const piece = (x: number, y: number, text: string) => ({ page: 1, x, y, width: text.length * 5, size: 10, text })
const pdfItems = vi.hoisted(() => vi.fn())
vi.mock('@/lib/readPdf', () => ({ pdfItems }))
pdfItems.mockImplementation(async () => [
  piece(120, 700, 'Course code'), piece(186, 700, 'Course Title'), piece(120, 680, 'COSC 102'), piece(182, 680, 'Discrete Structures'),
])

const columns: BulkColumn[] = [
  { key: 'unit_code', label: 'Unit code', example: 'COSC 103', required: true, aliases: ['Course code'] },
  { key: 'unit_title', label: 'Unit title', example: 'Introduction to ICT Skills', required: true, aliases: ['Course title'] },
  { key: 'department', label: 'Department', example: 'Computer Science', required: true },
]

const allocation = `<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl>
  <w:tr><w:tc><w:p><w:r><w:t>YEAR 1 SEMESTER 2 – (80 Students)</w:t></w:r></w:p></w:tc></w:tr>
  <w:tr><w:tc><w:p><w:r><w:t>Course code</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Course Title</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>PHONE NO.</w:t></w:r></w:p></w:tc></w:tr>
  <w:tr><w:tc><w:p><w:r><w:t>COSC 102</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Discrete Structures</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>0720 000000</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl></w:body></w:document>`

const dialog = () => render(<BulkPaste title="Paste units" columns={columns} templateName="units.csv" submit={vi.fn()} onClose={vi.fn()} />)
const pick = (file: File) => fireEvent.change(screen.getByLabelText(/Import document/), { target: { files: [file] } })

describe('importing a document', () => {
  it('offers one button for every kind of file', () => {
    dialog()
    const input = screen.getByLabelText(/Import document/)
    expect(input).toHaveAttribute('accept', expect.stringContaining('.docx'))
    expect(input).toHaveAttribute('accept', expect.stringContaining('.csv'))
    expect(input).toHaveAttribute('accept', expect.stringContaining('.xlsx'))
  })

  it('reads the tables of a Word document, and says which column is still needed', async () => {
    dialog()
    pick(await zipFile({ 'word/document.xml': allocation }))
    expect(await screen.findByText(/Read 1 row from 1 table\. Columns we don't use were left out: PHONE NO\./)).toBeInTheDocument()
    expect(screen.getByLabelText('Pasted rows')).toHaveValue('Unit code\tUnit title\nCOSC 102\tDiscrete Structures')
    expect(screen.getByRole('alert')).toHaveTextContent('No row has Department. Add that column before saving.')
    expect(screen.getByRole('button', { name: 'Save 1 rows' })).toBeDisabled()
  })

  it('reads a PDF, and asks for wrapped text to be checked', async () => {
    dialog()
    pick(new File(['%PDF-1.7'], 'allocation.pdf', { type: 'application/pdf' }))
    expect(await screen.findByText(/Read 1 row from the PDF\..*A PDF keeps no table/)).toBeInTheDocument()
    expect(screen.getByLabelText('Pasted rows')).toHaveValue('Unit code\tUnit title\nCOSC 102\tDiscrete Structures')
  })

  it('says why a PDF could not be read', async () => {
    pdfItems.mockRejectedValueOnce(new ImportError('This PDF is locked with a password. Remove the password, or import the Word version instead.'))
    dialog()
    pick(new File(['%PDF-1.7'], 'locked.pdf', { type: 'application/pdf' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This PDF is locked with a password.')
  })

  it('explains an old Word file instead of failing quietly', () => {
    dialog()
    pick(new File(['x'], 'allocation.doc'))
    expect(screen.getByRole('alert')).toHaveTextContent(/old Word file \(\.doc\)/)
  })
})

describe('importing classes', () => {
  const classColumns: BulkColumn[] = [
    { key: 'programme', label: 'Programme', example: 'BSC.COMP SCI', required: true },
    { key: 'year', label: 'Year', example: '1', required: true },
    { key: 'semester', label: 'Semester', example: '1', required: true },
    { key: 'students', label: 'Students', example: '120' },
  ]

  it('reads one class per heading, with its number of students', async () => {
    render(<BulkPaste title="Paste class rows" columns={classColumns} templateName="class-rows.csv" submit={vi.fn()} onClose={vi.fn()} />)
    const document = allocation.replace('<w:body>', '<w:body><w:p><w:r><w:t>BACHELOR OF SCIENCE IN COMPUTER SCIENCE</w:t></w:r></w:p>')
      .replace('<w:t>Course code</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Course Title', '<w:t>Course code</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Course Title')
    pick(await zipFile({ 'word/document.xml': document }))
    expect(await screen.findByText(/Read 1 class from the document's headings\. Programme is the name as written/)).toBeInTheDocument()
    expect(screen.getByLabelText('Pasted rows')).toHaveValue('Programme\tYear\tSemester\tStudents\nBACHELOR OF SCIENCE IN COMPUTER SCIENCE\t1\t2\t80')
  })
})
