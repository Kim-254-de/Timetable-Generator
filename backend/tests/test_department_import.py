"""
Departments publish their teaching in Smart Attendance; the Director imports it,
adds rooms, generates and publishes, with each group's lecturer.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DraftSession, Group, Publication
from app.services.problem import lecturer_identity
from app.solver.model import covered
from tests.conftest import sign_in
from tests.fake_teaching import FakeTeaching, course, group, unit


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()["data"]


def new_term(client: TestClient) -> str:
    term = ok(client.post("/api/terms", json={"academic_year": "2026/2027", "semester": 1, "name": "Sep-Dec 2026"}))
    rows = [{"code": f"LH {i}", "building": "LH", "capacity": "200", "room_type": "Lecture hall"} for i in range(1, 5)]
    ok(client.post("/api/rooms/bulk", json={"rows": rows}))
    return str(term["id"])


def cs_and_ed(teaching: FakeTeaching) -> None:
    """CS teaches COSC 103 in two groups and COSC 110 to Education's students; one lecturer has three of them."""
    teaching.courses = [course("c-cs1", "DCOMP", "BSC.CS", 120), course("c-ed1", "DEDU", "BED.SCI", 80)]
    teaching.publish(
        "DCOMP",
        "Computer Science",
        [
            unit(
                "u-103",
                "COSC 103",
                ["c-cs1"],
                [
                    group("g-103a", "GR A", [("c-cs1", 60)], "STF/9", "Dr. Jane Otieno (FT)", lecture_hours=30),
                    group("g-103b", "GR B", [("c-cs1", 60)], "STF/9", "Dr. Jane Otieno (FT)"),
                ],
            ),
            unit("u-110", "COSC 110", ["c-ed1"], [group("g-110", "", [("c-ed1", 80)], "STF/9")]),
        ],
    )


def offerings(client: TestClient, term_id: str) -> dict[str, Any]:
    return {o["unit_code"]: o for o in ok(client.get(f"/api/terms/{term_id}/offerings"))}


def test_import_creates_class_rows_units_and_groups_with_lecturers(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    teaching.waiting("DEDU", "Education")

    status = ok(client.get(f"/api/terms/{term_id}/departments"))
    assert [(d["code"], d["published"], d["needs_import"]) for d in status["departments"]] == [
        ("DCOMP", True, True),
        ("DEDU", False, False),
    ]
    result = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    assert result["departments"] == ["DCOMP"] and result["not_published"] == [{"code": "DEDU", "name": "Education"}]
    assert sorted(result["units"]["DCOMP"]["added"]) == ["COSC 103", "COSC 110"]
    assert sorted(result["class_rows"]["added"]) == ["BED.SCI Y1S1", "BSC.CS Y1S1"]

    units = offerings(client, term_id)
    cosc103 = units["COSC 103"]
    assert cosc103["from_allocator"] is True and cosc103["source"] == "allocator"
    assert [(g["label"], g["student_count"], g["lecturer_staff_number"]) for g in cosc103["groups"]] == [
        ("GR A", 60, "STF/9"),
        ("GR B", 60, "STF/9"),
    ]
    rows = {r["label"]: r for r in ok(client.get(f"/api/terms/{term_id}/class-rows"))}
    assert rows["BED.SCI Y1S1"]["student_count"] == 80 and rows["BED.SCI Y1S1"]["from_allocator"] is True
    departments = {d["code"] for d in ok(client.get("/api/departments"))["departments"]}
    assert {"DCOMP", "DEDU"} <= departments
    assert ok(client.get(f"/api/terms/{term_id}/departments"))["needs_import"] == 0

    # Importing again changes nothing; then CS's changes come in place.
    again = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    assert again["units"] == {} and again["class_rows"] == {"added": [], "changed": [], "removed": []}
    teaching.publish(
        "DCOMP",
        "Computer Science",
        [unit("u-103", "COSC 103", ["c-cs1"], [group("g-103a", "", [("c-cs1", 120)], "STF/9")], hours=4, length=2)],
        at="2026-10-21T08:00:00+00:00",
    )
    assert ok(client.get(f"/api/terms/{term_id}/departments"))["needs_import"] == 1
    changed = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    assert changed["units"]["DCOMP"] == {"added": [], "changed": ["COSC 103"], "removed": ["COSC 110"]}
    units = offerings(client, term_id)
    assert set(units) == {"COSC 103"}
    # Attendance's hours (4 h in 2 h classes here) don't count: every unit is the term's class length, 3 h once a week.
    assert units["COSC 103"]["weekly_hours"] == 3 and units["COSC 103"]["session_length"] == 3
    assert [(g["label"], g["student_count"]) for g in units["COSC 103"]["groups"]] == [("", 120)]


def test_imported_rows_are_edited_by_their_department(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    cosc103 = offerings(client, term_id)["COSC 103"]
    refused = client.patch(f"/api/offerings/{cosc103['id']}", json={"weekly_hours": 5})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "FROM_ALLOCATOR"
    assert client.delete(f"/api/offerings/{cosc103['id']}").status_code == 409
    assert client.delete(f"/api/groups/{cosc103['groups'][0]['id']}").status_code == 409
    row = next(r for r in ok(client.get(f"/api/terms/{term_id}/class-rows")) if r["label"] == "BSC.CS Y1S1")
    assert client.patch(f"/api/class-rows/{row['id']}", json={"student_count": 5}).status_code == 409
    # The hours a class row can't be taught stay the Director's.
    assert ok(client.patch(f"/api/class-rows/{row['id']}", json={"unavailable": [0, 1]}))["unavailable"] == [0, 1]
    proposed = ok(client.post(f"/api/terms/{term_id}/groups/propose", json={"replace": True}))
    assert proposed["proposed"] == 0


def _lecturer_slots(db: Session, draft_id: str, staff: str) -> list[set[int]]:
    groups = {g.id for g in db.scalars(select(Group).where(Group.lecturer_staff_number == staff))}
    sessions = db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(draft_id)))
    return [set(covered(s.start_slot, s.length)) for s in sessions if s.group_id in groups]


