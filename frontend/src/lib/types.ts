export type Day = 'MON' | 'TUE' | 'WED' | 'THU' | 'FRI' | 'SAT'
/** The two copies of the teaching timetable: regular classes (Monday-Friday) and evening classes (weekday evenings and Saturday). */
export type Copy = 'regular' | 'evening'
export type RoomType = 'lecture_hall' | 'lab' | 'seminar'
export type View = 'row' | 'room' | 'department'

export interface Me {
  account_id: string
  full_name: string
  email: string
  university_id: string | null
  timetabling_office: boolean
}

export interface SmartttTerm {
  id: string
  academic_year: string
  semester: number
  is_current: boolean
}

export interface Term {
  id: string
  smarttt_term_id: string | null
  academic_year: string
  semester: number
  name: string
  start_date: string | null
  end_date: string | null
  version_label: string
  use_from: string | null
  prepared_by: string
  prepared_by_title: string
  default_session_length: number
  /** Teaching hours (clock hours, end exclusive), set by the Director: regular classes Monday-Friday. */
  day_start: number
  day_end: number
  /** Evening classes (postgraduate, or marked evening by their department): weekday evenings and Saturday. */
  evening_start: number
  evening_end: number
  saturday_start: number
  saturday_end: number
}

export type TermInput = Partial<Omit<Term, 'id' | 'smarttt_term_id'>> & { copy_from_term_id?: string }

/** A lecture hall, lab or seminar room, shared by every term. */
export interface RoomRecord {
  id: string
  code: string
  building: string
  capacity: number
  room_type: RoomType
  active: boolean
  unavailable: number[]
  in_use: number
  /** Seats for exams when set; otherwise capacity x the term's spacing. */
  exam_seats: number | null
  /** What applies: the Director's choice when they made one, else the administrator's. */
  for_exams: boolean
  admin_for_exams: boolean
  exam_override: boolean | null
  health_unit: boolean
  block: string
}

/**
 * A department, read from Smart Attendance (where an administrator creates
 * it with a name and a code). `lecturer_count` is the Generator's own; the
 * code is Attendance's when `code_from_attendance`, else made here.
 */
export interface Department {
  id: number
  code: string
  name: string
  /** True when the code is Attendance's: it can only be changed there. */
  code_from_attendance: boolean
  lecturer_count: number | null
  smarttt_department_id: number | null
  /** False for one entered here before departments came from Attendance. */
  from_attendance: boolean
  /** Active lecturers Attendance has placed in it: a guide for lecturer_count. */
  attendance_lecturer_count: number | null
}

export interface DepartmentList {
  attendance_connected: boolean
  departments: Department[]
}

export interface DepartmentSync extends DepartmentList {
  report: { linked: number; created: number; updated: number; skipped: string[] } | null
}

export interface BulkResult {
  created: number
  updated: number
  errors: { line: number; message: string }[]
  error_count: number
}

export interface Problem {
  code: string
  entity?: string
  message: string
}

export interface SnapshotSummary {
  id: string
  sha256: string
  taken_at: string
  taken_by: string
  counts: Record<string, number>
  source: 'local' | 'smarttt'
  published_version: number | null
  published_sessions: number
  warnings: { code: string; detail: string }[]
}

export interface Readiness {
  ready: boolean
  problems: Problem[]
  problem_count?: number
  snapshot?: SnapshotSummary
}

export interface DraftListItem {
  id: string
  name: string
  status: 'draft' | 'published' | 'superseded'
  created_at: string
  soft_scores: Record<string, number>
  session_count: number
}

export interface PublicationItem {
  version: number
  draft_id: string
  published_by: string
  published_at: string
  changes: { added?: string[]; moved?: string[]; removed?: string[]; unchanged?: number } | null
  sent_to_smarttt: boolean
  not_sent_reason: string | null
  /** Not yet in SMARTTT, the latest version, and SMARTTT has the term: it can be sent now. */
  can_send: boolean
}

export interface TermOverview extends Term {
  readiness: Readiness
  drafts: DraftListItem[]
  publications: PublicationItem[]
}

export interface ClassRow {
  id: string
  label: string
  program_id: number | null
  program_code: string
  department_id: number | null
  study_year: number
  study_semester: number
  sub_class: string
  student_count: number | null
  unavailable: number[]
  /** How its department runs it (Smart Attendance): evening and weekend classes are in the evening copy. */
  mode: string
  /** Entered by its department in Smart Attendance, and edited only there (but its unavailable hours). */
  from_allocator: boolean
}

export interface GroupMember {
  class_row_id: string
  label: string | null
  students: number
}

