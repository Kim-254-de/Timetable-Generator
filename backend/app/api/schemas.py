from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

HHMM = r"^([01]\d|2[0-3]):00$"
Day = Literal["MON", "TUE", "WED", "THU", "FRI", "SAT"]


# A clock hour of the teaching grid (07:00-22:00, see app.solver.model).
TeachingHour = Annotated[int, Field(ge=7, le=22)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginBody(_Strict):
    identifier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class NameBody(_Strict):
    full_name: Annotated[str, StringConstraints(max_length=200)]


class PasswordBody(_Strict):
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    new_password: Annotated[str, StringConstraints(max_length=1024)]


Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
RoomType = Literal["lecture_hall", "lab", "seminar"]
Slots = Annotated[list[Annotated[int, Field(ge=0, le=89)]], Field(max_length=90)]  # see app.solver.model
AcademicYear = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{4}/\d{4}$")]


class OpenTermBody(_Strict):
    """Either open a SMARTTT term (`smarttt_term_id`) or create one here (`academic_year` + `semester`)."""

    smarttt_term_id: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    academic_year: AcademicYear | None = None
    semester: Annotated[int, Field(ge=1, le=3)] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    start_date: date | None = None
    end_date: date | None = None
    version_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    use_from: date | None = None
    prepared_by: Text | None = None
    prepared_by_title: Text | None = None
    default_session_length: Annotated[int, Field(ge=1, le=6)] | None = None
    # Teaching hours (clock hours, the end exclusive): regular classes Monday-Friday, evening
    # classes on weekday evenings and Saturday. Each start must be before its end.
    day_start: TeachingHour | None = None
    day_end: TeachingHour | None = None
    evening_start: TeachingHour | None = None
    evening_end: TeachingHour | None = None
    saturday_start: TeachingHour | None = None
    saturday_end: TeachingHour | None = None
    copy_from_term_id: uuid.UUID | None = None


class TermPatch(_Strict):
    academic_year: AcademicYear | None = None
    semester: Annotated[int, Field(ge=1, le=3)] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    start_date: date | None = None
    end_date: date | None = None
    version_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    use_from: date | None = None
    prepared_by: Text | None = None
    prepared_by_title: Text | None = None
    default_session_length: Annotated[int, Field(ge=1, le=6)] | None = None
    # Teaching hours (clock hours, the end exclusive): regular classes Monday-Friday, evening
    # classes on weekday evenings and Saturday. Each start must be before its end.
    day_start: TeachingHour | None = None
    day_end: TeachingHour | None = None
    evening_start: TeachingHour | None = None
    evening_end: TeachingHour | None = None
    saturday_start: TeachingHour | None = None
    saturday_end: TeachingHour | None = None


class RoomBody(_Strict):
    code: Code
    building: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    capacity: Annotated[int, Field(ge=1, le=5000)]
    room_type: RoomType = "lecture_hall"
    active: bool = True
    unavailable: Slots = []
    exam_seats: Annotated[int, Field(ge=0, le=5000)] | None = None
    # The Director's choice: yes or no overrules the administrator; empty (null) follows them.
    for_exams: bool | None = None


class RoomPatch(_Strict):
    code: Code | None = None
    building: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    capacity: Annotated[int, Field(ge=1, le=5000)] | None = None
    room_type: RoomType | None = None
    active: bool | None = None
    unavailable: Slots | None = None
    # Only for a room that can't be used at the term's spacing (fixed benches); 0 or empty: capacity x spacing.
    exam_seats: Annotated[int, Field(ge=0, le=5000)] | None = None
    for_exams: bool | None = None


# A department typed by name or code; a name not yet in the Departments list is added to it.
DepartmentText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class DepartmentPatch(_Strict):
    """
    The Generator's own fields; a department's name, and its code when it has
    one there, come from Smart Attendance.
    """

    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None = None
    lecturer_count: Annotated[int, Field(ge=0, le=2000)] | None = None  # 0 clears the count


class ClassRowBody(_Strict):
    program_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    study_year: Annotated[int, Field(ge=1, le=7)]
    study_semester: Annotated[int, Field(ge=1, le=3)]
    sub_class: Annotated[str, StringConstraints(strip_whitespace=True, max_length=10)] = ""
    department_id: int | None = None
    department: DepartmentText | None = None
    student_count: Annotated[int, Field(ge=0, le=5000)] | None = None
    unavailable: Slots = []


class ClassRowPatch(_Strict):
    program_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] | None = None
    study_year: Annotated[int, Field(ge=1, le=7)] | None = None
    study_semester: Annotated[int, Field(ge=1, le=3)] | None = None
    sub_class: Annotated[str, StringConstraints(strip_whitespace=True, max_length=10)] | None = None
    department_id: int | None = None
    department: DepartmentText | None = None
    student_count: Annotated[int, Field(ge=0, le=5000)] | None = None
    unavailable: Slots | None = None


class OfferingBody(_Strict):
    unit_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)]
    unit_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    department_id: int | None = None  # this or `department` is required
    department: DepartmentText | None = None
    weekly_hours: Annotated[int, Field(ge=1, le=20)] | None = None
    session_length: Annotated[int, Field(ge=1, le=6)] | None = None
    room_type: RoomType = "lecture_hall"
    class_row_ids: Annotated[list[uuid.UUID], Field(max_length=200)] = []