def test_the_solver_never_puts_a_lecturer_in_two_classes_at_once(client, teaching, db):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    # Education gives the same person (same staff number) a class of its own.
    teaching.publish(
        "DEDU", "Education", [unit("u-edfo", "EDFO 111", ["c-ed1"], [group("g-edfo", "", [("c-ed1", 80)], "stf/9")])]
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run
    slots = _lecturer_slots(db, run["draft_id"], "STF/9")
    assert len(slots) == 4  # COSC 103 GR A and GR B, COSC 110 and EDFO 111
    for i, a in enumerate(slots):
        for b in slots[i + 1 :]:
            assert not a & b
    grid = ok(client.get(f"/api/drafts/{run['draft_id']}?view=row"))
    assert grid["draft"]["violations"] == []
    assert any(c.get("lecturer") == "Dr. Jane Otieno (FT)" for e in grid["entities"] for c in e["cells"])


def test_a_lecturer_given_more_than_the_week_is_named_before_solving(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    teaching.courses = [course(f"c{i}", "DCOMP", f"BSC.P{i}", 50) for i in range(21)]
    units = [
        unit(
            f"u{i}",
            f"COSC {200 + i}",
            [f"c{i}"],
            [group(f"g{i}", "", [(f"c{i}", 50)], "STF/1", "Dr. Busy")],
            hours=16,
            length=4,
        )
        for i in range(21)
    ]
    teaching.publish("DCOMP", "Computer Science", units)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "failed"
    reasons = run["failure"]["reasons"]
    assert any(r["rule"] == "H13" and "Dr. Busy is given 63 teaching hours" in r["message"] for r in reasons)


def test_a_lecturer_without_a_staff_number_is_known_by_name():
    by_name = {"janeotieno": "STF/9"}
    assert lecturer_identity("stf/9 ", "Anyone", by_name) == "STF/9"
    # Another group gives the name a staff number: that is who it is.
    assert lecturer_identity(None, "Dr. Jane Otieno (FT)", by_name) == "STF/9"
    assert lecturer_identity("", "jane  otieno", by_name) == "STF/9"
    assert lecturer_identity(None, "Prof. Peter Kamami (PT)", by_name) == "name:peterkamami"
    assert lecturer_identity(None, "Dr. X", by_name) is None
    assert lecturer_identity(None, None, by_name) is None


def test_a_lecturer_listed_by_name_in_two_departments_given_more_than_the_week_is_named(client, teaching):
    """Allocation documents give no staff numbers; the same person in two departments' lists is one lecturer."""
    sign_in(client)
    term_id = new_term(client)
    teaching.courses = [course(f"c{i}", "DCOMP" if i < 11 else "DEDU", f"BSC.P{i}", 50) for i in range(21)]

    def units(start: int, stop: int, name: str) -> list[dict[str, Any]]:
        return [
            unit(f"u{i}", f"COSC {200 + i}", [f"c{i}"], [group(f"g{i}", "", [(f"c{i}", 50)], None, name)])
            for i in range(start, stop)
        ]

    teaching.publish("DCOMP", "Computer Science", units(0, 11, "Dr. Jane Otieno (FT)"))
    teaching.publish("DEDU", "Education", units(11, 21, "Jane Otieno"))
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "failed"
    reasons = run["failure"]["reasons"]
    h13 = [r["message"] for r in reasons if r["rule"] == "H13"]
    assert any("Otieno" in m and "63 teaching hours" in m for m in h13), reasons


def test_a_group_known_only_by_name_never_clashes_with_the_same_lecturers_other_classes(client, teaching, db):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    # Education's allocation document names the same person, without a staff number.
    teaching.publish(
        "DEDU",
        "Education",
        [unit("u-edfo", "EDFO 111", ["c-ed1"], [group("g-edfo", "", [("c-ed1", 80)], None, "Jane Otieno")])],
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run
    edfo = {g.id for g in db.scalars(select(Group).where(Group.lecturer_name == "Jane Otieno"))}
    sessions = db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(run["draft_id"])))
    named = [set(covered(s.start_slot, s.length)) for s in sessions if s.group_id in edfo]
    slots = _lecturer_slots(db, run["draft_id"], "STF/9") + named
    assert len(slots) == 4  # COSC 103 GR A and GR B, COSC 110 and EDFO 111
    for i, a in enumerate(slots):
        for b in slots[i + 1 :]:
            assert not a & b

    # The Director moving EDFO 111 onto her COSC 103 GR A hour (another class row) is refused for her.
    grid = ok(client.get(f"/api/drafts/{run['draft_id']}?view=row"))
    cells = {
        c["unit_code"] + (" " + c["group"] if c.get("group") else ""): c for e in grid["entities"] for c in e["cells"]
    }
    edfo_cell = next(c for name, c in cells.items() if name.startswith("EDFO 111"))
    cosc_a = next(c for name, c in cells.items() if name.startswith("COSC 103") and "A" in name.split()[-1])
    moved = client.patch(
        f"/api/drafts/{run['draft_id']}/sessions/{edfo_cell['key']}",
        json={"day": cosc_a["day"], "start_time": cosc_a["start_time"]},
    )
    assert moved.status_code == 409, moved.text
    assert "H13" in {v["rule"] for v in moved.json()["error"]["details"]["violations"]}


def test_a_late_department_is_added_without_moving_published_classes(client, teaching, db):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    teaching.waiting("DEDU", "Education")
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    first = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    ok(client.post(f"/api/drafts/{first['draft_id']}/publish", json={}))
    published = {
        s.key: (s.start_slot, s.smarttt_room_id)
        for s in db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(first["draft_id"])))
    }

    # Education publishes late, with the same lecturer, and is imported.
    teaching.publish(
        "DEDU",
        "Education",
        [unit("u-edfo", "EDFO 111", ["c-ed1"], [group("g-edfo", "", [("c-ed1", 80)], "STF/9")])],
        at="2026-10-22T08:00:00+00:00",
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    resolved = ok(
        client.post(f"/api/drafts/{first['draft_id']}/resolve", json={"keep_published": True, "time_limit_s": 20})
    )
    assert resolved["status"] == "succeeded", resolved
    db.expire_all()
    after = {
        s.key: (s.start_slot, s.smarttt_room_id)
        for s in db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(resolved["draft_id"])))
    }
    assert {k: after[k] for k in published} == published
    assert "EDFO111-MAIN-1" in after
    slots = _lecturer_slots(db, resolved["draft_id"], "STF/9")
    assert len(slots) == 4 and all(not (a & b) for i, a in enumerate(slots) for b in slots[i + 1 :])


