"""Испорченные строки журнала не должны ломать сводку и недельный отчёт."""

from datetime import date, datetime

import pytest

from app.config import Settings
from app.core import Event
from app.report import summary, week
from app.storage import Storage


def make_store(tmp_path):
    return Storage(tmp_path / "test.sqlite3")


def test_summary_and_week_skip_damaged_activity_rows(tmp_path):
    db = make_store(tmp_path)
    db.add_active(datetime(2026, 10, 25, 9, 30), 1800)
    db.db.executemany(
        "INSERT INTO activity (minute, secs) VALUES (?, ?)",
        [
            ("2026-10-25T10:0x", 600),  # минута не разбирается: строка пропускается
            ("2026-10-25T11:00", "abc"),  # secs не число: строка пропускается
        ],
    )
    db.db.commit()
    assert summary(db, date(2026, 10, 25), Settings()).active_h == 0.5
    assert dict(week(db, date(2026, 10, 25), Settings(), days=1)) == {date(2026, 10, 25): 0.5}
    db.close()


@pytest.mark.parametrize("stretch", ["abc", None, float("inf"), pytest.param(10 ** 400, id="400-digit-int")])
def test_summary_skips_stretch_that_is_not_a_finite_number(tmp_path, stretch):
    db = make_store(tmp_path)
    db.log([
        Event("water_drunk", datetime(2026, 10, 25, 10, 0), {"stretch_s": stretch}),  # длительность не читается, событие считается
        Event("idle_break", datetime(2026, 10, 25, 12, 0), {"stretch_s": 5400}),
    ])
    result = summary(db, date(2026, 10, 25), Settings())
    assert (result.water, result.longest_min) == (1, 90)
    db.close()
