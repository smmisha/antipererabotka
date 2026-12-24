"""Напоминание встать, пока перерыв или ночную блокировку держит программа или звонок."""

from datetime import datetime, timedelta

import pytest

from app import runtime, winapi
from app.config import Config, Settings
from app.core import CARD_OPEN_S, Core
from app.report import summary
from app.runtime import Runtime, _minutes
from app.storage import Storage
from app.texts import TEXTS
from app.ui_card import Card
from test_exceptions import DAY, day, payloads
from test_power import AWAKE, Night, at

DUE = DAY + timedelta(minutes=5, seconds=1)
S = timedelta(seconds=1)


def held(**changes) -> Night:
    """Zoom открыт с начала дня, перерыв только что наступил."""
    night = day(**changes)
    night.program = "Zoom.exe"
    night.run(DUE)
    return night


def walk(night: Night) -> None:
    night.events += night.core.remind_go(night.now)
    night.typing = False


def test_card_appears_instead_of_the_break_and_folds_when_ignored():
    night = held()
    assert night.core.card == "due" and not night.core.break_visible
    assert payloads(night, "break_reminder") == [(DUE, {"reason": "program", "program": "Zoom.exe", "again": False})]
    assert night.core.heartbeat_state() == "ok"
    night.run(night.now + timedelta(seconds=CARD_OPEN_S + 1))
    assert night.core.card == "strip"


def test_walk_counts_the_break_and_asks_about_water():
    night = held()
    walk(night)
    night.run(night.now + timedelta(seconds=299))
    assert night.core.card == "walk"
    night.run(night.now + S)
    assert night.core.card == "done"
    assert night.times("break_done") == [night.now] and night.times("break_shown") == []
    night.events += night.core.remind_water(night.now, True)
    assert night.core.card == "" and payloads(night, "water_drunk") == [(night.now, {"reminder": True})]
    night.program = ""
    night.run(night.now + timedelta(minutes=4))
    assert night.times("break_shown") == [] and night.times("lock_warning") == []


def test_program_that_goes_quiet_during_the_walk_does_not_lock_the_screen():
    """Zoom без звука держит перерыв только пока человек в его окне: за пять минут ходьбы срок ожидания кончится."""
    night = held()
    walk(night)
    night.program = ""
    night.run(night.now + timedelta(minutes=5))
    assert night.core.card == "done"
    assert night.times("lock_warning") == [] and night.times("break_shown") == [] and night.times("idle_break") == []
    assert payloads(night, "break_done")[0][1] == {"reason": "program", "program": "Zoom.exe", "stretch_s": 601}


def test_call_that_ends_during_the_walk_does_not_lock_the_screen():
    night = day()
    night.call = True
    night.run(DUE)
    walk(night)
    night.run(night.now + timedelta(minutes=2))
    night.call = False
    night.run(night.now + timedelta(minutes=3))
    assert night.core.card == "done" and night.times("break_shown") == []
    assert payloads(night, "break_done")[0][1]["reason"] == "call"


def test_input_stops_the_countdown_but_the_first_seconds_are_free():
    night = held()
    walk(night)
    night.typing = True
    night.run(night.now + timedelta(seconds=8))
    night.typing = False
    night.run(night.now + timedelta(seconds=112))
    assert night.core.card == "walk"
    night.typing = True
    night.run(night.now + S)
    assert night.core.card == "due" and night.times("break_done") == []
    left = night.core.walk_left
    assert left == pytest.approx(179, abs=1)
    walk(night)
    night.run(night.now + timedelta(seconds=left + 1))
    assert night.core.card == "done"  # пройденное не пропало


def test_break_after_an_interrupted_walk_lasts_only_what_is_left():
    night = held()
    walk(night)
    night.program = ""
    night.run(night.now + timedelta(minutes=3))
    night.typing = True
    night.run(night.now + 2 * S)
    assert night.core.break_visible and night.core.card == ""
    assert night.core.break_wait_left(night.now) == pytest.approx(119, abs=3)


