"""Ремонт журнала (решение владельца по ревью 19.12.2026): испорченная строка не снимает блокировку и не даёт обхода.

Строки пишутся напрямую: текст payload остаётся таким, как задан в тесте. Испорченный payload — текст с суррогатом (\\ud800 в JSON).
"""

import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from app import winapi
from app.config import Config, Settings
from app.core import Core, Event, restored_active
from app.failsafe import ErrorThrottle
from app.runtime import Runtime
from app.storage import Storage

NOW = datetime(2026, 10, 26, 4, 0)
SURROGATE = '{"x": "\\ud800"}'  # JSON с суррогатом: строка не записывается обратно, _load её не принимает


def runtime(tmp_path, rows, settings=Settings(), now=NOW):
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.db.executemany("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", rows)
    storage.db.commit()
    rt = Runtime.__new__(Runtime)
    rt.storage = storage
    rt.test = False
    rt.core = Core(settings, now)
    return rt, rt.core


def test_damaged_settings_saved_closes_the_first_setup(tmp_path):
    """Испорченный settings_saved — это сохранённая настройка: программа не должна ждать сохранения и оставаться без блокировки."""
    rt, _ = runtime(tmp_path, [("2026-12-01T10:00:00", "first_run", "{}"), ("2026-12-01T11:00:00", "settings_saved", SURROGATE)])
    assert rt._setup_state() is False


def test_damaged_json_settings_saved_closes_the_first_setup(tmp_path):
    rt, _ = runtime(tmp_path, [("2026-12-01T10:00:00", "first_run", "{}"), ("2026-12-01T11:00:00", "settings_saved", "{bad")])
    assert rt._setup_state() is False


def test_damaged_emergency_acceptance_counts_as_an_attempt(tmp_path):
    rt, core = runtime(tmp_path, [("2026-10-26T03:45:00", "emergency_accepted", SURROGATE)], Settings(emergency_wait_min=60))
    rt._restore_night(NOW)
    assert core.emergency_used == 1
    assert core.wait_until == datetime(2026, 10, 26, 4, 45)  # ожидание ещё идёт: испорченные данные его не отменяют


def test_unlock_before_an_unreadable_zone_change_is_not_restored(tmp_path):
    """Строка смены пояса с нечитаемым временем закрывает ворота: разблокировка раньше неё окно не открывает.
    Попытки она не сбрасывает: лимит ночи остаётся как был."""
    rt, core = runtime(tmp_path, [("2026-10-26T03:50:00", "unlock", '{"method": "usb_code"}')])
    rt.storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x80\x00", "timezone_changed", '{"to": "Europe/Paris"}'))
    rt.storage.db.commit()
    rt._restore_night(NOW)
    assert core.unlock_until is None
    assert core.flash_used == 1


def test_unlock_after_the_last_zone_change_is_still_restored(tmp_path):
    """Контроль: без строки смены пояса разблокировка продолжается, как и раньше."""
    rt, core = runtime(tmp_path, [("2026-10-26T03:50:00", "unlock", '{"method": "usb_code"}')])
    rt._restore_night(NOW)
    assert core.unlock_until == datetime(2026, 10, 26, 3, 50) + timedelta(minutes=Settings().usb_unlock_min)


def test_an_old_emergency_acceptance_does_not_restore_a_wait_that_has_ended(tmp_path):
    """Строка с более ранним временем не должна снимать блокировку: ожидание кончилось, новый код нужен."""
    rt, core = runtime(tmp_path, [("2026-10-26T02:00:00", "emergency_accepted", "{}")], Settings(emergency_wait_min=1))
    rt._restore_night(NOW)
    assert core.emergency_used == 1  # попытка учтена
    assert core.wait_until is None


def test_unlock_with_an_unknown_method_does_not_open_a_window(tmp_path):
    rt, core = runtime(tmp_path, [("2026-10-26T03:50:00", "unlock", '{"method": "bogus"}')])
    rt._restore_night(NOW)
    assert core.unlock_until is None


def test_impossible_heartbeat_active_time_is_not_restored():
    """active_s 1e308 в heartbeat не даёт перерыва сразу: такое значение не переносим, как отрицательное."""
    beat = datetime(2026, 10, 26, 3, 59)
    assert restored_active(1e308, beat, NOW, 60) == 0.0
    assert restored_active(float("inf"), beat, NOW, 60) == 0.0
    assert restored_active(float("nan"), beat, NOW, 60) == 0.0
    assert restored_active(-5, beat, NOW, 60) == 0.0
    assert restored_active(1200.0, beat, NOW, 60) == 1200.0