def test_keeping_published_classes_needs_a_published_timetable(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    first = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    refused = client.post(f"/api/drafts/{first['draft_id']}/resolve", json={"keep_published": True})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "NOTHING_PUBLISHED"


def test_the_published_timetable_carries_each_lecturer(client, teaching, db):
    sign_in(client)
    term_id = new_term(client)
    cs_and_ed(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    ok(client.post(f"/api/drafts/{run['draft_id']}/publish", json={}))
    publication = db.scalar(select(Publication))
    assert publication is not None and publication.payload is not None
    sessions = publication.payload["sessions"]
    assert sessions and all(s["lecturer_staff_number"] == "STF/9" for s in sessions)
    assert {s["lecturer_name"] for s in sessions} == {"Dr. Jane Otieno (FT)", "Dr. STF/9"}
    xlsx = client.get(f"/api/drafts/{run['draft_id']}/export.xlsx?view=row")
    assert xlsx.status_code == 200


def test_import_needs_a_published_department(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    teaching.waiting("DCOMP", "Computer Science")
    refused = client.post(f"/api/terms/{term_id}/departments/import")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "NOTHING_PUBLISHED"


def common_unit(teaching: FakeTeaching) -> None:
    """
    COSC 103 is a common unit: Computer Science services Commerce with it, and Business lists it for
    Commerce and Procurement, the same lecturer in both (Business has no staff number for her yet).
    Business also lists Commerce Y1S1 with a higher number. A second COSC 103 class has another lecturer.
    """
    teaching.courses = [
        course("c-bcom-cs", "DCOMP", "BCOM", 75),
        course("c-bcom-bus", "DBUS", "BCOM", 80),
        course("c-bplm", "DBUS", "BPLM", 60),
        course("c-cs1", "DCOMP", "BSC.CS", 120),
    ]
    teaching.publish(
        "DCOMP",
        "Computer Science",
        [
            unit(
                "u-cs-103",
                "COSC 103",
                ["c-bcom-cs", "c-cs1"],
                [
                    group("g-cs-a", "GR A", [("c-bcom-cs", 75)], "STF/7", "Ms. Cy Sample (FT)"),
                    group("g-cs-b", "GR B", [("c-cs1", 120)], "STF/8", "Dr. Bea Example (FT)"),
                ],
            )
        ],
    )
    teaching.publish(
        "DBUS",
        "Business",
        [
            unit(
                "u-bus-103",
                "COSC 103",
                ["c-bcom-bus", "c-bplm"],
                [group("g-bus", "", [("c-bcom-bus", 80), ("c-bplm", 60)], None)],
            ),
            unit("u-bus-101", "BCOM 101", ["c-bcom-bus"], [group("g-bus-101", "", [("c-bcom-bus", 80)], "STF/30")]),
        ],
    )
    # Business names her by name only.
    bus = next(d for d in teaching.published if d["code"] == "DBUS")
    bus["units"][0]["groups"][0]["lecturer"] = {
        "staff_number": None,
        "name": "Cy Sample (FT)",
        "employment_type": "full_time",
    }


def test_a_common_unit_with_one_lecturer_is_one_class_for_every_department(client, teaching, db):
    sign_in(client)
    term_id = new_term(client)
    common_unit(teaching)
    result = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    assert result["merged"] == [
        {"unit": "COSC 103", "lecturer": "Ms. Cy Sample (FT)", "kept_in": "DBUS", "departments": ["DBUS", "DCOMP"]}
    ]
    # One Commerce class row, with the higher number of the two departments'.
    rows = {r["label"]: r for r in ok(client.get(f"/api/terms/{term_id}/class-rows"))}
    assert sorted(rows) == ["BCOM Y1S1", "BPLM Y1S1", "BSC.CS Y1S1"]
    assert rows["BCOM Y1S1"]["student_count"] == 80

    found = ok(client.get(f"/api/terms/{term_id}/offerings"))
    assert sorted(o["unit_code"] for o in found) == ["BCOM 101", "COSC 103", "COSC 103"]  # COSC 103 for each department
    groups = [
        (g["label"], g["student_count"], g["lecturer_staff_number"], sorted(m["label"] for m in g["members"]))
        for o in found
        if o["unit_code"] == "COSC 103"
        for g in o["groups"]
    ]
    # Business's class holds Computer Science's Commerce students too (one class row, the larger number),
    # with the lecturer's staff number from Computer Science's list;
    # Computer Science keeps only its class with another lecturer.
    assert sorted(groups) == [
        ("", 140, "STF/7", ["BCOM Y1S1", "BPLM Y1S1"]),
        ("GR B", 120, "STF/8", ["BSC.CS Y1S1"]),
    ]

    # Importing again changes nothing.
    again = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    assert again["units"] == {} and again["class_rows"] == {"added": [], "changed": [], "removed": []}

    # One session a week for the common class, not one per department.
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run
    sessions = list(db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(run["draft_id"]))))
    # Business's COSC 103 (the common class) and Computer Science's other one, each with its own key.
    assert sorted(s.key.split("-")[0] for s in sessions) == ["BCOM101", "COSC103", "COSC103.DCOMP"]


def test_groups_of_one_department_or_without_a_lecturer_are_not_merged():
    from app.services.allocator_import import merge_common_groups

    published = [
        {
            "code": "DEDU",
            "units": [
                unit(
                    "u1",
                    "EDFO 112",
                    ["a"],
                    [
                        group("g1", "GR A1", [("a", 165)], None, "Eve Teacher"),
                        group("g2", "GR U", [("a", 129)], None, "Eve Teacher"),
                    ],
                )
            ],
        },
        {"code": "DCOMP", "units": [unit("u2", "EDFO 112", ["b"], [group("g3", "", [("b", 30)], None)])]},
    ]
    # Eve's two groups are Education's own split; Computer Science's class has no lecturer.
    for g in published[0]["units"][0]["groups"]:
        g["lecturer"] = {"staff_number": None, "name": "Dr. Eve Teacher (FT)"}
    published[1]["units"][0]["groups"][0]["lecturer"] = None
    assert merge_common_groups(published) == []
    assert [len(u["groups"]) for d in published for u in d["units"]] == [2, 1]


def test_two_units_under_one_code_are_timetabled_apart(client, teaching, db):
    """
    Two departments each list COSC 103 as a whole class with different lecturers, and Computer Science
    uses DIIT 0275 for two units: every one of them gets its own sessions (no key is shared).
    """
    sign_in(client)
    term_id = new_term(client)
    teaching.courses = [
        course("c-cs", "DCOMP", "BSC.CS", 60),
        course("c-dip1", "DCOMP", "DIIT", 3),
        course("c-dip2", "DCOMP", "DIIT", 5, year=2),
        course("c-bus", "DBUS", "BCOM", 80),
    ]
    cs_units = [
        unit("u-cs-103", "COSC 103", ["c-cs"], [group("g1", "", [("c-cs", 60)], "STF/1", "Ann Coder")]),
        unit("u-diit-a", "DIIT 0275", ["c-dip1"], [group("g2", "", [("c-dip1", 3)], "STF/2", "Pat Desk")]),
        unit("u-diit-b", "DIIT 0275", ["c-dip2"], [group("g3", "", [("c-dip2", 5)], "STF/2", "Pat Desk")]),
    ]
    cs_units[1]["title"] = "Desktop Applications Development"
    cs_units[2]["title"] = "Computerized Accounting"
    teaching.publish("DCOMP", "Computer Science", cs_units)
    teaching.publish(
        "DBUS",
        "Business",
        [unit("u-bus-103", "COSC 103", ["c-bus"], [group("g4", "", [("c-bus", 80)], "STF/3", "Bo Ledger")])],
    )
    result = ok(client.post(f"/api/terms/{term_id}/departments/import"))
    # DIIT 0275's two units have one lecturer, but they're different units: not merged.
    assert result["merged"] == []
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run
    keys = sorted(
        s.key for s in db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(run["draft_id"])))
    )
    assert keys == [
        "COSC103-MAIN-1",
        "COSC103.DCOMP-MAIN-1",
        "DIIT0275-MAIN-1",
        "DIIT0275.DCOMPDESKTOPAPPLI-MAIN-1",
    ]


