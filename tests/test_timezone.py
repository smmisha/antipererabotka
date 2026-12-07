"""Часовой пояс и перевод часов на летнее время: расписание идёт по местным часам, а отсчёты не растягиваются."""

from datetime import datetime, timedelta, timezone

import pytest

from app import runtime, winapi
from app.config import Settings
from app.core import Core, flash_code, flash_window
from app.runtime import Runtime

NORMAL = Settings()
HOUR = timedelta(hours=1)


class Clock:
    """Опрос раз в секунду: местное время и часы системы (UTC) идут вместе, кроме сдвига местного времени."""

    def __init__(self, core, now):
        self.core, self.now, self.ticks, self.wall = core, now, 10_000, 1_700_000_000.0
        self.events = core.tick(now, 0.0, self.ticks, self.wall)

    def run(self, seconds, shift=timedelta(0), idle=0.0):
        events = []
        for step in range(seconds):
            self.now += timedelta(seconds=1) + (shift if step == 0 else timedelta(0))
            self.ticks += 1000
            self.wall += 1
            events += self.core.tick(self.now, idle, self.ticks, self.wall)
        return events


@pytest.mark.parametrize("shift", [HOUR, -HOUR, timedelta(hours=3, minutes=45)])  # все три остаются внутри ночи
def test_emergency_wait_keeps_its_real_length(shift):
    clock = Clock(Core(Settings(emergency_wait_min=60), datetime(2026, 3, 29, 3, 0)), datetime(2026, 3, 29, 3, 0))
    assert clock.core.submit(clock.now, clock.wall, clock.core.emergency_code, None) == ""
    clock.run(60)
    left = clock.core.wait_until - clock.now
    clock.run(1, shift)
    assert clock.core.wait_until - clock.now == left - timedelta(seconds=1)
    assert clock.core.lock_visible


def test_unlock_time_survives_the_spring_switch():
    s = NORMAL
    clock = Clock(Core(s, datetime(2026, 3, 29, 2, 30)), datetime(2026, 3, 29, 2, 30))
    secret = "ab" * 32
    assert clock.core.submit(clock.now, clock.wall, flash_code(secret, flash_window(clock.wall, 120), 40), secret) == ""
    clock.run(1)
    assert not clock.core.lock_visible
    clock.run(5 * 60)
    events = clock.run(10 * 60, HOUR)  # часы прыгнули на час вперёд
    assert "clock_change" not in [e.kind for e in events]
    assert not clock.core.lock_visible  # из 30 минут прошло 15
    clock.run(16 * 60)
    assert clock.core.lock_visible


def test_snoozed_break_comes_back_after_ten_real_minutes():
    clock = Clock(Core(NORMAL, datetime(2026, 10, 25, 12, 0)), datetime(2026, 10, 25, 12, 0))
    clock.run(3600 + 300)  # перерыв и пять минут до кнопок
    assert clock.core.break_visible
    assert clock.core.snooze(clock.now)
    clock.run(60)
    clock.run(60, -HOUR)  # осенний перевод: без поправки перерыв ждал бы ещё час
    assert not clock.core.break_visible
    clock.run(9 * 60)
    assert clock.core.break_visible


class Journal:
    def __init__(self):
        self.events = []

    def log(self, events):
        self.events.extend(events)


class FixedNow(datetime):
    value = datetime(2026, 12, 6, 14, 0)

    @classmethod
    def now(cls, tz=None):
        return cls.value


@pytest.fixture
def zones(monkeypatch):
    """Runtime без окон: пояс Windows и часы подставные."""
    state = {"zone": "FLE Standard Time", "refreshed": 0}
    monkeypatch.setattr(winapi, "time_zone", lambda: state["zone"])
    monkeypatch.setattr(winapi, "refresh_time_zone", lambda: state.update(refreshed=state["refreshed"] + 1))
    monkeypatch.setattr(runtime, "datetime", FixedNow)
    FixedNow.value = datetime(2026, 12, 6, 14, 0)
    rt = Runtime.__new__(Runtime)
    rt._zone = "FLE Standard Time"
    rt.core = Core(NORMAL, FixedNow.value)
    rt.storage = Journal()
    return rt, state


def test_new_zone_is_read_during_the_day(zones):
    rt, state = zones
    rt._follow_time_zone()
    assert state["refreshed"] == 0
    state["zone"] = "Eastern Standard Time"
    rt._follow_time_zone()
    rt._follow_time_zone()
    assert state["refreshed"] == 1
    assert [(e.kind, e.payload) for e in rt.storage.events] == [
        ("timezone_changed", {"from": "FLE Standard Time", "to": "Eastern Standard Time"})
    ]


def test_new_zone_waits_for_the_morning_during_the_night(zones):
    rt, state = zones
    FixedNow.value = datetime(2026, 12, 7, 3, 0)
    state["zone"] = "Eastern Standard Time"
    rt._follow_time_zone()
    assert (state["refreshed"], rt.storage.events) == (0, [])
    FixedNow.value = datetime(2026, 12, 7, 8, 0)
    rt._follow_time_zone()
    assert state["refreshed"] == 1


def test_unknown_zone_is_ignored(zones):
    rt, state = zones
    state["zone"] = ""
    rt._follow_time_zone()
    assert (state["refreshed"], rt._zone, rt.storage.events) == (0, "FLE Standard Time", [])


def test_windows_zone_can_be_read():
    assert winapi.time_zone()


def test_refresh_makes_python_read_the_zone_again(monkeypatch):
    """Без _tzset Python держит пояс, прочитанный при запуске."""

    def offset_hours():
        return round((datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds() / 3600)

    usual = offset_hours()
    monkeypatch.setenv("TZ", "AAA-14")  # UTC+14: такой смещённый пояс не совпадёт с поясом машины
    try:
        winapi.refresh_time_zone()
        assert offset_hours() == 14
    finally:
        monkeypatch.delenv("TZ")
        winapi.refresh_time_zone()
    assert offset_hours() == usual
