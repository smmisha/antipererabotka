"""Первая настройка: до сохранения программа ничего не показывает; после сохранения расписание меняется утром или сразу, как выбрал пользователь."""

from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from app import config
from app.config import Settings
from app.core import Core, Event
from app.runtime import Runtime
from app.storage import Storage

NORMAL = Settings()


class Clock:
    """Опрос раз в минуту: местное время, ввод и часы системы идут вместе."""

    def __init__(self, core, now):
        self.core, self.now, self.ticks, self.wall = core, now, 10_000, 1_700_000_000.0
        self.core.tick(now, 0.0, self.ticks, self.wall)

    def run(self, minutes):
        for _ in range(minutes):
            self.now += timedelta(minutes=1)
            self.ticks += 60_000
            self.wall += 60
            self.core.tick(self.now, 0.0, self.ticks, self.wall)


def test_nothing_is_shown_before_the_settings_are_saved():
    start = datetime(2026, 10, 26, 2, 10)
    clock = Clock(Core(NORMAL, start, setup_open=True), start)
    clock.run(90)  # ночь, но настройки не сохранены
    assert not clock.core.lock_visible
    assert clock.core.active_s == 0
    assert clock.core.setup_open


def test_saving_unchanged_settings_starts_the_program():
    start = datetime(2026, 10, 26, 15, 0)
    clock = Clock(Core(NORMAL, start, setup_open=True), start)
    clock.run(5)
    clock.core.request_settings(NORMAL, clock.now)
    assert not clock.core.setup_open
    clock.run(11 * 60 + 1)  # 02:06 следующей ночи: при «утром» ночь до утра не блокируется
    assert not clock.core.lock_visible
    clock.run(24 * 60)  # 02:06 ночи после утра
    assert clock.core.lock_visible


def test_first_save_applies_at_once_then_changes_wait_for_morning():
    now = datetime(2026, 10, 26, 15, 0)
    core = Core(NORMAL, now, setup_open=True)
    core.request_settings(replace(NORMAL, break_interval_min=30), now)
    assert core.s.break_interval_min == 30
    assert core.pending_settings is None
    core.request_settings(replace(NORMAL, break_interval_min=45), now + timedelta(minutes=5))
    assert core.s.break_interval_min == 30
    assert core.pending_settings.break_interval_min == 45


def test_in_morning_mode_switching_to_right_away_also_waits():
    now = datetime(2026, 10, 26, 14, 0)
    core = Core(NORMAL, now)
    core.request_settings(replace(NORMAL, apply_changes_now=True), now)
    assert not core.s.apply_changes_now
    assert core.pending_settings.apply_changes_now


def test_right_away_mode_applies_changes_at_once():
    now = datetime(2026, 10, 26, 14, 0)
    core = Core(replace(NORMAL, apply_changes_now=True), now)
    core.request_settings(replace(NORMAL, apply_changes_now=True, break_interval_min=30), now)
    assert core.s.break_interval_min == 30
    assert core.pending_settings is None


def test_setup_state_comes_from_the_journal(tmp_path):
    rt = Runtime.__new__(Runtime)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.test = False
    rt.settings = NORMAL
    assert rt._setup_state() is False  # первого запуска не было
    rt.storage.log([Event("first_run", datetime(2026, 10, 26, 15, 0))])
    assert rt._setup_state() is True
    rt.storage.log([Event("settings_saved", datetime(2026, 10, 26, 15, 5))])
    assert rt._setup_state() is False  # перезапуск после сохранения ничего не меняет


def test_first_save_at_night_in_morning_mode_skips_tonight():
    start = datetime(2026, 10, 26, 3, 0)
    clock = Clock(Core(NORMAL, start, setup_open=True), start)
    clock.core.request_settings(NORMAL, start)
    clock.run(30)  # 03:30: сохранили ночью при «утром», блокировки до утра нет
    assert not clock.core.lock_visible
    clock.run(22 * 60 + 30)  # 02:00 следующей ночи
    assert clock.core.lock_visible


def test_first_save_at_night_with_right_away_locks_at_once():
    start = datetime(2026, 10, 26, 3, 0)
    clock = Clock(Core(NORMAL, start, setup_open=True), start)
    clock.core.request_settings(replace(NORMAL, apply_changes_now=True), start)
    clock.run(1)
    assert clock.core.lock_visible


def test_night_skip_survives_a_restart(tmp_path):
    rt = Runtime.__new__(Runtime)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.test = False
    until = datetime(2026, 10, 26, 8, 0)
    rt.storage.log([Event("night_skip", datetime(2026, 10, 26, 3, 0), {"until": until.isoformat(timespec="minutes")})])
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) == until
    assert rt._night_skip_state(datetime(2026, 10, 26, 8, 30)) is None


def test_saving_unchanged_defaults_through_the_save_button(tmp_path):
    """Кнопка «Сохранить» без правок: программа запускается, сохранение проходит полный путь через файл."""
    path = tmp_path / config.CONFIG_NAME
    cfg, _ = config.load_for_start(path, "ru")
    rt = Runtime.__new__(Runtime)
    rt.cfg, rt.cfg_path, rt.test = cfg, path, False
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt._cfg_mtime, rt._cfg_checked = None, 0.0
    rt.tray = rt.report = rt.warn = MagicMock()
    rt.core = Core(cfg.settings, datetime(2026, 10, 26, 3, 0), setup_open=True)
    ok, _, _ = rt.save_settings({}, "ru", False)
    assert ok
    assert not rt.core.setup_open
    assert rt.storage.events_since(("settings_saved",), datetime(2000, 1, 1))
    assert len(rt.storage.events_since(("night_skip",), datetime(2000, 1, 1))) == 1  # записано сразу, без ожидания опроса


def test_settings_loaded_has_no_paths(tmp_path, monkeypatch):
    """При запуске в журнал не попадают пути: ни к config.json, ни к папке программы, ни к рабочей папке."""
    monkeypatch.setattr(Runtime, "_roots", lambda self: [])
    monkeypatch.setattr(Runtime, "_restore_night", lambda self, now: None)
    rt = Runtime.__new__(Runtime)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.test = False
    rt.settings = NORMAL
    rt.cfg = config.Config()
    rt.cfg_path = tmp_path / config.CONFIG_NAME
    config.save(rt.cfg_path, rt.cfg)
    rt._config_error = "Permission denied"
    rt._first_run = False
    rt.data = tmp_path  # сюда start() пишет error.log
    rt.tray = rt.root = MagicMock()
    rt.start()
    ((_, _, payload),) = rt.storage.events_since(("settings_loaded",), datetime(2000, 1, 1))
    assert not {"path", "code", "cwd"} & payload.keys()
    assert str(tmp_path) not in str(payload)
    assert payload["config_error"] == "Permission denied"