def no_lecturers_yet(teaching: FakeTeaching) -> None:
    """Computer Science publishes with no lecturer named yet; its department has no lecturer count."""
    teaching.courses = [course("c-cs1", "DCOMP", "BSC.CS", 120), course("c-cs2", "DCOMP", "BSC.CS", 60, year=2)]
    teaching.publish(
        "DCOMP",
        "Computer Science",
        [
            unit("u-103", "COSC 103", ["c-cs1"], [group("g-103", "", [("c-cs1", 120)], None)]),
            unit("u-201", "COSC 201", ["c-cs2"], [group("g-201", "", [("c-cs2", 60)], None)]),
        ],
    )


def name_lecturer(teaching: FakeTeaching, unit_id: str, staff: str, name: str) -> None:
    for d in teaching.published:
        for u in d["units"]:
            if u["id"] == unit_id:
                u["groups"][0]["lecturer"] = {"staff_number": staff, "name": name, "employment_type": "full_time"}


def test_the_timetable_is_generated_before_lecturers_are_named(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    no_lecturers_yet(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    # A department with no lecturer count is simply not capped; classes need no lecturer to be placed.
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run


def test_a_lecturer_named_later_reaches_the_published_timetable_without_moving_anything(client, teaching, smarttt, db):
    sign_in(client)
    term_id = new_term(client)
    # SMARTTT can take the term (it creates it from its dates).
    ok(client.patch(f"/api/terms/{term_id}", json={"start_date": "2027-01-11", "end_date": "2027-04-23"}))
    no_lecturers_yet(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    ok(client.post(f"/api/drafts/{run['draft_id']}/publish", json={}))
    first = db.scalar(select(Publication).where(Publication.version == 1))
    assert first is not None and all(s["lecturer_staff_number"] is None for s in first.payload["sessions"])

    url = f"/api/integrations/attendance/terms/{term_id}/lecturers"
    assert client.post(url).status_code == 401
    key = {"X-API-Key": "test-attendance-key"}
    # Nothing named yet: nothing changes.
    assert ok(client.post(url, headers=key)) == {"updated": [], "version": None, "smarttt": None, "clashes": []}

    # Computer Science names one lecturer for both classes.
    name_lecturer(teaching, "u-103", "STF/5", "Dr. Ann Coder (FT)")
    name_lecturer(teaching, "u-201", "STF/5", "Dr. Ann Coder (FT)")
    sent_before = len(smarttt.payloads)
    result = ok(client.post(url, headers=key))
    assert result["updated"] == ["COSC 103", "COSC 201"] and result["version"] == 2
    assert result["smarttt"] == {"sent": True, "reason": None}
    db.expire_all()
    second = db.scalar(select(Publication).where(Publication.version == 2))
    assert second is not None and second.draft_id == first.draft_id
    # Same days, times and rooms; only the lecturers are new.
    strip = lambda s: {k: v for k, v in s.items() if not k.startswith("lecturer")}  # noqa: E731
    assert [strip(s) for s in second.payload["sessions"]] == [strip(s) for s in first.payload["sessions"]]
    assert {s["lecturer_staff_number"] for s in second.payload["sessions"]} == {"STF/5"}
    assert {c["lecturer"] for c in second.record} == {"Dr. Ann Coder (FT)"}
    # SMARTTT got the new version, made from the one it has.
    assert len(smarttt.payloads) == sent_before + 1
    assert smarttt.payloads[-1]["version"] == 2 and smarttt.payloads[-1]["based_on_version"] == 1
    # The solver kept COSC 103 and COSC 201 apart only for their class rows, not for a lecturer it didn't know:
    # if they now meet at once, the Director is told.
    times = [(s["day_of_week"], s["start_time"], s["end_time"]) for s in second.payload["sessions"]]
    overlap = any(a[0] == b[0] and a[1] < b[2] and b[1] < a[2] for i, a in enumerate(times) for b in times[i + 1 :])
    assert bool(result["clashes"]) == overlap

    # Asked again with nothing new: no new version.
    assert ok(client.post(url, headers=key))["version"] is None


def test_computing_classes_take_the_lab_while_its_hours_last(client, teaching, db):
    """
    One lab (60 hours a week) and 20 COSC classes of 3 hours (60): the run doesn't fail; the classes with
    practicals get the lab first, then those with a known size, and the rest go to lecture halls.
    """
    sign_in(client)
    term_id = new_term(client)
    ok(
        client.post(
            "/api/rooms/bulk",
            json={"rows": [{"code": "LAB 1", "building": "LAB", "capacity": "60", "room_type": "Lab"}]},
        )
    )
    teaching.courses = [course(f"c{i}", "DCOMP", f"BSC.CS{i}", 0 if i >= 16 else 40) for i in range(20)]
    units = [
        unit(
            f"u{i}",
            f"COSC {100 + i}",
            [f"c{i}"],
            [
                group(
                    f"g{i}",
                    "",
                    [(f"c{i}", 0 if i >= 16 else 40)],
                    f"STF/{i}",
                    f"Lect Number{i}",
                    practical_hours=30 if i < 6 else 0,
                )
            ],
            hours=4,
            length=2,
        )
        for i in range(20)
    ]
    teaching.publish("DCOMP", "Computer Science", units)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 30}))
    assert run["status"] == "succeeded", run
    lab = ok(client.get("/api/rooms"))
    lab_id = next(r["id"] for r in (lab["rooms"] if isinstance(lab, dict) else lab) if r["code"] == "LAB 1")
    in_lab = sorted(
        {
            s.key.split("-")[0]
            for s in db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(run["draft_id"])))
            if str(s.smarttt_room_id) == str(lab_id)
        }
    )
    # 75% of 60 hours is 45: fifteen 3-hour classes. The six with practicals, then nine with a known size.
    assert in_lab == [f"COSC{100 + i}" for i in range(15)]


