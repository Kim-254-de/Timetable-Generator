# Gaps between frontend and backend

A two-way list between the frontend lead and the backend team. Each side adds what it finds;
neither side deletes the other's entries. How to use it is in `CLAUDE.md`.

Entry format:

```
### B-<n> · <High|Medium|Low> · <one-line title>
- **Raised:** <YYYY-MM-DD>, <who>   **Status:** open | in progress | done (<commit>) | won't do (<why>)
- **Seen:** what is missing or different, with file paths, endpoints, commits.
- **Why it matters:** which screen or user is affected.
- **Done when:** the check that closes it.
```

Use `B-` for items the backend should act on, and `F-` for items the frontend should act on.

---

## For the backend team (raised by the frontend)

### B-1 · Medium · SMARTTT terms and snapshot calls fail against SMARTTT `main`
- **Raised:** 2026-10-25, frontend (Wayler)   **Status:** open
- **Seen:** sign-in now goes through Smart Attendance (`62533da`), but
  `backend/app/clients/smarttt.py` still calls `generator/terms/` (`api/routes.py:128`) and
  `generator/snapshot/` (`services/setup.py:288`) under `/api/v1/integrations/`. SMARTTT
  `origin/main` serves only `generator/publish/`. (Also logged as B-1 in SMARTTT_BACKEND `GAPS.md`.)
- **Why it matters:** the SMARTTT term picker and "Import from SMARTTT" in the web UI fail
  against SMARTTT `main`.
- **Done when:** both work against SMARTTT `main`, or the calls are removed and the UI no
  longer offers them (tell us under "For the frontend team" so we can remove the buttons).

### B-2 · Medium · Which branch is current: `PK` or `main`?
- **Raised:** 2026-10-25, frontend (Wayler)   **Status:** open
- **Seen:** `origin/main` imports department teaching from Smart Attendance
  (`clients/attendance.py`, `e533fe6`) and signs in through it (`62533da`). `origin/PK` still
  reads from the Timetable Allocator, and has one commit that isn't on `main`: `997e20b`
  "Seat exams at 90% everywhere, name extra invigilators, and switch SMARTTT to exams".
  Frontend work goes on `wayler`, branched from `main`.
- **Why it matters:** frontend changes must land on the branch that ships, and `997e20b`'s
  exam screens aren't on `main` yet.
- **Done when:** `997e20b` is merged into `main` (or dropped), and this entry confirms `main`
  is the branch to build on.

### B-3 · Low · Is the Timetable Allocator retired?
- **Raised:** 2026-10-25, frontend (Wayler)   **Status:** open
- **Seen:** department teaching, exam papers and invigilators moved into the Smart Attendance
  department portal on 2026-10-25. The Allocator's `README.md` and `SYSTEM_HANDOFF.md` here
  still describe the Allocator as the departments' system.
- **Why it matters:** the Allocator frontend has the same screens as Attendance, so a fix
  could land in the wrong app.
