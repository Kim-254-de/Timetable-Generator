# Timetable Generator

Tharaka University's teaching-timetable generator, run by the Directorate of
Examinations and Timetabling. It decides when and where every class meets
(group splits, room, day, time) with a constraint solver (OR-Tools CP-SAT),
lets the Director review and adjust the result, approves it, and provides the
timetable as **PDF, Word and Excel** downloads.

**Departments enter their teaching first**, on the Teaching page of Smart
Attendance's department portal: their courses (class rows), units, group
splits and each group's lecturer, which they publish to the Director. The
Director **imports** what is published (Attendance's
`/api/v1/integrations/generator/terms/{id}/submissions`, with
`ATTENDANCE_BASE_URL` and `ATTENDANCE_API_KEY`), adds the lecture halls,
generates and publishes; SMARTTT receives the timetable with the lecturers in
it, in one publish. Imported class rows, units and groups are read-only here
(their department edits them in Attendance); a class row's unavailable hours, the rooms and
the term settings stay the Director's. Rows can still be entered here for
units no department enters.

SMARTTT is optional: its data can be imported to pre-fill the same screens,
and an approved timetable is sent to it (over SMARTTT's
`/api/v1/integrations/generator/` endpoints, `X-API-Key`) when it is connected.
Attendance's Teaching page reads each term and, once published, each class's
day, time and room (`/api/integrations/attendance/terms[/{id}/times]`) with the
same shared key (`ATTENDANCE_API_KEY` here = `GENERATOR_API_KEY` there).
(This used to be a separate app, the Timetable Allocator, which is retired.)
See `SYSTEM_HANDOFF.md` for the whole platform.

## Workflow

1. **Create a term** (academic year, semester 1–3, the name and version line
   printed on the timetable), optionally copying a previous term's class rows,
   units and groups.
2. **Enter the data**, one at a time or with **Paste from Excel** (a template
   is downloadable on each screen):
   - **Lecture halls**: code, building, capacity, type (lecture hall, lab,
     seminar room), available or closed, blocked hours. Shared by every term.
     **Bring in from SMARTTT** takes the rooms and capacities the admin
     uploaded there (by code), and importing exam papers does it first;
     exam seats, "for exams" and blocked hours set here stay.
   - **Departments**: code, name, school, number of lecturers (caps how many of
     its classes run at once). Shared by every term.
   - **Class rows**: programme, year, study semester, sub class, department,
     optional student count, unavailable hours. Teaching room assignment does
     not use student counts.
   - **Units**: code, title, owning department, hours per week, class length,
     room type, and the class rows that take it. A new unit starts as one whole
     class.
   (Or, for a SMARTTT term, **import** rooms, departments, class rows and units
   from a SMARTTT snapshot; anything already entered is kept.)
   **Departments** tab: **Import published departments** brings in what
   departments published in Smart Attendance (class rows, units, groups with
   lecturers); importing again updates in place and lists what changed. The
   tab shows which departments have and haven't published; you can generate
   without the missing ones.
3. **Propose groups** (units entered here only): each unit starts as one group
   containing all its class rows, regardless of student counts or room capacity.
   The Director can split it manually; departments' published groupings are kept.
   Units shared by more class rows are prioritized for larger rooms.
4. **Run** the solver in the background (a time limit, default 10 minutes).
   Each successful run is a new draft; failures say which rule and which class
   row, room type/availability or department made it impossible.
5. **Review** the draft as grids per class row, room or department, with the
   soft-constraint scores. **Drag a class** to another hour, or change its room;
   every move is checked against the hard rules and refused with the reason if
   it breaks one. Moved classes are pinned. **Re-solve** around the pins.
   A department imported **after** publishing: copy the published draft, tick
   **Keep the published classes** and re-solve; its classes are added and no
   published class moves.
6. **Approve and publish**: the draft becomes the term's next numbered version.
   It is sent to SMARTTT as the term's master timetable (SMARTTT's
   `POST /api/v1/integrations/generator/publish/`, replacing the PDF upload):
   students see room and time, lecturer allocations are re-applied, and Smart
   Attendance is told which classes moved. A version updates SMARTTT's slots
   in place, so allocated lecturers stay. A term entered here is created in
   SMARTTT from its year, semester and dates, then linked. When SMARTTT can't
   be reached (or the term has no dates yet) the version is marked "not yet in
   SMARTTT", still counts as approved for downloads and the departments' pages, and can
   be sent later. Each session carries its lecturer (`lecturer_staff_number`,
   `lecturer_name`), and departments see each class's day, time and room on
   their Teaching page. SMARTTT refusing it (a room clash, a department it doesn't
   have yet, someone else published first) is reported and nothing is approved.