def test_a_letter_only_bed_group_is_its_combination_classes(client, teaching):
    """
    Education lists B.Ed (Science) Y1S1 group C as its subject combinations (BED.MATH/PHYS and
    BED.BIO/CHEM, sub-class C); Physical Sciences lists the same group by its letter only. Its MATH
    unit goes to the combination taking Mathematics, its students with it; a unit of no known
    subject, or one no combination of the group takes, stays with the letter-only class.
    """
    sign_in(client)
    term_id = new_term(client)

    def sub(c: dict[str, Any], letter: str) -> dict[str, Any]:
        return {**c, "sub_class": letter, "label": f"{c['label']} ({letter})"}

    teaching.courses = [
        sub(course("c-mp", "DEDU", "BED.MATH/PHYS", 60), "C"),
        sub(course("c-bc", "DEDU", "BED.BIO/CHEM", 40), "C"),
        sub(course("c-plain", "DBSC", "BACHELOR OF EDUCATION (SCIENCE)", 100), "C"),
    ]
    teaching.publish(
        "DEDU",
        "Education",
        [
            unit(
                "u-edfo", "EDFO 112", ["c-mp", "c-bc"], [group("g-edfo", "GR C", [("c-mp", 60), ("c-bc", 40)], "STF/1")]
            )
        ],
    )
    teaching.publish(
        "DBSC",
        "Physical Sciences",
        [
            unit("u-math", "MATH 121", ["c-plain"], [group("g-math", "GR C", [("c-plain", 100)], "STF/2")]),
            unit("u-sci", "SCED 101", ["c-plain"], [group("g-sci", "GR C", [("c-plain", 100)], "STF/3")]),
            unit("u-geo", "GEOG 101", ["c-plain"], [group("g-geo", "GR C", [("c-plain", 100)], "STF/4")]),
        ],
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    members = {
        o["unit_code"]: sorted((m["label"], m["students"]) for g in o["groups"] for m in g["members"])
        for o in ok(client.get(f"/api/terms/{term_id}/offerings"))
    }
    assert members["MATH 121"] == [("BED.MATH/PHYS Y1S1 (C)", 100)]
    assert members["SCED 101"] == [("BACHELOR OF EDUCATION (SCIENCE) Y1S1 (C)", 100)]
    assert members["GEOG 101"] == [("BACHELOR OF EDUCATION (SCIENCE) Y1S1 (C)", 100)]
    assert members["EDFO 112"] == [("BED.BIO/CHEM Y1S1 (C)", 40), ("BED.MATH/PHYS Y1S1 (C)", 60)]


def test_a_class_with_0_students_in_a_group_is_kept_free_and_not_counted(client, teaching, db):
    """B.A. Y4S2's common unit: the class with its number, its English option class with 0."""
    sign_in(client)
    term_id = new_term(client)
    teaching.courses = [
        course("c-ba", "DHUM", "BACHELOR OF ARTS", 125, year=4),
        {**course("c-engl", "DHUM", "BACHELOR OF ARTS", 40, year=4), "sub_class": "ENGL"},
    ]
    teaching.publish(
        "DHUM",
        "Humanities",
        [
            unit(
                "u-cosl", "COSL 423", ["c-ba", "c-engl"], [group("g-cosl", "", [("c-ba", 125), ("c-engl", 0)], "STF/1")]
            ),
            unit("u-engl", "ENGL 417", ["c-engl"], [group("g-engl", "", [("c-engl", 40)], "STF/2")]),
        ],
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    found = {o["unit_code"]: o["groups"][0] for o in ok(client.get(f"/api/terms/{term_id}/offerings"))}
    assert found["COSL 423"]["student_count"] == 125
    assert sorted((m["label"], m["students"]) for m in found["COSL 423"]["members"]) == [
        ("BACHELOR OF ARTS Y4S1", 125),
        ("BACHELOR OF ARTS Y4S1 (ENGL)", 0),
    ]
    # Both classes' weeks hold the common unit: the solver never puts English at that time.
    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 20}))
    assert run["status"] == "succeeded", run
    sessions = {
        s.key.split("-")[0]: s
        for s in db.scalars(select(DraftSession).where(DraftSession.draft_id == uuid.UUID(run["draft_id"])))
    }
    assert set(sessions) == {"COSL423", "ENGL417"}
    a, b = sessions["COSL423"], sessions["ENGL417"]
    assert not set(covered(a.start_slot, a.length)) & set(covered(b.start_slot, b.length))