class OfferingPatch(_Strict):
    unit_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)] | None = None
    unit_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None = None
    department_id: int | None = None
    department: DepartmentText | None = None
    weekly_hours: Annotated[int, Field(ge=1, le=20)] | None = None
    session_length: Annotated[int, Field(ge=1, le=6)] | None = None
    room_type: RoomType | None = None
    class_row_ids: Annotated[list[uuid.UUID], Field(max_length=200)] | None = None


class BulkBody(_Strict):
    """Rows pasted from Excel or read from a CSV, already split into fields by the browser."""

    rows: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=3000)]


class CopyTermBody(_Strict):
    source_term_id: uuid.UUID


class GroupMember(_Strict):
    class_row_id: uuid.UUID
    students: Annotated[int, Field(ge=0, le=5000)]


class GroupBody(_Strict):
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]
    members: Annotated[list[GroupMember], Field(min_length=1, max_length=100)]


class ProposeBody(_Strict):
    replace: bool = False


class RunBody(_Strict):
    term_id: uuid.UUID
    mode: Literal["full", "repair"] = "full"
    weights: dict[str, Annotated[int, Field(ge=0, le=100_000)]] | None = None
    time_limit_s: Annotated[int, Field(ge=10, le=3600)] | None = None
    base_draft_id: uuid.UUID | None = None


class ResolveBody(_Strict):
    weights: dict[str, Annotated[int, Field(ge=0, le=100_000)]] | None = None
    time_limit_s: Annotated[int, Field(ge=10, le=3600)] | None = None
    # Keep every class of the published timetable where it is (a late department was imported).
    keep_published: bool = False


class MoveBody(_Strict):
    day: Day | None = None
    start_time: Annotated[str, StringConstraints(pattern=HHMM)] | None = None
    room_id: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    pinned: bool | None = None


class PublishBody(_Strict):
    replace_unpublished: bool = False


# -- exams ----------------------------------------------------------------------------------


class ExamSession(_Strict):
    start: Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
    end: Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class ExamPeriodBody(_Strict):
    exam_start: date | None = None
    exam_end: date | None = None
    exam_weekdays: Annotated[list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1, max_length=7)] | None = None
    exam_days_off: Annotated[list[date], Field(max_length=60)] | None = None
    exam_sessions: Annotated[list[ExamSession], Field(min_length=1, max_length=6)] | None = None
    # Exam seats as a share of each room's teaching capacity.
    exam_spacing: Annotated[float, Field(ge=0.3, le=1.0)] | None = None
    # The postgraduate papers' room ("TC 1"); "" leaves them to any room.
    exam_postgraduate_room: Annotated[str, StringConstraints(strip_whitespace=True, max_length=30)] | None = None


class PaperRowBody(_Strict):
    programme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    year: Annotated[int, Field(ge=1, le=10)]
    semester: Annotated[int, Field(ge=1, le=3)]
    stream: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""
    students: Annotated[int, Field(ge=0, le=5000)]


class PaperRowsBody(_Strict):
    rows: Annotated[list[PaperRowBody], Field(max_length=200)]


class PaperIdsBody(_Strict):
    paper_ids: Annotated[list[Annotated[str, StringConstraints(max_length=64)]], Field(min_length=1, max_length=1500)]


class InvigilatorName(_Strict):
    staff_number: Annotated[str, StringConstraints(max_length=64)] = ""
    name: Annotated[str, StringConstraints(max_length=255)] = ""


class PaperInvigilatorsBody(_Strict):
    invigilators: dict[str, InvigilatorName]


class ExamVenueBody(_Strict):
    from_room: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    to_room: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    # The room is full: move the other papers' students out of it to free seats in the session.
    make_room: bool = False


class PaperCategoryBody(_Strict):
    # postgraduate | common | regular; null: work it out from the codes and class rows.
    category: str | None = None


class ExamRunBody(_Strict):
    term_id: uuid.UUID
    time_limit_s: Annotated[int, Field(ge=10, le=3600)] | None = None
    weights: dict[str, Annotated[int, Field(ge=0, le=100_000)]] | None = None


class ExamResolveBody(_Strict):
    time_limit_s: Annotated[int, Field(ge=10, le=3600)] | None = None


class ExamMoveBody(_Strict):
    day: date
    session: Annotated[int, Field(ge=0, le=5)]
    pinned: bool = True


class ExamSwitchBody(_Strict):
    """
    schedule_switch / schedule_close take `at` (default: the first exam day at
    00:00 / the day after the last); the others act now or cancel.
    """

    action: Literal["schedule_switch", "cancel_switch", "switch_now", "schedule_close", "cancel_close", "close_now"]
    at: datetime | None = None


class LetterClassBody(_Strict):
    programme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    year: Annotated[int, Field(ge=1, le=10)]
    semester: Annotated[int, Field(ge=1, le=3)]
    students: Annotated[int, Field(ge=1, le=5000)]


class LetterPaperBody(BaseModel):
    """One reviewed line of a moderation letter, in Smart Attendance's names (it checks them again)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    codes: Annotated[
        list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=30)]],
        Field(min_length=1, max_length=6),
    ]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    sitting: Literal["regular", "odel"]
    classes: Annotated[list[LetterClassBody], Field(max_length=50)] | None = None
    replaces_paper_id: Annotated[str | None, Field(alias="replacesPaperId")] = None


class ExamLetterBody(_Strict):
    department_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    papers: Annotated[list[LetterPaperBody], Field(min_length=1, max_length=1500)]
