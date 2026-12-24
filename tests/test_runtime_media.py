import queue
from datetime import datetime
from types import SimpleNamespace

import pytest

from app import runtime, winapi
from app.config import Config, Settings
from app.core import Core
from app.runtime import Runtime
from app.presence import Presence

NOW = datetime(2026, 10, 29, 2, 0)
DAY = datetime(2026, 10, 29, 14, 0)


class DayClock(datetime):
    """datetime.now() всегда DAY: проверка не зависит от того, когда запущены тесты."""

    @classmethod
    def now(cls, tz=None):
        return DAY


class Quiet:
    """Окна, трей и хук заменены заглушками: любой вызов ничего не делает."""

    active = False

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class Journal:
    def __init__(self):
        self.events = []

    def log(self, events):
        self.events.extend(events)

    def events_since(self, *_args):
        return []

    def active_rows(self, *_args):
        return []

    def pairs(self):
        return [(e.kind, e.payload) for e in self.events]


class KeyGuard:
    """Перехват клавиш в тестах: включается при start, как настоящий хук, и не трогает Windows."""

    active = False

    def start(self):
        self.active = True
        return True

    def stop(self):
        self.active = False


def runtime_with(core, journal):
    """Runtime без окон: _sync_ui трогает блокировку, трей, хук и журнал."""
    rt = Runtime.__new__(Runtime)
    rt.root = Quiet()
    rt.core = core
    rt.cfg = Config()
    rt.storage = journal
    rt.lock = Quiet()
    rt.report = Quiet()
    rt.warn = Quiet()
    rt.settings_ui = Quiet()
    rt._zone = None
    rt.presence = Presence(open_camera=lambda: None)  # без настоящей камеры в тестах
    rt.tray = Quiet()
    rt.guard = KeyGuard()
    rt._lock_kind = None
    rt._unflushed = 0.0
    rt._break_view = lambda now: {}
    rt._night_view = lambda now: {}
    rt._tray_title = lambda now: ""
    return rt


def screen(break_visible=False, lock_visible=False):
    return SimpleNamespace(
        card="", break_visible=break_visible, lock_visible=lock_visible, report_open=False, warning_visible=False, break_warning_visible=False, s=Settings(),
        can_break_now=lambda now: False,
    )


def test_break_lock_pauses_media_once(monkeypatch):
    pauses = []
    monkeypatch.setattr(winapi, "pause_media", lambda: pauses.append(NOW) or 2)
    journal = Journal()
    rt = runtime_with(screen(break_visible=True), journal)

    rt._sync_ui(NOW)
    rt._sync_ui(NOW)  # тот же перерыв на экране: второй раз не ставим

    assert len(pauses) == 1
    assert journal.pairs() == [("media_pause", {"paused": 2})]


def test_call_skips_media_pause(monkeypatch):
    pauses = []
    monkeypatch.setattr(winapi, "pause_media", lambda: pauses.append(NOW))
    journal = Journal()
    rt = runtime_with(screen(lock_visible=True), journal)
    rt._in_call = True  # так решил опрос этого шага

    rt._sync_ui(NOW)

    assert pauses == []
    assert journal.pairs() == [("media_skipped", {"reason": "call"})]


def test_each_new_lock_pauses_again(monkeypatch):
    pauses = []
    monkeypatch.setattr(winapi, "pause_media", lambda: pauses.append(NOW) or 0)
    core = screen(break_visible=True)
    rt = runtime_with(core, Journal())

    rt._sync_ui(NOW)  # перерыв появился
    core.break_visible = False
    rt._sync_ui(NOW)  # перерыв отложили или закрыли
    core.break_visible = True
    rt._sync_ui(NOW)  # перерыв вернулся: это новая блокировка
    core.break_visible = False
    core.lock_visible = True
    rt._sync_ui(NOW)  # ночная блокировка

    assert len(pauses) == 3


def test_step_postpones_break_while_a_call_runs(monkeypatch):
    monkeypatch.setattr(runtime, "datetime", DayClock)
    monkeypatch.setattr(winapi, "idle_seconds", lambda: 0.0)
    monkeypatch.setattr(winapi, "tick_ms", lambda: 0)
    monkeypatch.setattr(winapi, "call_in_progress", lambda webcam=True: True)
    journal = Journal()
    core = Core(Settings(), DAY)
    core.active_s = 3600
    rt = runtime_with(core, journal)
    rt._reload_config = lambda now: None
    rt._process_actions = lambda now: None
    rt._persist = lambda now: None

    rt._step()

    assert not core.break_visible
    assert journal.pairs() == [("break_postponed", {"reason": "call"}), ("break_reminder", {"reason": "call", "again": False})]


@pytest.mark.parametrize(("camera_on", "webcam"), [(True, False), (False, True)])
def test_call_check_looks_at_our_own_camera_only_when_it_is_off(monkeypatch, camera_on, webcam):
    """Своя камера перерыва звонком не считается: пока она работает, звонок ищем только по микрофону, иначе и по камере."""
    asked = []
    monkeypatch.setattr(runtime, "datetime", DayClock)
    monkeypatch.setattr(winapi, "idle_seconds", lambda: 0.0)
    monkeypatch.setattr(winapi, "tick_ms", lambda: 0)
    monkeypatch.setattr(winapi, "keep_awake", lambda on: None)  # реальный вызов трогал бы питание тестового процесса
    monkeypatch.setattr(winapi, "call_in_progress", lambda **kwargs: asked.append(kwargs) or False)
    rt = runtime_with(Core(Settings(), DAY), Journal())
    rt.presence = SimpleNamespace(active=camera_on, present=None, start=lambda: None, stop=lambda: None)
    rt._reload_config = lambda now: None
    rt._process_actions = lambda now: None
    rt._persist = lambda now: None

    rt._step()

    assert asked == [{"webcam": webcam}]


@pytest.mark.parametrize(("camera_on", "webcam"), [(True, False), (False, True)])
def test_media_pause_uses_the_answer_of_this_step(monkeypatch, camera_on, webcam):
    """Перерыв с камерой сменился ночной блокировкой в том же шаге: камера перерыва ещё включена и звонком не считается.
    Пауза берёт ответ опроса, второй раз Windows не спрашивает: иначе ядро и пауза могли бы решить по-разному."""
    asked = []
    monkeypatch.setattr(winapi, "call_in_progress", lambda **kwargs: asked.append(kwargs) or False)
    monkeypatch.setattr(winapi, "pause_media", lambda: 1)
    journal = Journal()
    rt = runtime_with(screen(lock_visible=True), journal)
    rt._lock_kind = "break"
    rt.presence = SimpleNamespace(active=camera_on, start=lambda: None, stop=lambda: None)

    rt._poll_use(0.0)
    rt._sync_ui(NOW)

    assert asked == [{"webcam": webcam}]
    assert journal.pairs() == [("media_pause", {"paused": 1})]


def test_tray_stats_is_skipped_while_the_night_lock_is_shown():
    night = datetime(2026, 10, 29, 2, 30)
    core = Core(Settings(), night)
    core.tick(night, 0.0, 0, 0.0)  # первый шаг ночи ставит блокировку на экран
    assert core.lock_visible
    rt = runtime_with(core, Journal())
    rt.actions = queue.Queue()
    rt.actions.put("stats")

    rt._process_actions(night)

    assert core.report_open is False


def test_tray_stats_opens_the_report_when_no_lock_is_shown():
    core = Core(Settings(), DAY)
    rt = runtime_with(core, Journal())
    rt.actions = queue.Queue()
    rt.actions.put("stats")

    rt._process_actions(DAY)

    assert core.report_open is True
