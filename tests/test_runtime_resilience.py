"""Устойчивость цикла: журнал ошибок, который не пишется, не должен останавливать тики; аварийный режим снимает камеру."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app import runtime
from app.config import Settings
from app.failsafe import ErrorThrottle, FailCounter
from app.runtime import Runtime


class Recorder:
    """Записывает вызовы методов по имени."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.calls.append(name)


class FakeRoot:
    def __init__(self):
        self.scheduled = []

    def after(self, ms, func):
        self.scheduled.append((ms, func))

    def update_idletasks(self):
        pass


def make_runtime(tmp_path, root=None):
    rt = Runtime.__new__(Runtime)
    rt.root = root or FakeRoot()
    rt.data = tmp_path
    rt._failsafe = FailCounter()
    rt._throttle = ErrorThrottle()
    return rt


def test_loop_schedules_the_next_tick_even_when_the_error_log_cannot_be_written(tmp_path):
    (tmp_path / "error.log").mkdir()  # открыть папку как файл нельзя: настоящий OSError при записи
    root = FakeRoot()
    rt = make_runtime(tmp_path, root)

    def broken_step():
        raise RuntimeError("шаг сломался")

    rt._step = broken_step
    rt._loop()  # исключения наружу быть не должно

    assert root.scheduled == [(runtime.TICK_MS, rt._loop)]


def test_error_log_that_cannot_be_written_is_not_fatal(tmp_path):
    (tmp_path / "error.log").mkdir()
    rt = make_runtime(tmp_path)
    rt._log_error_text("текст ошибки")  # не должно бросать


def test_failsafe_stops_the_camera_as_well_as_the_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.winapi, "keep_awake", lambda on: None)  # реальный вызов трогал бы состояние питания тестового процесса
    rt = make_runtime(tmp_path)
    rt.lock, rt.report, rt.tray, rt.storage, rt.presence = Recorder(), Recorder(), Recorder(), Recorder(), Recorder()
    rt.warn = Recorder()
    rt.guard = SimpleNamespace(active=False)
    rt.cfg = SimpleNamespace(texts={"tray_failsafe": "сбой"})
    rt._trip_failsafe()
    assert "stop" in rt.presence.calls
    assert "hide" in rt.lock.calls
    assert "hide" in rt.warn.calls  # окно «Скоро блокировка» тоже снято


class Screen:
    """Ядро с экраном блокировки или перерыва и открытой статистикой. report_closed сбрасывает флаг, как настоящее ядро."""

    def __init__(self, kind, report_open=True):
        self.lock_visible = kind == "night"
        self.break_visible = kind == "break"
        self.warning_visible = False
        self.break_warning_visible = False
        self.report_open = report_open
        self.s = SimpleNamespace(break_presence=False)  # _sync_presence на перерыве читает этот флаг

    def report_closed(self):
        self.report_open = False

    def can_break_now(self, now):
        return False


class Guard:
    """Перехват клавиатуры: start и stop меняют active, как настоящий хук."""

    def __init__(self):
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class HideFails:
    """Окно, которое не удаётся спрятать: Tk-ошибка при hide."""

    def hide(self):
        raise RuntimeError("окно не спрятать")


def broken_report_factory(calls):
    def broken_report(now):
        calls.append(now)
        raise ValueError("повреждённая строка журнала")

    return broken_report


def make_screen_runtime(tmp_path, kind, *, report_open=True, report=None, warn=None, report_view=None):
    rt = make_runtime(tmp_path)
    rt.core = Screen(kind, report_open)
    rt.lock, rt.settings_ui, rt.tray, rt.presence, rt.storage = (Recorder() for _ in range(5))
    rt.report = report or Recorder()
    rt.warn = warn or Recorder()
    rt.cfg = SimpleNamespace(texts={"tray_failsafe": "сбой"}, settings=Settings())
    rt.guard = Guard()  # перехват выключен: включить его должен сам _sync_ui
    rt._lock_kind = None
    rt._night_view = lambda now: {}
    rt._break_view = lambda now: {}
    rt._tray_title = lambda now: ""
    rt._pause_media = lambda now: None
    rt._report_view = report_view or broken_report_factory([])
    rt._step = lambda: rt._sync_ui(datetime(2026, 10, 26, 2, 30))
    return rt


@pytest.mark.parametrize("kind", ["night", "break"])
def test_damaged_report_does_not_drop_the_keyboard_guard(tmp_path, monkeypatch, kind):
    """Пункт (e): ошибка статистики при открытом отчёте не снимает перехват клавиш и не запускает аварийный режим.
    night — ночная блокировка, break — дневной перерыв при открытой статистике (окно открыто из трея)."""
    monkeypatch.setattr(runtime.winapi, "keep_awake", lambda on: None)  # реальный вызов трогал бы питание тестового процесса
    calls = []
    rt = make_screen_runtime(tmp_path, kind, report_view=broken_report_factory(calls))
    rt._loop()
    assert rt.guard.active  # перехват включил сам _sync_ui на первом шаге
    assert rt.core.report_open is False  # ошибка закрыла отчёт
    for _ in range(11):
        rt._loop()
    assert not rt._failsafe.tripped  # на HEAD десятый сбой подряд снял бы перехват
    assert len(calls) == 1  # отчёт не открывается заново на каждом шаге
    assert "повреждённая строка журнала" in (tmp_path / "error.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("hidden", ["report", "warn"])
def test_keyboard_guard_starts_before_a_window_is_hidden(tmp_path, monkeypatch, hidden):
    """Блок перехвата стоит выше скрытия окон статистики и предупреждения: ошибка hide не оставляет блокировку без перехвата."""
    monkeypatch.setattr(runtime.winapi, "keep_awake", lambda on: None)
    if hidden == "report":
        rt = make_screen_runtime(tmp_path, "night", report_open=False, report=HideFails())
    else:
        rt = make_screen_runtime(tmp_path, "night", report_open=False, warn=HideFails())
    rt._loop()
    assert rt.guard.active
