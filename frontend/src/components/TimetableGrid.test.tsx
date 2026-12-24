import { fireEvent, render, screen } from '@testing-library/react'
import { TimetableGrid } from './TimetableGrid'
import { DAYS, hh, slotDay, slotHour } from '@/lib/format'
import type { Cell, Entity } from '@/lib/types'

const cell = (key: string, start_slot: number, extra: Partial<Cell> = {}): Cell => ({
  key, unit_code: key.split('-')[0], group: '', room_id: 'r1', room: 'STB 1', room_type: 'lecture_hall', day: slotDay(start_slot)!,
  start_time: hh(slotHour(start_slot)), end_time: hh(slotHour(start_slot) + 2), start_slot, length: 2, pinned: false,
  students: 50, ...extra,
})
const week = { days: DAYS.slice(0, 5), firstHour: 7, hours: 12 }

const entities: Entity[] = [{
  id: 'row', label: 'BSC.COMP SCI Y1S1',
  cells: [cell('COSC103-GRA-1', 1, { group: 'GR A' }), cell('COSC110-MAIN-1', 1), cell('MATH101-MAIN-1', 20, { pinned: true })],
}]

describe('TimetableGrid', () => {
  it('lays sessions out across their hours and stacks parallel ones', () => {
    render(<TimetableGrid {...week} entities={entities} view="row" editable highlight={new Set()} onMove={() => {}} onSelect={() => {}} />)
    const first = screen.getByTitle(/COSC103 GR A STB 1/)
    expect(first).toHaveStyle({ gridColumn: '3 / span 2' })
    // Two classes at the same hour: two lines for the one class row.
    expect(screen.getAllByRole('rowheader')).toHaveLength(2)
    expect(screen.getByLabelText('pinned')).toBeInTheDocument()
  })

  it('reports a drop as a move to that hour', () => {
    const onMove = vi.fn()
    render(<TimetableGrid {...week} entities={entities} view="row" editable onMove={onMove} onSelect={() => {}} />)
    const target = screen.getAllByLabelText('BSC.COMP SCI Y1S1 TUE 10:00')[0]
    const data = { getData: () => 'MATH101-MAIN-1', setData: () => {}, effectAllowed: 'move' }
    fireEvent.drop(target, { dataTransfer: data })
    expect(onMove).toHaveBeenCalledWith('MATH101-MAIN-1', 18) // TUE 10:00 on the Monday-Saturday x 07:00-22:00 grid
  })

  it('is read-only for published drafts', () => {
    render(<TimetableGrid {...week} entities={entities} view="row" editable={false} onMove={() => {}} onSelect={() => {}} />)
    expect(screen.getByTitle(/COSC103 GR A/)).toHaveAttribute('draggable', 'false')
  })

  it("shows the evening copy's days and hours, Saturday included", () => {
    const saturday = cell('MBAD861-MAIN-1', 5 * 15 + 2) // SAT 09:00
    const evening = cell('COSC801-MAIN-1', 2 * 15 + 11) // WED 18:00
    render(<TimetableGrid entities={[{ id: 'pg', label: 'MBA Y1S1', cells: [saturday, evening] }]} days={DAYS} firstHour={8}
      hours={13} view="row" editable onMove={() => {}} onSelect={() => {}} />)
    expect(screen.getByText('Saturday')).toBeInTheDocument()
    expect(screen.getByTitle(/MBAD861/)).toHaveStyle({ gridColumn: `${5 * 13 + 1 + 2} / span 2` })
    expect(screen.getByTitle(/COSC801/)).toHaveStyle({ gridColumn: `${2 * 13 + 10 + 2} / span 2` })
  })
})