7. **Download** any draft or version as **PDF**, **Word (.docx)** or
   **Excel (.xlsx)**, by class row, lecture hall or department, in the
   Directorate's layout (header, Mon–Fri × 07:00–19:00 grid, "UNIT / GR / ROOM"
   cells with the lecturer, version line, "Prepared by … Director Examination & Timetabling").
8. **Mid-term change**: edit the data (or take a new snapshot) and run a **repair**. It keeps every
   session where it was unless a rule forces a move, and never moves a class
   onto an hour its lecturer already teaches (H13).

## Exam timetable

On the term's **Exams** tab:

0. **Set as current term in SMARTTT** (an administrator can too) also links a
   term made here to SMARTTT's, so its exam timetable can be sent there.
1. **Exam period**: first and last day, weekdays used, days off, and the
   sessions of each day (default 08:30-10:30, 11:30-13:30, 14:30-16:30).
   **Spacing**: exam seats are 0.9 x the teaching capacity in every room, big
   halls included (110 seats -> 99; 200 -> 180); the Director can change the
   0.9 for the exam period. A room's own number ("Fixed exam seats" on the
   Rooms page, never above its capacity) is only for one that can't be used at
   that share, e.g. fixed benches. "Used for exams" is set by
   the administrator under Venues in the admin console and read on each room
   sync; the Director's own "Used for exams" overrules the administrator's.
   A room's block is its building, so a big paper stays within one block.
2. **Import exam papers** that departments published on their Teaching page in Smart Attendance (with
   the class rows sitting each, ODEL marked) and their practicals.
3. **Generate**: phase 1 places each paper in a session (CP-SAT). Hard: no
   class row sits two papers in one session, at most 2 papers per class row
   per day, each session's students fit the exam seats, pinned papers stay,
   postgraduate papers sit only in the first or last session
   of a day (H-E8), and
   postgraduate papers sit only in the first week, from the first exam day to the
   Friday of that week (H-E10; a Saturday or Sunday start runs to the next Friday). Soft: back-to-back sessions (heavily weighted), two papers on
   one day, big papers late, and common units spread over the days (S-E7).
   A common unit is a paper sat by class rows of more than one programme (with
   no class rows yet: codes of more than one programme, "BITE 131/COSC 130").
   Some shared units have no programmes on record, so a paper of more than 3000
   students also counts as common. Common papers sit first or last when they can,
   and take a middle session when the timetable needs it (soft, S-E9).
   A postgraduate paper has a code numbered 7xx to 9xx. Health and nursing papers
   are ordinary papers, uploaded and published by their departments like any other.
   The Director can set any paper's category on the Exams tab. Phase 2 seats
   each session: every class row (or part of one bigger than any room) gets one
   room; small papers share rooms, a paper stays in one building, taking other
   rooms there when a room can't hold it all and moving on only when the building is
   full, a paper's ODEL students sit apart, and all of a session's postgraduate
   papers share one room when they fit, and so do its certificate papers (codes
   numbered 00...) and its diploma papers (0...), each level in its own room, with
   other papers kept out of those rooms while another is free (S-E8). The
   pre-check and conflict explanations name the class row or session at fault.
4. **Review** the exam draft as a date x session grid of `paper -> rooms`, or
   as room sheets; **move** a paper (checked; both sessions re-seated; pinned),
   **change its venue** (checked for open room and seats; pinned,
   and kept when its session is re-seated) and **re-solve around pins**.
5. **Share with departments** so they name invigilators on their Teaching page
   in Smart Attendance: each paper's main invigilator (in its main room, the
   one with most of its students; collects every room's scripts) and one extra
   invigilator for each extra room.
   A class that takes a unit on SMARTTT's master timetable comes in with the
   paper even before anyone has synced: it holds to every hard rule, so its
   papers never clash, and gets its room once it has a number.
   Papers nobody is known to sit yet are still kept apart: units of one
   subject and year ("BPPA 110", "BPPA 121") are taken to be one class, kept
   to one paper a session and two a day (S-E4), and these papers are spread
   evenly over the period (S-E5). Both give way rather than make a timetable
   impossible; real numbers from the department replace the guess.
   A main invigilator a department names before the timetable is generated
   comes in with the papers, and the solver keeps that person's papers in
   different sessions (rule H-E7), except postgraduate papers, which share a room:
   one person can cover several papers in one room. A paper nobody is known to sit (no class
   rows: nobody synced it, e.g. part-time students) still gets a date and
   session, with no room ("room to be announced") and no invigilator needed.
   When generating, no session fills more than 85% of the exam seats (the
   `session_fill` weight), so papers needn't be cut up to fit the last gaps; if no
   timetable can keep to that, the run uses all the seats and the draft says so.
   A paper goes in one room whenever a room has the seats for it. SMARTTT's
   placeholder room `TBA` is never an exam room.