def test_last_zone_skips_a_zone_record_without_a_zone(tmp_path):
    """Последняя запись settings_loaded без пояса не должна убирать удержание: берётся предыдущая с поясом."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.db.executemany(
        "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)",
        [("2026-10-25T10:00:00", "settings_loaded", '{"time_zone": "Europe/Kyiv"}'), ("2026-10-26T01:00:00", "settings_loaded", "{}")],
    )
    storage.db.commit()
    assert storage.last_zone() == "Europe/Kyiv"


def test_a_journal_write_failure_neither_raises_nor_drops_the_events(tmp_path):
    """Запись журнала падает (база занята): цикл не падает, события ждут следующей попытки и не теряются."""
    rt = Runtime.__new__(Runtime)
    rt.storage = MagicMock()
    rt.storage.log.side_effect = sqlite3.OperationalError("database is locked")
    rt._unlogged = []
    rt._throttle = ErrorThrottle()
    rt._log_error_text = MagicMock()
    event = Event("unlock", NOW, {"method": "usb_code"})
    rt._write_journal([event])  # исключения наружу не выходят
    assert rt._unlogged == [event]
    rt.storage.log.side_effect = None
    rt._write_journal([])
    assert rt._unlogged == []
    assert rt.storage.log.call_args.args[0] == [event]


def test_keyboard_guard_is_not_active_when_the_hook_is_not_installed(monkeypatch):
    monkeypatch.setattr(winapi.user32, "SetWindowsHookExW", lambda *args: 0)
    guard = winapi.KeyboardGuard()
    guard.start()
    assert guard.active is False


def test_a_failed_keyboard_hook_is_written_once_not_on_every_tick(tmp_path):
    """Хук не установился: блокировка на экране есть, клавиши не перехватываются. Об этом пишем один раз, а не на каждом тике."""
    rt = Runtime.__new__(Runtime)
    rt.data = tmp_path
    rt.core = SimpleNamespace(break_visible=True, lock_visible=False, report_open=False, warning_visible=False, break_warning_visible=False, can_break_now=lambda now: False)
    rt.lock, rt.report, rt.warn, rt.tray, rt.settings_ui, rt.root = (MagicMock() for _ in range(6))
    rt.cfg = Config()
    rt.guard = SimpleNamespace(active=False, start=lambda: False, stop=lambda: None)
    rt._lock_kind = None
    rt._break_view = MagicMock(return_value={})
    rt._tray_title = MagicMock(return_value="")
    rt._sync_presence = MagicMock()
    rt._sync_settings = MagicMock()
    rt._pause_media = MagicMock()
    for _ in range(5):
        rt._sync_ui(NOW)
    assert (tmp_path / "error.log").read_text(encoding="utf-8").count("Хук клавиатуры не установлен") == 1


def test_failsafe_hides_the_pre_lock_warning(monkeypatch):
    monkeypatch.setattr(winapi, "keep_awake", lambda on: None)
    rt = Runtime.__new__(Runtime)
    rt.lock, rt.report, rt.warn, rt.presence, rt.tray, rt.cfg = MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock(), Config()
    rt.guard = MagicMock(active=False)
    rt.storage = MagicMock()
    rt._trip_failsafe()
    rt.warn.hide.assert_called_once()


def test_alternating_errors_are_each_written_once_a_minute():
    throttle = ErrorThrottle(every_s=60)
    assert throttle.should_write("A", 0) == (True, 0)
    assert throttle.should_write("B", 1) == (True, 0)
    assert throttle.should_write("A", 2) == (False, 0)
    assert throttle.should_write("B", 3) == (False, 0)
    assert throttle.should_write("A", 61) == (True, 1)  # повтор A за минуту учтён


class RestartKernel:
    """Подмена kernel32: запоминает командную строку перезапуска и отвечает заранее заданным кодом. packaged — запуск из пакета MSIX."""

    def __init__(self, answer=0, packaged=False):
        self.answer = answer
        self.packaged = packaged
        self.calls = []

    def GetCurrentPackageFullName(self, length, name):  # noqa: N802 — имя из Windows API
        return 122 if self.packaged else winapi.APPMODEL_ERROR_NO_PACKAGE  # 122 — пакет есть, длина имени не запрошена

    def RegisterApplicationRestart(self, command_line, flags):  # noqa: N802 — имя из Windows API
        self.calls.append((command_line, flags))
        return self.answer


def test_packaged_app_does_not_register_the_restart(monkeypatch):
    """MSIX: как Windows запустит пакетный процесс снова, не подтверждено, поэтому регистрации нет."""
    kernel = RestartKernel(packaged=True)
    monkeypatch.setattr(winapi, "kernel32", kernel)
    assert winapi.register_restart(["-m", "app"]) is False
    assert kernel.calls == []


def test_restart_is_registered_with_the_program_arguments(monkeypatch):
    kernel = RestartKernel()
    monkeypatch.setattr(winapi, "kernel32", kernel)
    assert winapi.register_restart(["C:\\Program Files\\Antipererabotka\\antipererabotka.exe"]) is True
    assert winapi.register_restart(["-m", "app"]) is True
    assert winapi.register_restart([]) is True
    assert kernel.calls == [('"C:\\Program Files\\Antipererabotka\\antipererabotka.exe"', 0), ("-m app", 0), (None, 0)]


def test_refused_restart_registration_is_reported_as_false(monkeypatch):
    monkeypatch.setattr(winapi, "kernel32", RestartKernel(answer=-2147024891))  # E_ACCESSDENIED
    assert winapi.register_restart(["-m", "app"]) is False


def test_missing_restart_function_does_not_stop_the_program(monkeypatch):
    monkeypatch.setattr(winapi, "kernel32", object())  # старая Windows: функции нет
    assert winapi.register_restart(["-m", "app"]) is False


def test_active_settings_come_from_the_journal_when_the_file_is_newer(tmp_path):
    """Файл, сохранённый ночью, ждёт утра: команда создания ключа смотрит на применённые настройки, как запуск."""
    from app.config import Settings, settings_payload
    from app.runtime import Runtime

    applied = Settings(night_time="02:00")
    journal = Storage(tmp_path / "journal.sqlite3")
    journal.log([Event("settings_changed", datetime(2026, 12, 6, 9, 0), {"settings": settings_payload(applied)})])
    file_settings = Settings(night_time="03:00")
    assert Runtime.active_settings(journal, file_settings, False) == applied
    assert Runtime.active_settings(Storage(tmp_path / "empty.sqlite3"), file_settings, False) == file_settings