def test_only_one_snooze_and_no_snooze_on_the_break_after_the_program():
    night = held()
    night.events += night.core.remind_later(night.now)
    assert night.core.card == "" and len(night.times("break_snoozed")) == 1
    assert night.core.remind_later(night.now) == []
    night.run(night.now + timedelta(minutes=10) - S)
    assert night.core.card == ""
    night.run(night.now + 2 * S)
    assert night.core.card == "again"
    assert night.core.remind_later(night.now) == []
    night.core.remind_fold()
    assert night.core.card == "strip"
    night.program = ""
    night.run(night.now + timedelta(minutes=2))
    assert night.core.break_visible and len(night.times("lock_warning")) == 1
    night.run(night.now + timedelta(minutes=6))
    assert not night.core.snooze_available(night.now)


def test_program_closed_during_the_snooze_warns_and_then_locks():
    night = held()
    night.events += night.core.remind_later(night.now)
    night.program = ""
    night.run(night.now + timedelta(minutes=2))
    assert len(night.times("lock_warning")) == 1 and night.core.break_visible


def test_microphone_blip_keeps_the_snooze():
    night = day()
    night.call = True
    night.run(DUE + 10 * S)
    night.call = False
    night.run(night.now + timedelta(minutes=6))
    assert night.core.break_visible and night.core.snooze_available(night.now)


def test_call_that_hides_the_break_gets_a_card_only_after_a_minute():
    night = day()
    night.run(DUE)
    assert night.core.break_visible
    night.call = True
    night.run(night.now + timedelta(seconds=55))
    assert night.core.card == ""
    night.run(night.now + timedelta(seconds=10))
    assert night.core.card == "due"


def test_minutes_without_a_break_grow_for_a_silent_listener():
    night = held()
    night.typing = False
    night.run(night.now + timedelta(minutes=30))
    assert night.core.active_s < 8 * 60
    assert night.core.stretch_s == pytest.approx(35 * 60, abs=3)


def test_water_is_asked_once_more_and_then_left_alone():
    night = held(snooze_min=1)
    walk(night)
    night.run(night.now + timedelta(minutes=5))
    assert night.core.remind_water(night.now, False) == [] and night.core.card == ""
    night.run(night.now + timedelta(minutes=1))
    assert night.core.card == "water"
    night.core.remind_water(night.now, False)
    night.run(night.now + timedelta(minutes=3))
    assert night.core.card == "" and night.times("water_drunk") == []


def test_next_break_replaces_the_water_question():
    night = held()
    walk(night)
    night.run(night.now + timedelta(minutes=5))
    night.typing = True
    night.run(night.now + timedelta(minutes=5, seconds=2))
    assert night.core.card == "due"


def test_buttons_do_nothing_without_their_card():
    core = Core(Settings(), DAY)
    assert core.remind_go(DAY) == core.remind_later(DAY) == core.remind_water(DAY, True) == []
    core.remind_fold()
    assert core.remind_ok(DAY) == []
    assert core.card == ""


# Ночь

def test_sleep_reminder_repeats_every_half_hour_until_the_program_ends():
    night = Night(AWAKE, start=at(-5))
    night.program = "Zoom.exe"
    night.run(at(0, 1))
    assert night.core.card == "night"
    night.core.remind_ok(night.now)
    night.run(at(29))
    assert night.core.card == ""
    night.run(at(31))
    assert night.core.card == "night" and len(night.times("night_reminder")) == 2
    night.program = ""
    night.run(at(34))
    assert night.core.lock_visible and night.core.card == ""


def test_night_ends_the_walk():
    night = Night(Settings(break_interval_min=5), start=at(-21))
    night.typing = True
    night.program = "Zoom.exe"
    night.run(at(-15.5))
    walk(night)
    night.run(at(-14))
    assert night.core.card == "" and night.times("break_done") == []


# Журнал и окно