- **Done when:** the Allocator repo is archived (or its README says what it's still for),
  and `SYSTEM_HANDOFF.md` describes the Attendance flow.

### B-4 · High · Reserved venues work for health only: a new course with its own rooms can't be set up
- **Raised:** 2026-11-03, frontend (Wayler)   **Status:** open
- **Seen:** "health" is the only course that can have rooms of its own, and it is built into
  the code rather than set up as data:
  - one fixed category: `HEALTH` in `backend/app/exam_solver/model.py:50-51`, chosen by
    `paper_kind()` (`model.py:54-66`) from one prefix list per term,
    `Term.exam_health_prefixes` (`app/models.py:109`, default list in
    `services/exam_health.py:38`);
  - one yes/no room flag: `ExamRoom.health` / `Room.health_unit` (`app/models.py:170`), read
    from SMARTTT's `health_unit` (`services/master.py:199,215`);
  - two rules that name health: H-E9, the health unit holds health papers and only them
    (`exam_solver/sessions.py:126-138`, `exam_solver/rooms.py:68,91,122`), and H-E8,
    health papers (with common and postgraduate ones) sit first or last in a day
    (`model.py:195`), where only health has rooms of its own.
  **Example to test against:** the university starts a new Bachelor of Engineering. Its papers
  (codes starting `BENG`) must be sat only in the engineering workshops, W1 and W2, and no
  other course's paper may be put in W1 or W2.
  The same goes for a School of Law whose papers (`LAW`) must be sat in the law school's own
  rooms: it should be a second group set up on screen, not a `Law.tsx` or new solver code.
  Today the only ways to do this are wrong: pinning each BENG paper to W1 by hand on every
  draft (and nothing stops other papers going into W1), or calling BENG "health" (then BENG
  shares the health unit's rooms and seats, and only sits first or last).
- **What we ask for:** turn the health unit into the first of any number of **reserved venue
  groups**. A group has a name, its rooms (set in SMARTTT, see SMARTTT_BACKEND `GAPS.md`
  B-3), the code prefixes of its papers (per exam period, set by the Director, as health's
  are now), and two rules that can be turned on per group: "these rooms are for this group
  only" and "first or last session of a day only". Health becomes a group with both rules
  on and today's prefixes, so nothing changes for health. The shape is yours to choose; one
  way:
  ```
  (the seat numbers are made up)
  GET /api/terms/{id}/exam-period ->
    "venue_groups": [
      { "group": "health", "name": "Health unit", "prefixes": ["NURS", "BMLS", ...],
        "own_rooms_only": true, "first_or_last_only": true, "seats": 420 },
      { "group": "engineering", "name": "Engineering workshops", "prefixes": ["BENG"],
        "own_rooms_only": true, "first_or_last_only": false, "seats": 80 } ]
  PATCH /api/terms/{id}/exam-period  { "venue_groups": [ { "group": "engineering", "prefixes": ["BENG"] } ] }
  ```
  A paper's category on the Exams tab can then be any group as well as regular, common and
  postgraduate. The Director's health-letter upload stays as it is.
- **Why it matters:** each new course with its own venue would otherwise need a code change in
  three systems. Until then its papers are put in any room, and other papers go into its rooms.
- **Done when:** the example above works with no code change: the admin puts W1 and W2 in an
  "Engineering workshops" group, the Director adds `BENG` to it for the exam period, a
  generated draft sits every BENG paper in W1 or W2 and nothing else there; and a health
  draft is the same as before. Tell us the shapes under "For the frontend team" so we can
  build the Exams-tab and Venues-page screens (that part is ours).

### B-5 · Medium · A health paper whose prefix isn't on the list quietly becomes an ordinary paper
- **Raised:** 2026-11-03, frontend (Wayler)   **Status:** open
- **Seen:** in the health-letter review (`services/exam_health.py:165`), a paper is health only
  if its code prefix is on the term's list; otherwise it is `"regular"`. A new health course
  (say `BSCN 101`) in the letter, with its class heading "BSC NURSING Y1S1", is saved as an
  ordinary paper. The review shows the category per line, but nothing points it out.
- **Why it matters:** the Director is likely to miss one line among dozens. The paper is then
  seated in general rooms, at any time of day, and the health unit's seats are planned
  without it.
- **Done when:** the review's `summary` lists the prefixes in the letter that will be saved as
  ordinary papers, with their lines, for example
  `"not_health": [{ "prefix": "BSCN", "lines": [12, 13] }, { "prefix": "MATH", "lines": [40] }]`.
  Some are right (MATH 101 is ordinary); the Director sees them all at once and adds the ones
  that aren't. We'll show them above the review as "These will be ordinary papers: BSCN (2),
  MATH (1)", with "Add to the health list" next to each (that part is ours).

---

## For the frontend team (raised by the backend)

<!-- Add F-<n> entries here: endpoints or fields added, renamed or removed; changed error codes,
     enums, auth or limits; anything a screen now shows wrongly; anything you noticed in the UI. -->

### F-1 · Medium · Common units across departments are one class; one class row per label
- **Raised:** 2026-12-19, backend   **Status:** done (frontend on branch feature/common-units-across-departments)
- **What changed:** Smart Attendance now lets several departments list the same unit and the same class (its F-15). On `POST /api/terms/{id}/departments/import`:
  - a class listed by several departments ("BCOM Y1S2" by Business and by Computer Science) is one class row, with the higher of their numbers;
  - each department's unit is its own offering (a second department's COSC 103 no longer takes over the first's);
  - the same unit with the same lecturer (same staff number, or the same name without title and FT/PT) in several departments' lists is one group: kept in the department whose group has the most students, with every department's classes, so it gets one session and one room for all (user's rule). A department left with no group of that unit doesn't import it. Groups without a lecturer, and two groups of one department, are never merged.
  - the import result has a new `merged: [{ unit, lecturer, kept_in, departments }]`.
  - two units with one code in a term (two departments' COSC 103, or a code a department uses for two units with different titles) never share a session key: the first, by department code then title, keeps `COSC103-…`; another is tagged `COSC103.DBUS-…` (with a short title when its department has two). Units with different titles never merge.
- **Why it matters:** the Departments tab's import summary lists the common units (done in `DepartmentSubmissions.tsx`).
- **Done when:** nothing further.

### F-2 · Medium · Generate before lecturers are named; lecturers named later update the published timetable
- **Raised:** 2026-12-19, backend   **Status:** done (no frontend change needed)
- **What changed:** a department with no lecturer count no longer stops a run ("Department 100000 has no lecturer count in the snapshot."): it is simply not capped (H9 skipped). New `POST /api/integrations/attendance/terms/{id}/lecturers` (X-API-Key = ATTENDANCE_API_KEY), called by Smart Attendance when a department publishes or names a lecturer -> `{ "updated": ["COSC 103 GR A", …], "version": 5 | null, "smarttt": { "sent", "reason" } | null, "clashes": [{ "lecturer", "day_of_week", "classes": [...] }] }`: groups take the departments' lecturers; when the published version has a class whose lecturer changed, a new version is recorded and sent to SMARTTT with the same days, times and rooms (published_by "Smart Attendance (lecturers named by departments)"). Clashes are reported, not fixed (re-solve to fix).
- **Why it matters:** the Publications list will show versions published by Smart Attendance; a future Term page note could show `clashes`.
- **Done when:** nothing further.

### F-3 · Low · Computing classes take the labs only while the labs' hours last
- **Raised:** 2026-12-19, backend   **Status:** done (no frontend change needed)
- **What changed:** COSC classes still go to a lab first, but only up to 85% of the labs' free hours: those with practical hours first, then those with a known number of students, most practical hours first; the rest go to their unit's own room type. A run no longer fails with "Classes of 0+ students need 200 lab-hours; rooms that size offer 60." (user's decision).
- **Why it matters:** draft grids may show COSC classes in lecture halls when the labs are full.
- **Done when:** nothing further.

### F-4 · Medium · Every imported unit is the term's class length, once a week
- **Raised:** 2026-12-19, backend   **Status:** done (no frontend change needed)
- **What changed:** "Import published departments" sets each unit's weekly hours and session length to the term's "Class length" (3 h by default), not to what Attendance sent (which came from the credit factor: 2 h, or 4 h in 2 h classes). User's rule: teaching hours are the same for every unit. Also the labs' share for COSC classes is now 75% (85% left one lab too full to fit 3-hour classes into).
- **Why it matters:** the Director must import again for units already imported to take 3 hours.
- **Done when:** nothing further.

### F-5 · Medium · When rooms can't be given, the solver tries again; a failure names the class, room type and time
- **Raised:** 2026-12-19, backend   **Status:** done (no frontend change needed)
- **What changed:** a run whose times couldn't all be given rooms ("The times found cannot all be given rooms") now finds the times again keeping 10%, then 20%, of each room type free every hour, so a class of several hours can keep one room throughout (common now that every class is 3 hours). Each retry has a short time of its own, so a run can take a little longer than its limit. If it still fails, `failure.reasons` name each class that found no room: "No lab free for COSC 120 (40 students) on TUE 10:00-13:00 for all its hours." (`stage` stays `rooms`, `count` is how many).
- **Why it matters:** the run page shows those reasons as they come; nothing to change unless the list should be grouped.
- **Done when:** nothing further.


### F-6 · High · Two copies of the teaching timetable: regular (Mon-Fri) and postgraduate/evening (weekday evenings + Saturday)
- **Raised:** 2026-12-19, backend   **Status:** done (frontend in the same commit, branch feature/evening-saturday-copies)
- **What changed (user's rules):** one run makes both copies, so no lecturer or room is booked twice between them. A class is **evening** when its unit is postgraduate (number 500 and up: `MBAD 861`, `EDUC 5101`), when any of its class rows is marked `evening` or `weekend` by its department in Smart Attendance (the course `mode`, now imported as `class_rows.mode`), or when it is shared with a postgraduate class row (a row taking any 500+ unit). Every other class is **regular**. Regular classes go Monday-Friday within the day's hours; evening classes on weekday evenings and Saturday. Both may run at the same hour.
- **The slot grid is now Monday-Saturday x 07:00-22:00 (6 x 15 = 90 slots;** slot = day x 15 + hour - 7). Migration 0016 renumbers every stored slot (draft sessions, rooms' and class rows' `unavailable`, snapshots, approved versions' records). `unavailable` accepts 0-89. `Day` includes `SAT`.
- **Term:** new fields, set by the Director, clock hours 7-22, start before end (else 422 `VALIDATION_ERROR` "Saturday hours must start before they end (17:00-09:00)."): `day_start` 7, `day_end` 19, `evening_start` 17, `evening_end` 21, `saturday_start` 8, `saturday_end` 17 (defaults). `PATCH /api/terms/{id}` `{"evening_end": 22, "saturday_end": 18}`.
- **Draft grid:** `GET /api/drafts/{id}?view=row&copy=regular|evening` returns that copy's classes only, with its `days` (regular MON-FRI; evening MON-SAT) and `first_hour`/`hours` (regular the day's hours; evening from the earliest evening/Saturday start to the latest end). New fields: `copy`, `copies` (`{"regular": 120, "evening": 34}`), `teaching_hours` (`{"day": [7, 19], "evening": [17, 21], "saturday": [8, 17]}`), and `schedule` on every cell. Without `copy`: every class on the whole Mon-Sat 07:00-22:00 week. A bad `copy` is 422. Cells are placed by `day` + `start_time` (not `start_slot`).
- **Downloads:** `/api/drafts/{id}/export.{pdf,docx,xlsx}?view=…&copy=regular|evening`: that copy's grid, titled "REGULAR CLASSES (MONDAY-FRIDAY)" or "POSTGRADUATE AND EVENING CLASSES (WEEKDAY EVENINGS AND SATURDAY)"; the file name ends `-regular-row.docx` / `-evening-row.docx`.
- **Rules:** new hard rule **H7** "outside its copy's hours" (a move of a regular class to Saturday, or an evening class into the day, is refused with 409 `HARD_RULE`). H6 now means "doesn't start and end on the same day". S4 (edge hours) and the early/late start counts apply to regular classes only.
- **Publishing:** unchanged: one publish sends both copies (SMARTTT and Attendance already take `SAT`).
- **Frontend done:** copy tabs on the draft page (downloads follow the tab), the grid and the move panel use the copy's days and hours, the term form has the teaching hours, the term details show them, H7 in the rules list.
- **Done when:** nothing further.

### F-7 · Medium · A department's evening and weekend marks keep their own part of the week
- **Raised:** 2026-12-19, backend   **Status:** done (branch feature/weekend-classes-saturday)
- **What changed (user's rule):** in the evening copy, a class its department marked **weekend** is taught on Saturday only, one marked **evening** on weekday evenings only; postgraduate classes with no mark use both (as in F-6). A class of rows with both marks may use either. Moving a weekend class to a weekday evening (or the reverse) is refused with H7, naming the hours: "BBM 110 #1 is outside Saturday (08:00-17:00)."
- **Why it matters:** no API change (copies, grid and downloads are as in F-6). The term form's hints now say which classes each of the evening and Saturday hours are for.
- **Done when:** nothing further.

### F-8 · Medium · A B.Ed group listed by its letter only joins its subject-combination classes
- **Raised:** 2026-12-19, backend   **Status:** done (branch feature/combination-classes)
- **What changed (Import published departments):** no endpoint or field changes. Attendance now sends a B.Ed group as one course per subject combination (`BED.GEOG/HIST`, sub-class `C`). A department listing the group by its letter only ("BACHELOR OF EDUCATION (SCIENCE) Y3S2 (C)") has its unit given to that letter's combination classes taking the unit's subject (MATH 242 to the combinations with MATH), its students shared evenly, so the same students aren't two classes. A unit naming no subject, or one none of the combinations takes, stays with the letter-only class (Arts and Science may use the same letter).
- **Frontend:** the class rows list shows the combination classes; a letter-only class row may have no units.
- **Done when:** nothing further.

### F-9 · Low · A class may be in a group with 0 students
- **Raised:** 2026-12-19, backend   **Status:** done (branch feature/option-classes)
- **What changed:** nothing in the Generator's code: Attendance may now send `members[].students: 0` (Attendance GAPS F-29), for an option class (B.A. Y4S2 (ENGL)) in its class's common unit. Import keeps it as a member with 0: the class is kept free while the group meets, and its students aren't counted in the room's size. Test: `test_a_class_with_0_students_in_a_group_is_kept_free_and_not_counted`.
- **Frontend:** a group's member list may show a class with 0 students.
- **Done when:** nothing further.

### F-10 · High · Adding a room on the Rooms page failed: "Some fields are missing or invalid."
- **Raised:** 2026-12-20, backend   **Status:** done (branch fix/add-room-for-exams)
- **Why:** the Add room form sends `for_exams: null` ("Used for exams: As the administrator set") for a new room, but `POST /api/rooms` took only `true`/`false`, so every room added by hand was refused with a 422 that named no field.
- **What changed:** `POST /api/rooms` takes `for_exams: true | false | null`, as `PATCH /api/rooms/{id}` already did; null (or left out) follows the administrator. The frontend's `errorMessage()` now adds the fields a `VALIDATION_ERROR` names: "Some fields are missing or invalid. for exams: Input should be a valid boolean." Test: `test_a_room_added_on_the_rooms_page_follows_the_administrator_for_exams`.
- **Frontend:** done in the same branch (`lib/api.ts`). Every form's 422 message now lists its fields.
- **Done when:** deployed.

### F-11 · High · A big term is solved in parts; the room check names the hours that fall short
- **Raised:** 2026-12-20, backend   **Status:** done (branch fix/day-room-hours-and-chunked-solve)
- **Why:** the first full term from Smart Attendance (3005 groups) died mid-solve on KENET's 4 GB vm-solver, then with one worker ended "No timetable was found in the time limit". The room check before solving pooled the day, evening and Saturday room-hours, so day classes that need more than the rooms' weekday 07:00-19:00 hours passed it, and the solver searched for a timetable that can't exist.
- **What changed (backend):** (1) the H1 pre-check checks every combination of the term's hours; its message says which: "Classes of 1+ students need 7719 lecture hall-hours in the weekday teaching hours (07:00-19:00); rooms that size offer 6060." (2) A term of more than 1.5 x `SOLVER_PART_SESSIONS` sessions (default 600; 0 = never) has its times found in parts, hardest first (biggest classes; a class row's sessions kept together), each solved around the parts before it; a stuck part is solved again with the one before it. Rooms are then given to the whole term at once, and the whole timetable is checked against every hard rule as before. A part that still can't be placed fails the run (`failure.stage: "time"`): "The timetable is made in 6 parts; part 4 (512 classes, e.g. ...) couldn't be placed: ...".
- **Frontend:** nothing needed. While solving in parts, `run.progress.phase` is `"time 3/6"` (the Term page already shows `phase seconds`), with new fields `progress.part` and `progress.parts` (numbers) for a progress bar if wanted.
- **Done when:** deployed and the Director's term solves on KENET.
- **Reply (2026-12-21, backend):** the teaching room-hour pre-check now counts rooms by type, not student-size bands; student counts no longer limit teaching-room assignments.

### F-12 · High · Teaching rooms ignore enrolment and prioritize units shared by more class rows
- **Raised:** 2026-12-21, backend   **Status:** done (9119ab0)
- **What changed:** teaching generation/readiness and group proposals no longer require student counts. Teaching room capacity is not enforced for generation or manual moves; room type, availability, and no double-booking remain enforced. New proposal groups keep every class row together; the Director may still split groups. The solver gives preference to larger rooms for groups with more class rows. Exam seating continues to use student counts and exam-seat capacities.
- **API:** `GET /api/drafts/{id}` cells now include `room_type` so the move panel can list only compatible room types. Example: `{ "unit_code": "COSC 103", "room_type": "lab", "room": "LAB 1", "students": 240 }`; capacity is not guaranteed by teaching generation. Existing `students` remains informational.
- **Frontend:** remove student-count filtering from teaching room choices; display the shared-unit room preference score; allow a zero/unknown student count when editing group membership.
- **Commit:** 9119ab0.
- **Done when:** deployed and a unit shared by multiple class rows can be generated into the largest compatible room even when its recorded enrollment exceeds that room's seats; a unit without a student count is also ready to generate.