export interface Group {
  id: string
  label: string
  student_count: number
  members: GroupMember[]
  lecturer_staff_number?: string | null
  lecturer_name?: string
}

export interface Offering {
  id: string
  unit_id: number | null
  unit_code: string
  unit_name: string
  department_id: number
  weekly_hours: number | null
  session_length: number | null
  room_type: RoomType
  source: string
  /** Entered by its department in Smart Attendance, and edited only there. */
  from_allocator: boolean
  class_row_ids: string[]
  class_rows: string[]
  groups: Group[]
}

/** A department's teaching in Smart Attendance: published or not yet, and whether it is imported. */
export interface DepartmentSubmission {
  code: string
  name: string
  published: boolean
  published_at?: string
  published_by?: string | null
  units?: number
  reopened_at?: string | null
  last_published_at?: string | null
  changed_units?: string[]
  imported_at: string | null
  needs_import: boolean
}

export interface DepartmentStatus {
  departments: DepartmentSubmission[]
  published: number
  not_published: number
  needs_import: number
}

export interface ImportChanges { added: string[]; changed: string[]; removed: string[] }

export interface ImportResult {
  departments: string[]
  class_rows: ImportChanges
  units: Record<string, ImportChanges>
  /** Common units: the same unit with the same lecturer in several departments' lists, taught as one class. */
  merged?: { unit: string; lecturer: string; kept_in: string; departments: string[] }[]
  not_published: { code: string; name: string }[]
}

export interface Reason {
  rule: string
  entity?: string
  message: string
}

export interface Run {
  id: string
  term_id: string
  mode: 'full' | 'resolve' | 'repair' | 'exam'
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  base_draft_id: string | null
  weights: Record<string, number>
  time_limit_s: number
  progress: { phase?: string; objective?: number; seconds?: number; status?: string; sessions?: number }
  score: number | null
  soft_scores: Record<string, number>
  solve_seconds: number | null
  failure: { stage: string; count: number; reasons: Reason[] } | null
  draft_id: string | null
  created_by: string
  created_at: string
  finished_at: string | null
}

export interface Violation {
  rule: string
  message: string
  session_keys: string[]
}

export interface DraftSummary {
  id: string
  term_id: string
  name: string
  status: 'draft' | 'published' | 'superseded'
  session_count: number
  pinned: number
  soft_scores: Record<string, number>
  violations: Violation[]
  violation_count: number
  stale: { missing: string[]; extra: string[] }
  publishable: boolean
}

export interface Cell {
  key: string
  unit_code: string
  group: string
  lecturer?: string
  room_id: string
  room: string
  room_type: RoomType | null
  day: Day
  start_time: string
  end_time: string
  start_slot: number
  length: number
  pinned: boolean
  students: number | null
  /** The copy it is in: an older approved version has none (regular). */
  schedule?: Copy
}

export interface Entity {
  id: string
  label: string
  cells: Cell[]
  capacity?: number
  building?: string
}

export interface Grid {
  draft: DraftSummary
  view: View
  /** The copy shown, or null for every class on the whole week. */
  copy: Copy | null
  /** Classes in each copy. */
  copies: Record<Copy, number>
  days: Day[]
  first_hour: number
  hours: number
  /** An approved version, shown exactly as it was approved. */
  as_approved: boolean
  entities: Entity[]
}

export interface Room {
  id: string
  code: string
  name: string
  building: string
  capacity: number
  capacity_confirmed: boolean
  room_type: RoomType
}

export interface ApiErrorBody {
  message: string
  code?: string
  details?: unknown
}

// -- exams ----------------------------------------------------------------------------------

export interface ExamSessionTime { start: string; end: string }

export interface ExamPeriod {
  exam_start: string | null
  exam_end: string | null
  exam_weekdays: number[]
  exam_days_off: string[]
  exam_sessions: ExamSessionTime[]
  exam_spacing: number
  /** The room postgraduate papers sit in first, as typed ("TC 1"); "" for none. */
  exam_postgraduate_room: string
  /** That room as the rooms list has it; null when no such room is open for exams. */
  postgraduate_room: { code: string; building: string; seats: number } | null
  days: string[]
  slots: number
  rooms: number
  exam_seats: number
}

export type ExamCategory = 'postgraduate' | 'common' | 'regular'

export interface ExamPaperItem {
  id: string
  category: ExamCategory
  /** The Director's choice; null when worked out from the codes and class rows. */
  category_override: ExamCategory | null
  /** Uploaded by the Director, not listed by a department. */
  director_paper: boolean
  codes: string
  title: string
  department: string
  examiner: string
  students: number
  rows: { label: string; students: number; odel: boolean; programme: string; year: number; semester: number; stream: string }[]
}

