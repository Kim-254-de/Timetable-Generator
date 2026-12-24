"""Migration 0016 renumbers stored slots from the 5 x 12 grid to the 6 x 15 one: each keeps its day and hour."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.solver.model import slot

PATH = Path(__file__).parents[1] / "alembic" / "versions" / "0016_evening_and_saturday.py"
spec = importlib.util.spec_from_file_location("m0016", PATH)
m0016 = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
spec.loader.exec_module(m0016)  # type: ignore[union-attr]


def _old(day: int, hour: int) -> int:
    return day * 12 + hour - 7


def test_slots_keep_their_day_and_hour() -> None:
    for day in range(5):
        for hour in range(7, 19):
            assert m0016._up(_old(day, hour)) == slot(day, hour)
            assert m0016._down(slot(day, hour)) == _old(day, hour)
    assert m0016._down(slot(5, 9)) is None  # Saturday has no place in the old grid
    assert m0016._down(slot(0, 20)) is None


def test_stored_slots_are_renumbered_and_back() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        for ddl in (
            "CREATE TABLE rooms (id TEXT, unavailable TEXT)",
            "CREATE TABLE class_rows (id TEXT, unavailable TEXT)",
            "CREATE TABLE draft_sessions (id TEXT, start_slot INTEGER)",
            "CREATE TABLE snapshots (id TEXT, data TEXT)",
            "CREATE TABLE publications (id TEXT, record TEXT)",
        ):
            conn.execute(sa.text(ddl))
        friday_18, tuesday_9 = _old(4, 18), _old(1, 9)
        conn.execute(sa.text("INSERT INTO rooms VALUES ('r', :u)"), {"u": json.dumps([friday_18])})
        conn.execute(sa.text("INSERT INTO class_rows VALUES ('c', :u)"), {"u": json.dumps([tuesday_9, 0])})
        conn.execute(sa.text("INSERT INTO class_rows VALUES ('e', '[]')"))
        conn.execute(sa.text("INSERT INTO draft_sessions VALUES ('s', :t)"), {"t": tuesday_9})
        snapshot = {"rooms": [{"id": "r", "unavailable": [friday_18]}]}
        conn.execute(sa.text("INSERT INTO snapshots VALUES ('n', :d)"), {"d": json.dumps(snapshot)})
        record = [{"key": "k", "day": "TUE", "start_time": "09:00", "start_slot": tuesday_9}]
        conn.execute(sa.text("INSERT INTO publications VALUES ('p', :r)"), {"r": json.dumps(record)})

        def run(convert) -> None:  # type: ignore[no-untyped-def]
            with Operations.context(MigrationContext.configure(conn)):
                m0016._renumber(convert)

        run(lambda t: m0016._up(t) if 0 <= t < m0016.OLD_SLOTS else t)

        def one(sql: str):  # type: ignore[no-untyped-def]
            return conn.execute(sa.text(sql)).scalar_one()

        assert json.loads(one("SELECT unavailable FROM rooms")) == [slot(4, 18)]
        assert json.loads(one("SELECT unavailable FROM class_rows WHERE id = 'c'")) == [slot(0, 7), slot(1, 9)]
        assert one("SELECT start_slot FROM draft_sessions") == slot(1, 9)
        assert json.loads(one("SELECT data FROM snapshots"))["rooms"][0]["unavailable"] == [slot(4, 18)]
        assert json.loads(one("SELECT record FROM publications"))[0]["start_slot"] == slot(1, 9)

        run(m0016._down)
        assert one("SELECT start_slot FROM draft_sessions") == tuesday_9
        assert json.loads(one("SELECT unavailable FROM rooms")) == [friday_18]
