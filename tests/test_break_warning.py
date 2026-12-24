"""Предупреждение перед перерывом, фраза о перезагрузке в ночном предупреждении и перестройка окна при смене текста."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from app.config import Settings
from app.core import Core
from app.runtime import Runtime
from app.storage import Storage
from app.texts import TEXTS
from app.ui_card import WarningWindow

NORMAL = Settings(break_interval_min=60)  # предупреждение за warn_before_lock_s (60 с) до перерыва


class Ticker:
    """Опрос раз в секунду: активная работа без ввода, часы ядра и локальное время, как в test_core."""

    def __init__(self, core, now, ticks=10_000, wall=1_700_000_000.0):
        self.core = core
        self.now = now
        self.ticks = ticks
        self.wall = wall
        self.core.tick(now, 0.0, ticks, wall)

    def run(self, seconds, in_call=False):
        events = []
        for _ in range(seconds):
            self.now += timedelta(seconds=1)
            self.ticks += 1000
            self.wall += 1
            events += self.core.tick(self.now, 0.0, self.ticks, self.wall, in_call=in_call)
        return events


def kinds(events):
    return [e.kind for e in events]


def test_break_warning_comes_once_a_minute_before_the_break():
    core = Core(NORMAL, datetime(2026, 10, 25, 10, 0))
    t = Ticker(core, datetime(2026, 10, 25, 10, 0))
    t.run(3539)
    assert not core.break_warning_visible
    events = t.run(1)  # 3540 с активной работы: до перерыва 60 с
    assert core.break_warning_visible
    assert kinds(events).count("break_warning") == 1
    events = t.run(20)
    assert core.break_warning_visible
    assert "break_warning" not in kinds(events)
    t.run(40)  # 3600 с: перерыв начинается и предупреждение уходит
    assert core.break_visible
    assert not core.break_warning_visible


def test_closing_the_warning_keeps_it_closed_until_the_break():
    core = Core(NORMAL, datetime(2026, 10, 25, 10, 0))
    t = Ticker(core, datetime(2026, 10, 25, 10, 0))
    t.run(3540)
    assert core.break_warning_visible
    core.dismiss_warning()
    assert not core.break_warning_visible
    events = t.run(30)
    assert not core.break_warning_visible
    assert "break_warning" not in kinds(events)
    t.run(30)
    assert core.break_visible


def test_no_break_warning_during_a_call():
    core = Core(NORMAL, datetime(2026, 10, 25, 10, 0))
    t = Ticker(core, datetime(2026, 10, 25, 10, 0))
    events = t.run(3560, in_call=True)  # перерыв отложен звонком, предупреждать о нём рано
    assert not core.break_warning_visible
    assert "break_warning" not in kinds(events)


def test_no_break_warning_at_night():
    """До перерыва 50 с: днём здесь уже было бы предупреждение. Ночью его нет, потому что активное время ночью не копится."""
    core = Core(NORMAL, datetime(2026, 10, 25, 2, 30))
    t = Ticker(core, datetime(2026, 10, 25, 2, 30))
    core.restore_active(3550)
    t.run(120)
    assert core.active_s == 3550
    assert not core.break_warning_visible


def test_the_next_break_warns_again():
    core = Core(NORMAL, datetime(2026, 10, 25, 10, 0))
    t = Ticker(core, datetime(2026, 10, 25, 10, 0))
    t.run(3600)
    assert core.break_visible
    t.run(NORMAL.break_min_lock_s)  # перерыв прошёл минимум: можно нажать «Вода выпита»
    core.water_drunk(t.now)
    assert not core.break_visible
    events = t.run(3540)
    assert core.break_warning_visible
    assert kinds(events).count("break_warning") == 1


def test_break_warning_window_shows_the_break_countdown():
    core = Core(NORMAL, datetime(2026, 10, 25, 10, 0))
    t = Ticker(core, datetime(2026, 10, 25, 10, 0))
    t.run(3550)
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.cfg = SimpleNamespace(texts=TEXTS["ru"])
    view = rt._warning_view(t.now)
    assert view["title"] == "Скоро перерыв"
    assert view["countdown"] == "00:50"
    assert view["text"] == "Сохрани работу. Экран закроется на 5 минут: встань, подвигайся и выпей воды."


def test_night_warning_says_a_restart_does_not_cancel_the_lock(tmp_path):
    now = datetime(2026, 10, 25, 2, 30)
    rt = Runtime.__new__(Runtime)
    rt.core = Core(NORMAL, now)
    rt.cfg = SimpleNamespace(texts=TEXTS["ru"])
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt._report_data = None
    rt._report_day = None
    rt._ai_last = (False, ())
    warning = rt._report_view(now)["warning"]
    assert warning.startswith("В 02:00 экран заблокируется")
    assert warning.endswith(TEXTS["ru"]["reboot_note"])


def test_warning_window_is_rebuilt_for_another_warning(root):
    window = WarningWindow(root, on_close=lambda: None)
    window.show({"title": "Первое", "text": "текст", "countdown": "1", "button": "ok"})
    first = window.win
    window.show({"title": "Второе", "text": "текст", "countdown": "2", "button": "ok"})
    assert window.win is not first
    assert window._big.cget("text") == "2"
    window.show({"title": "Второе", "text": "текст", "countdown": "3", "button": "ok"})
    assert window._big.cget("text") == "3"
    second = window.win
    window.show({"title": "Второе", "text": "другой текст", "countdown": "3", "button": "ok"})
    assert window.win is not second  # у предупреждений про разблокировку и про программу один заголовок
    assert window._big.winfo_manager() == "pack"
    window.show({"title": "Отказ", "text": "текст", "countdown": "", "button": "ok"})
    assert window._big.winfo_manager() == ""  # отсчёта нет: пустой строки в окне тоже
    window.hide()