export interface ExamPracticalItem {
  codes: string
  title: string
  department: string
  date: string
  start_time: string
  end_time: string
}

export interface ExamDraftItem { id: string; name: string; status: string; shared_at: string | null; created_at: string }

export interface ExamPublicationItem {
  version: number
  draft_id: string
  published_by: string
  published_at: string
  sent_to_smarttt: boolean
  not_sent_reason: string | null
  /** Not yet in SMARTTT, the latest version, and SMARTTT has the term: it can be sent now. */
  can_send: boolean
}

export interface ExamOverview {
  period: ExamPeriod
  papers: ExamPaperItem[]
  practicals: ExamPracticalItem[]
  drafts: ExamDraftItem[]
  publications: ExamPublicationItem[]
  readiness: { code: string; message: string }[]
}

export interface ExamSeatItem {
  room_id: string
  room: string
  block: string
  row: string
  students: number
  part: number
  parts: number
  odel: boolean
}

export interface ExamGridPaper {
  id: string
  allocator_ref: string
  codes: string
  title: string
  department: string
  examiner: string
  students: number
  day: string | null
  session: number | null
  pinned: boolean
  seating: ExamSeatItem[]
  /** "" is the main invigilator; a room code, that extra room's invigilator. */
  invigilators: Record<string, { staff_number: string | null; name: string }>
  main_room: string | null
  extra_rooms: string[]
  category: ExamCategory
  /** Uploaded by the Director, who names its invigilators. */
  director_paper: boolean
}

export interface ExamVenue { code: string; seats: number; block: string }

export interface ExamRoomSheet {
  day: string
  session: number
  rooms: {
    room: string
    students: number
    papers: {
      codes: string
      title: string
      /** Who invigilates the paper in this room: its main invigilator in the main room, else this room's extra one. */
      invigilator: string | null
      main: boolean
      main_invigilator: string | null
      rows: { row: string; students: number; odel: boolean }[]
    }[]
  }[]
}

export interface ExamDraftSummary {
  id: string
  term_id: string
  name: string
  status: string
  shared_at: string | null
  papers: number
  placed: number
  pinned: number
  soft_scores: Record<string, number>
  violations: { rule: string; message: string; paper_ids: string[] }[]
  publishable: boolean
  /** After a venue change that made room: the papers moved out of the room, and where they went. */
  made_room?: { paper: string; from: string; to: string[] }[]
}

export interface ExamGrid {
  draft: ExamDraftSummary
  as_approved: boolean
  version: number | null
  days: { date: string; label: string }[]
  sessions: ExamSessionTime[]
  papers: ExamGridPaper[]
  practicals: ExamPracticalItem[]
  rooms: ExamRoomSheet[]
  exam_rooms: ExamVenue[]
}

export interface ExamSwitchState {
  status: 'teaching' | 'scheduled' | 'switched' | 'closed'
  label: string
  switch_at: string | null
  switched_at: string | null
  switched_by: string | null
  close_at: string | null
  closed_at: string | null
  closed_by: string | null
  published_version: number | null
  in_smarttt: boolean
  smarttt_reachable: boolean | null
  defaults: { switch_at: string | null; close_at: string | null }
}

export type ExamSwitchAction = 'schedule_switch' | 'cancel_switch' | 'switch_now' | 'schedule_close' | 'cancel_close' | 'close_now'

// -- moderation letters the Director uploads (read by Smart Attendance, as departments' are) --------

export interface ExamLetterEntry {
  line: number
  codes: string[]
  title: string
  section: string
  sitting: 'regular' | 'odel'
  secondListingOf: number | null
  students: number | null
  classRows: { label: string; students: number }[]
  unknownCodes: string[]
  duplicateOf: number | null
  otherDepartments: string[]
  existingPaperId: string | null
  switchesPaperId: string | null
  letterClasses: string[]
}

export interface ExamLetterClass {
  id: string
  heading: string
  name: string
  year: number | null
  semester: number | null
  students: number
  programme: string
}

export interface ExamLetterReview {
  entries: ExamLetterEntry[]
  classes: ExamLetterClass[]
  programmes: { code: string; name: string }[]
  smarttt: { available: boolean; reason: string | null }
  summary: { papers: number; newPapers: number; duplicates: number; unknown: number; noStudents: number; noClasses: number; secondListings: number; toOdel: number }
}

export interface ExamLetterPaper {
  codes: string[]
  title: string
  sitting: 'regular' | 'odel'
  classes?: { programme: string; year: number; semester: number; students: number }[]
  replacesPaperId?: string
}