6. **Approve and publish**: refused while any paper, or any extra room of a
   paper, has no invigilator. The
   version is frozen and sent to SMARTTT (`generator/exam-publish/`: papers
   with their codes, sitting (regular or ODEL), date and session, each class
   row's room with its main or extra invigilator, the rooms, practicals).
   Students see the papers and practicals of the units they synced, with their
   own room, in the SMARTTT app. SMARTTT refusing it (e.g. a staff number it
   doesn't know) approves nothing; SMARTTT down leaves it approved here, and
   **Send to SMARTTT now** sends it later.
7. **Download** (Word, PDF): the timetable in the Directorate's layout, room
   sheets (each room's invigilator, main or extra), and the invigilation
   roster per department (main and extra duties).
8. **Switch SMARTTT to exams** (on a published exam version): schedule the
   switch (default: the first exam day at 00:00, campus time), move or cancel
   it, or switch now; then schedule or do **Close exam period** (default: the
   day after the last exam day). Each action calls SMARTTT and is audited; the
   tab shows "Scheduled for ...", "Switched on ... by ..." or "Closed". Refused
   with no published exam version, or for a term that exists only here.

Benchmark at the April 2026 size: `python -m tools.exam_benchmark` (a
generated fixture of the same shape until the real data is supplied).

## Needs from SMARTTT

Not built in these two repos; SMARTTT needs these for the department-first flow:

- **Accept lecturers on publish**: `generator/publish/` takes
  `lecturer_staff_number` (and `lecturer_name`) per session, and refuses the
  publish naming the staff numbers it doesn't know.
- **Add lecturers it doesn't know**: a way to create them (staff number, name,
  department, FT/PT), so a department's new lecturer can be published.
- **Match by code**: units, rooms and programmes are now typed in by
  departments and the Director, so SMARTTT matches them by code (`unit_code`,
  `room_code`, programme code and year/semester), not by SMARTTT ids.

### Exams in SMARTTT and Smart Attendance

SMARTTT's side is on its `exam-timetable` branch (Generator API key):
`POST generator/exam-publish/` (the exam version), `GET generator/exam-mode/?term=`
(the state), `POST`/`DELETE generator/exam-switch/` and `generator/exam-close/`
(`{term_id, at | now: true, by}`; DELETE `?term=&by=` cancels). In exam mode
SMARTTT hides the teaching timetable, shows students their papers and *their*
room and lecturers their papers and duties, sends exam reminders instead of
class reminders, notifies changes to the people affected, and pushes exam
sessions and the mode to Smart Attendance, which refuses teaching classes and
lets invigilators open exam sessions.

SMARTTT shows students their exams and lecturers their duties, and sends
Smart Attendance the exam sessions its invigilators open.

## Rules

Hard (never broken): H1 one class per room per hour; H2 one class per class row
per hour; H4 right room type (teaching-room capacity is not checked); H5 every
session scheduled once; H6 multi-hour sessions consecutive, same day and room;
H7 inside the regular/evening/Saturday teaching hours; H8 not when the room or
class row is unavailable; H9 a department runs at most as many classes with no
lecturer named at once as it has lecturers; H10 pinned sessions stay; H13 a
lecturer (one staff number, across every department) teaches one class at a
time, from the first solve.
The solver ignores student counts for teaching-room assignment. It favors
larger rooms for units taken by more class rows; it does
not guarantee those rooms can seat every student. Exam seating still uses
student counts and exam-seat capacities.

A class row split across groups of one unit (GR A, GR B ...) may have the
groups meet together or in turn, e.g. rotating labs; each student attends only
their own group, and the row's other classes keep clear of all of them.

Soft (weighted, tunable per run): S1 gaps, S2 a group twice in a day, S3 more
than 5 hours a day, S4 07:00 and after 17:00, S5 department peaks, S6 building
changes, S7 reserving larger rooms for units taken by more class rows, S8
(repairs) moving published sessions.

## Solver

`app/solver/` is plain Python with no database: `model.py` (the problem),
`precheck.py` (counting checks that explain impossible inputs), `cpsat.py`
(phase 1 time, phase 2 rooms, infeasibility cores), `validate.py` (independent
hard-rule check of any timetable), `scoring.py`, `groups.py` (group proposal).

### Benchmark: September-December 2026

`tools/pdf_timetable.py` reads the Directorate's 62-page PDF into
`tests/fixtures/sep_dec_2026.json`; `tools/benchmark.py` re-solves it from
scratch and compares with the hand-made timetable on the same rules. Room
sizes, room types and lecturer counts are not in the PDF, so the benchmark
leaves H4 out and takes each department's peak from the hand-made timetable
(stated in the tool). On a 4-core laptop with a 570 s limit:

| | Hand-made | Solver |
|---|---|---|
| Hard-rule violations | 0 | 0 |
| One-hour gaps | 55 | 31 |
| Sessions starting at 07:00 | 411 | 258 |
| Sessions starting at 15:00 or later | 411 | 285 |
| Session-hours at 07:00 or after 17:00 | 1206 | 718 |
| Extra buildings in a day | 1075 | 536 |
| Time | | 573 s |

405 class rows, 1663 sessions, 102 rooms. Re-run with
`python -m tools.benchmark --time-limit 570 --workers 8`, or `pytest -m benchmark`.

## Layout

```
backend/    FastAPI + SQLAlchemy 2 + Alembic (PostgreSQL), RQ worker (Redis), OR-Tools CP-SAT
  app/solver/       the solver (no database)
  app/services/     setup, grouping, runs, drafts and publishing, PDF export
  app/worker/       RQ job entry points
  tools/            PDF extraction and the benchmark
frontend/   React 19 + Vite + TanStack Query + Tailwind v4: terms, setup, runs, draft grids with drag and drop
```

## Running locally

Backend (Python 3.12), API and worker:

```bash
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp ../.env.example .env        # DATABASE_URL, REDIS_URL, SMARTTT_BASE_URL, SMARTTT_API_KEY,
                               # ENVIRONMENT=development, COOKIE_SECURE=false
alembic upgrade head
uvicorn app.main:app --port 8002 --reload
rq worker generator-runs --url redis://localhost:6379/0     # in another terminal
```

Without Redis, `RUN_INLINE=true` solves inside the API request (development only;
refused in production). With `REDIS_URL` empty, or Redis unreachable, runs are
solved one at a time in a background thread of the API process: hosting with no
Redis or worker (a single web service) still generates, and a run cut off by a
restart is marked failed on the next start so it can be started again. On a
small instance keep `SOLVER_WORKERS` low (1-2) to stay within its memory. Frontend: `cd frontend && npm install && npm run dev`
(proxies `/api` to port 8002). Everything in containers: `docker compose up --build`,
then http://localhost:8081.

## Deploying with Docker

On a Linux server with Docker and the Compose plugin:

```bash
cp .env.example .env     # fill in POSTGRES_PASSWORD, SMARTTT_*, ATTENDANCE_BASE_URL, ATTENDANCE_API_KEY;
                         # SOLVER_WORKERS = the server's cores
docker compose up -d --build
```

This runs PostgreSQL, Redis, the API (migrations run as it starts), the solver
worker and the web app on port 8081, all restarting on their own. Then:

- Put an HTTPS proxy (Caddy, nginx, Traefik, or the host's) in front of port 8081;
  sign-in cookies are `Secure` and need HTTPS. Add `Strict-Transport-Security` there.
- Back up the `db-data` volume (or `pg_dump`) on a schedule.
- Smart Attendance reaches the Generator through this web address
  (`GENERATOR_BASE_URL` there), so the URL must be reachable from its server.
- Update: `git pull && docker compose up -d --build`.

## Checks

```bash
cd backend && ruff check . && ruff format --check . && mypy app && pytest
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

## Dependencies

The image installs `backend/requirements.lock`: every package pinned to the tested
version and checked by hash. After changing `backend/pyproject.toml`, regenerate it
(Linux, Python 3.12, as in the image) and run the checks again:

```bash
cd backend && uv pip compile pyproject.toml --python-version 3.12 \n  --python-platform x86_64-unknown-linux-gnu --generate-hashes --no-header -o requirements.lock
```

## Access

Only the Directorate of Examinations and Timetabling (the timetabling office)
can sign in. An administrator invites each person from Smart Attendance's admin
console (Officers, role "Timetabling office"), like any other officer; they
choose a password from the emailed link and sign in here with that email and
password. The Generator checks the login with Attendance
(`POST /api/v1/integrations/generator/authenticate`, the shared key) and
re-checks the account every `IDENTITY_REFRESH_SECONDS` (`GET .../identity`), so
someone the administrator removes loses access within minutes. Set
`GENERATOR_WEB_URL` in Attendance to this web app's address, for the
invitation email.