def test_report_counts_reminders_and_breaks(tmp_path):
    night = held()
    walk(night)
    night.run(night.now + timedelta(minutes=5))
    store = Storage(tmp_path / "journal.sqlite3")
    store.log(night.events + night.core.remind_water(night.now, True))
    result = summary(store, DAY.date(), Settings())
    assert (result.reminders, result.walks, result.water, result.longest_min) == (1, 1, 1, 10)


@pytest.mark.parametrize("language, words", [
    ("ru", ["1 минуту", "2 минуты", "5 минут", "11 минут", "21 минуту", "0.5 минуты"]),
    ("uk", ["1 хвилину", "2 хвилини", "5 хвилин", "11 хвилин", "21 хвилину", "0.5 хвилини"]),
    ("en", ["1 minute", "2 minutes", "5 minutes", "11 minutes", "21 minutes", "0.5 minutes"]),
])
def test_minutes_are_declined(language, words):
    assert [_minutes(TEXTS[language], value) for value in (1, 2, 5, 11, 21, 0.5)] == words


def card_runtime(night: Night, language: str = "ru") -> Runtime:
    rt = Runtime.__new__(Runtime)
    rt.core = night.core
    rt.cfg = Config(texts=TEXTS[language], language=language)
    return rt


def test_card_says_everything_that_was_agreed():
    night = held()
    view = card_runtime(night)._reminder_view(night.now, "due")
    assert view["title"] == "Встань и подвигайся 5 минут"
    assert view["lines"] == ["Пройдись по комнате или коридору.", "И выпей воды."]
    assert view["note"] == "Экран не блокирую: открыт Zoom"
    assert [text for text, _ in view["buttons"]] == ["Встаю", "Через 10 минут"]


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_every_card_fits_the_corner(root, language):
    area = winapi.work_area()
    rt = card_runtime(held(), language)
    card = Card(root, brand=rt._brand)
    for name in ("due", "again", "strip", "walk", "done", "water", "night"):
        card.show(rt._reminder_view(DUE, name))
        root.update()
        win = card.win
        assert win.winfo_rootx() >= area[0] and win.winfo_rooty() >= area[1]
        assert win.winfo_rootx() + win.winfo_width() <= area[2] and win.winfo_rooty() + win.winfo_height() <= area[3]
    card.hide()


def test_minutes_change_in_place(root):
    """Окно, построенное заново между нажатием и отпусканием, потеряло бы щелчок."""
    night = held()
    rt = card_runtime(night)
    card = Card(root, brand=rt._brand)
    card.show(rt._reminder_view(night.now, "again"))
    first = card.win
    night.run(night.now + timedelta(minutes=3))
    card.show(rt._reminder_view(night.now, "again"))
    assert card.win is first and card._title.cget("text") == "Без перерыва уже 8 минут"
    card.hide()


def test_click_on_a_card_leaves_the_other_window_active(root):
    """Щелчок по карточке посреди звонка не забирает клавиатуру у Zoom. Без перехвата Tk активирует своё окно сам."""
    card = Card(root, brand=lambda: "Антипереработка")
    card.show(card_runtime(held())._reminder_view(DUE, "due"))
    root.update()
    top = winapi.user32.GetAncestor(card.win.winfo_id(), winapi.GA_ROOT)
    send = winapi.ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [winapi.wintypes.HWND, winapi.wintypes.UINT, winapi.wintypes.WPARAM, winapi.wintypes.LPARAM]
    assert send(card.win.winfo_children()[0].winfo_id(), winapi.WM_MOUSEACTIVATE, top, 0x0201 << 16 | 1) == winapi.MA_NOACTIVATE
    card.hide()


def test_broken_card_does_not_stop_the_loop(monkeypatch):
    rt = card_runtime(held())
    errors = []

    class Broken:
        def show(self, view):
            raise RuntimeError("окно сломалось")

        def hide(self):
            errors.append("hidden")

    rt.remind = Broken()
    monkeypatch.setattr(runtime.Runtime, "_record_error", lambda self: errors.append("logged"))
    rt._show_reminder(datetime(2026, 10, 26, 14, 0), "due")
    assert errors == ["logged", "hidden"]
