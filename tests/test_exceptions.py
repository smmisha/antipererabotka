"""Программы, которым нельзя мешать: перерыв, ночная блокировка и ночное действие ждут, пока такая программа используется."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.config import Settings
from app.core import Core, Event, bypass_event
from app.storage import Storage
from test_power import AWAKE, LOCK, MORNING, SHUTDOWN, SLEEP, Night, at

DAY = datetime(2026, 10, 26, 14, 0)
QUIET = timedelta(seconds=120)  # минута тишины и минута предупреждения


def payloads(night: Night, kind: str) -> list[tuple[datetime, dict]]:
    return [(e.at, e.payload) for e in night.events if e.kind == kind]


def day(minutes: int = 5, **changes) -> Night:
    """День с 14:00: человек всё время работает, перерыв должен быть через minutes минут."""
    night = Night(Settings(break_interval_min=minutes, **changes), start=DAY)
    night.typing = True
    return night


# Перерыв

def test_break_waits_for_the_program_and_comes_after_a_warning():
    night = day()
    night.program = "Zoom.exe"
    night.run(DAY + timedelta(minutes=8))
    assert not night.core.break_visible and night.core.held_program == "Zoom.exe"
    night.program = ""
    night.run(DAY + timedelta(minutes=9, seconds=-1))
    assert not night.core.warning_visible
    night.run(DAY + timedelta(minutes=9))
    assert night.core.warning_visible
    assert night.core.lock_returns_in(night.now) == 60
    night.run(DAY + timedelta(minutes=10))
    assert night.core.break_visible and not night.core.warning_visible and night.core.held_program == ""
    assert payloads(night, "break_postponed") == [(DAY + timedelta(minutes=5, seconds=1), {"reason": "program", "program": "Zoom.exe"})]
    assert payloads(night, "lock_warning") == [(DAY + timedelta(minutes=9), {"method": "program"})]
    assert night.times("break_shown") == [DAY + timedelta(minutes=10)]
    assert night.times("exception_start") == []  # это событие только про ночную блокировку


def test_break_on_screen_goes_away_and_returns_with_the_same_active_time():
    night = day()
    night.run(DAY + timedelta(minutes=6))
    assert night.core.break_visible
    active = night.core.active_s
    night.typing = False
    night.program = "Zoom.exe"
    night.run(DAY + timedelta(minutes=26))  # двадцать минут слушает и ничего не трогает
    assert not night.core.break_visible
    assert night.core.active_s >= active  # простой счётчик не сбросил
    assert night.times("idle_break") == []
    night.program = ""
    night.run(night.now + QUIET)
    assert night.core.break_visible


def test_no_warning_when_nothing_is_waiting():
    night = day(60)
    night.program = "Zoom.exe"
    night.run(DAY + timedelta(minutes=3))
    night.program = ""
    night.run(DAY + timedelta(minutes=10))
    assert night.times("lock_warning") == [] and night.times("break_postponed") == []


def test_no_warning_while_another_call_still_holds_the_break():
    """Программа из списка замолчала, а звонок в другой идёт: перерыва не будет, и предупреждать не о чем."""
    night = day()
    night.program, night.call = "Zoom.exe", True
    night.run(DAY + timedelta(minutes=8))
    night.program = ""
    night.run(DAY + timedelta(minutes=20))
    assert not night.core.break_visible and night.times("lock_warning") == []
    night.call = False
    night.run(night.now + timedelta(seconds=1))
    assert night.core.break_visible


# Ночная блокировка

def test_program_in_the_last_minute_hides_the_lock_and_restarts_the_whole_delay():
    night = Night(SHUTDOWN)
    night.run(at(9, 29))
    night.program = "Zoom.exe"
    night.run(at(30))
    night.program = ""
    night.run(at(45))
    assert payloads(night, "exception_start") == [(at(9, 30), {"program": "Zoom.exe", "reason": "mic"})]
    assert payloads(night, "lock_warning") == [(at(31), {"method": "program"})]
    assert payloads(night, "exception_end") == [(at(32), {"program": "Zoom.exe"})]
    assert night.screen[1:4] == [(LOCK, True), (at(9, 30), False), (at(32), True)]
    assert night.times("power_request") == [at(42)]
    assert night.times("night_lock_start") == [LOCK]


@pytest.mark.parametrize("settings", [SLEEP, SHUTDOWN, AWAKE])
def test_nothing_happens_to_the_computer_during_a_hold(settings):
    night = Night(settings, start=at(-5))
    night.program = "Zoom.exe"
    night.run(at(300))
    assert not night.core.lock_visible and night.core.power_left(night.now) is None
    assert night.sleeps == [] and night.times("power_request") == []
    assert night.core.cancel_power(night.now) == []


def test_lock_that_is_due_during_a_hold_waits():
    night = Night(SLEEP, start=at(-1))
    night.program = "Zoom.exe"
    night.run(at(3))
    assert payloads(night, "exception_start") == [(LOCK, {"program": "Zoom.exe", "reason": "mic"})]
    assert night.times("night_lock_start") == []
    night.program = ""
    night.run(at(6))
    assert night.times("night_lock_start") == [at(5)]


def test_every_signal_refills_the_hold_and_warns_again():
    night = Night()
    night.run(at(1))
    for minute in (2, 4):
        night.program = "Zoom.exe"
        night.run(at(minute))
        night.program = ""
        night.run(at(minute, 90))  # связь порвалась на полторы минуты: предупреждение уже на экране
        assert night.core.warning_visible and not night.core.lock_visible
    night.program = "Zoom.exe"
    night.run(at(5, 31))
    assert not night.core.warning_visible
    assert night.times("lock_warning") == [at(3), at(5)]
    assert len(night.times("exception_start")) == 1 and night.times("exception_end") == []


def test_closed_warning_stays_closed():
    night = Night()
    night.program = "Zoom.exe"
    night.run(at(5))
    night.program = ""
    night.run(at(6, 10))
    night.core.dismiss_warning()
    night.run(at(6, 59))
    assert not night.core.warning_visible and len(night.times("lock_warning")) == 1


def test_waking_clears_the_hold():
    night = Night()
    night.program = "Zoom.exe"
    night.run(at(5))
    night.program = ""
    night.pass_asleep(3600)
    night.tick()
    assert night.core.lock_visible and night.core.held_program == ""


def test_program_still_in_use_after_waking_holds_again():
    night = Night()
    night.program = "Zoom.exe"
    night.run(at(5))
    night.pass_asleep(3600)
    night.tick()
    assert not night.core.lock_visible and night.core.lock_returns_in(night.now) == 120


@pytest.mark.parametrize("seconds", [3600, -3600])
def test_clock_and_zone_changes_do_not_stretch_the_hold(seconds):
    for zone in (False, True):
        night = Night(SLEEP, start=at(120))
        night.program = "Zoom.exe"
        night.run(at(125))
        night.program = ""
        night.run(at(125, 30))
        night.move_clock(seconds)
        if zone:
            night.wall -= seconds  # сменился пояс: местное время прыгнуло, UTC идёт ровно
        night.tick()
        assert night.core.lock_returns_in(night.now) == 90
        night.run(night.now + timedelta(seconds=89))
        assert not night.core.lock_visible
        night.run(night.now + timedelta(seconds=1))
        assert night.core.lock_visible


def test_unknown_state_drains_the_hold_and_keeps_a_shown_lock():
    night = Night(replace(SLEEP, allowed_programs=("Zoom.exe",)))
    night.run(at(1))
    night.known = False
    night.run(at(30))
    assert night.core.lock_visible
    night.known, night.program = True, "Zoom.exe"
    night.run(at(31))
    night.known, night.program = False, ""
    night.run(at(33))
    assert night.core.lock_visible


def test_unlock_and_program_together_the_lock_returns_after_both():
    """Код открыл экран до 02:32. Программа кончилась раньше: ждём разблокировку. Кончилась позже: ждём программу."""
    settings = replace(SLEEP, emergency_wait_min=1, unlock_min=30)
    for last_signal, back in ((at(20), at(32)), (at(31), at(33)), (at(40), at(42))):
        night = Night(settings)
        night.run(at(1))
        night.accept_code()
        night.run(at(3))
        night.program = "Zoom.exe"
        night.run(last_signal)
        assert not night.core.warning_visible
        night.program = ""
        night.run(at(50))
        assert night.screen[1:] == [(LOCK, True), (at(2), False), (back, True)]
        assert night.times("lock_warning") == [back - timedelta(minutes=1)]


def test_ai_mode_ends_with_the_hold_without_sleep_and_may_start_again():
    night = Night(SLEEP, start=at(-10))
    night.ai = True
    night.run(at(-9))
    night.core.set_ai_request(True, night.now)
    night.run(at(5))
    assert night.core.ai_mode
    night.program = "Zoom.exe"
    night.run(at(20))
    assert payloads(night, "ai_mode_end") == [(at(5, 1), {"reason": "exception"})]
    assert not night.core.ai_mode and night.sleeps == []
    night.program = ""
    night.run(at(40))
    assert night.core.lock_visible and night.core.ai_mode
    assert night.times("ai_mode_start") == [LOCK, at(22)] and night.sleeps == []


def test_morning_ends_the_hold():
    night = Night(SLEEP, start=at(350))
    night.program = "Zoom.exe"
    night.run(MORNING + timedelta(minutes=5))
    assert night.times("exception_end") == [MORNING] and night.times("night_lock_end") == []
    assert not night.core.break_visible and not night.core.warning_visible


# Окна отчёта

def test_report_windows_wait_for_the_program_and_keep_their_marks():
    night = Night(SLEEP, start=at(-20))
    night.program = "Zoom.exe"
    night.run(at(-8))
    assert not night.core.report_open and night.times("report_shown") == []
    night.core.open_report()  # статистику из трея открыть можно
    night.run(at(-7, -30))
    assert night.core.report_open
    night.core.report_closed()
    night.program = ""
    night.run(at(-5, -30))
    assert night.times("report_shown") == [at(-5, -30)] and night.core.report_open
    night.run(at(0))
    assert night.times("reminder_shown") == [at(-5)] and night.times("final_warning_shown") == [at(-1)]


def test_report_is_not_shown_late_when_the_program_ends_after_the_lock_time():
    night = Night(SLEEP, start=at(-20))
    night.program = "Zoom.exe"
    night.run(at(3))
    night.program = ""
    night.run(at(10))
    assert night.core.lock_visible and not night.core.report_open
    assert [night.times(k) for k in ("report_shown", "reminder_shown", "final_warning_shown")] == [[], [], []]


# Журнал

def test_crash_during_a_hold_is_not_a_bypass(tmp_path):
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.beat(at(5), "night", 0.0)
    assert not storage.ended_since(at(5))
    storage.log([Event("exception_start", at(5, 10), {"program": "Zoom.exe", "reason": "mic"})])
    assert storage.ended_since(at(5))
    assert bypass_event(at(6), "night", storage.ended_since(at(5))) is None


def test_old_calls_of_tick_still_work():
    core = Core(SLEEP, LOCK)
    core.tick(LOCK, 0.0, 1000, 1e9)
    assert core.lock_visible and core.held_program == "" and core.lock_returns_in(LOCK) == 0