def test_a_classs_choose_one_electives_keep_their_list(client, teaching):
    """
    Education lists B.Ed Science Y3S2's Physics electives under "ELECTIVES: CHOOSE ONE": Attendance
    sends the class's list with each of them, kept on the class row's place in each group so the
    solver may teach the list's units at one time for it. A unit the whole class takes has none.
    """
    sign_in(client)
    term_id = new_term(client)
    teaching.courses = [{**course("c-mp", "DEDU", "BED.MATH/PHYS", 40, year=3), "sub_class": "G"}]

    def listed(g: dict[str, Any]) -> dict[str, Any]:
        return {**g, "members": [{**m, "elective": "d5c75|option|PHYS|3"} for m in g["members"]]}

    teaching.publish(
        "DEDU",
        "Education",
        [
            unit("u-372", "PHYS 372", ["c-mp"], [listed(group("g-372", "GR A", [("c-mp", 40)], "STF/1"))]),
            unit("u-362", "PHYS 362", ["c-mp"], [listed(group("g-362", "", [("c-mp", 40)], None))]),
            unit("u-321", "EDCI 321", ["c-mp"], [group("g-321", "GR G", [("c-mp", 40)], "STF/2")]),
        ],
    )
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    lists = {
        o["unit_code"]: sorted({m["elective"] for g in o["groups"] for m in g["members"]}, key=str)
        for o in ok(client.get(f"/api/terms/{term_id}/offerings"))
    }
    assert lists == {"PHYS 372": ["d5c75|option|PHYS|3"], "PHYS 362": ["d5c75|option|PHYS|3"], "EDCI 321": [None]}
