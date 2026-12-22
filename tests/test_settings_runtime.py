"""Окно настроек и приложение: сохранение, замена повреждённого файла, ключ на флешке, блокировки главнее настроек."""

import json
import os
from datetime import datetime
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app import config, runtime, settings_form, winapi
from app.config import Config, Settings
from app.core import Core, key_hash, key_matches
from app.failsafe import ErrorThrottle
from app.runtime import Runtime
from app.texts import EN, RU, UK
from app.ui_settings import SettingsWindow

DAY = datetime(2026, 12, 6, 14, 0)
NIGHT = datetime(2026, 12, 6, 3, 0)


class Calls:
    """Трей и окна: записывает, какие методы вызваны."""

    def __init__(self):
        self.names = []

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.names.append(name)


class Journal:
    def __init__(self):
        self.events = []

    def log(self, events):
        self.events.extend(events)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return DAY


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Runtime без окон: настоящий config.json во временной папке, часы дневные."""
    monkeypatch.setattr(runtime, "datetime", Clock)
    path = tmp_path / config.CONFIG_NAME
    config.save(path, Config())
    rt = Runtime.__new__(Runtime)
    rt.cfg_path, rt.data, rt.test, rt.test_key_dir = path, tmp_path, False, None
    rt.cfg = config.load(path)
    rt.core = Core(rt.cfg.settings, DAY)
    rt.storage = Journal()
    rt.tray, rt.report, rt.warn, rt.settings_ui = Calls(), Calls(), Calls(), Calls()
    rt._throttle = ErrorThrottle()
    rt._cfg_mtime, rt._cfg_checked = rt._mtime(), 0.0
    rt._flash_root = rt.flash_secret = None
    return rt


def test_limits_wait_for_the_morning_and_the_language_applies_at_once(app):
    saved, message, broken = app.save_settings({"flash_unlocks_per_night": "1"}, "en", False)
    assert (saved, broken) == (True, False)
    assert message == EN["settings_saved_later"].format(morning="08:00")
    assert app.cfg.texts == EN
    assert app.core.s.flash_unlocks_per_night == 7  # действует прежнее
    assert app.core.pending_settings.flash_unlocks_per_night == 1
    assert config.load(app.cfg_path).settings.flash_unlocks_per_night == 1
    assert "refresh_menu" in app.tray.names
    pending, saved_event = app.storage.events
    assert pending.kind == "settings_pending"
    assert pending.payload["settings"]["flash_unlocks_per_night"] == 1
    assert pending.payload["until"] == "2026-12-07T08:00"  # сохранение в 14:00 ждёт утра следующего дня
    assert (saved_event.kind, saved_event.payload) == ("settings_saved", {"changed": ["flash_unlocks_per_night"], "language": "en"})


def test_language_alone_does_not_wait(app):
    assert app.save_settings({}, "uk", False) == (True, UK["settings_saved"], False)


def test_wrong_value_names_the_field_and_keeps_the_file(app):
    before = app.cfg_path.read_bytes()
    saved, message, broken = app.save_settings({"break_interval_min": "2"}, "ru", False)
    assert (saved, broken) == (False, False)
    assert message == RU["settings_error_number"].format(field=RU["settings_break_interval"], lo=5, hi=240)
    assert app.cfg_path.read_bytes() == before


def test_broken_file_shows_the_pending_interval_and_replacing_keeps_it(app):
    """Файл повреждён: окно показывает последние запрошенные настройки, а «Заменить файл» не сбрасывает интервал на умолчание."""
    app.core = Core(Settings(break_interval_min=45), DAY)
    app.core.restore_pending(Settings(break_interval_min=50), datetime(2026, 12, 7, 8, 0))
    app.cfg_path.write_text("{broken", encoding="utf-8")
    shown = settings_form.form_values(Settings(break_interval_min=50))["break_interval_min"]
    assert app._settings_view()["values"]["break_interval_min"] == shown
    saved, _, broken = app.save_settings({"snooze_min": "5"}, "ru", True)
    assert (saved, broken) == (True, False)
    assert config.load(app.cfg_path).settings.break_interval_min == 50


def test_broken_file_is_replaced_only_on_request_and_a_copy_is_kept(app):
    app.cfg.usb_key_sha256 = "отпечаток"  # из последнего удачного чтения
    app.cfg_path.write_text("{broken", encoding="utf-8")
    saved, _, broken = app.save_settings({"snooze_min": "5"}, "ru", False)
    assert (saved, broken) == (False, True)
    assert app.cfg_path.read_text(encoding="utf-8") == "{broken"
    saved, _, broken = app.save_settings({"snooze_min": "5"}, "ru", True)
    assert (saved, broken) == (True, False)
    assert (app.data / "config.json.bak").read_text(encoding="utf-8") == "{broken"
    fresh = config.load(app.cfg_path)
    assert (fresh.settings.snooze_min, fresh.usb_key_sha256) == (5, "отпечаток")


def test_broken_file_found_on_a_reload_changes_nothing(app):
    """Файл испортили во время работы: настройки не меняются, отложенного изменения нет, причина попадает в журнал."""
    before = app.core.s
    app.cfg_path.write_text("{broken", encoding="utf-8")
    app._cfg_mtime = None
    app._reload_config(DAY)
    assert app.core.s == before
    assert app.core.pending_settings is None
    assert [e.kind for e in app.storage.events] == ["config_invalid"]


def test_emergency_codes_cannot_be_switched_off_without_a_key(app):
    before = app.cfg_path.read_bytes()
    saved, message, broken = app.save_settings({"emergency_unlocks_per_night": "0"}, "ru", False)
    assert (saved, broken) == (False, False)
    assert message == RU["settings_error_no_exit"]
    assert app.cfg_path.read_bytes() == before  # ничего не записано


def test_emergency_codes_can_be_switched_off_once_a_key_exists(app):
    cfg = config.load(app.cfg_path)
    cfg.usb_key_sha256 = "отпечаток"
    config.save(app.cfg_path, cfg)
    saved, _, broken = app.save_settings({"emergency_unlocks_per_night": "0", "flash_unlocks_per_night": "0"}, "ru", False)
    assert (saved, broken) == (False, False)  # оба способа выключены: выхода нет, так нельзя
    saved, _, broken = app.save_settings({"emergency_unlocks_per_night": "0"}, "ru", False)
    assert (saved, broken) == (True, False)
    assert config.load(app.cfg_path).settings.emergency_unlocks_per_night == 0


def test_file_edited_by_hand_into_no_exit_is_replaced_only_on_request(app):
    app.cfg_path.write_text(json.dumps({"settings": {"emergency_unlocks_per_night": 0}}), encoding="utf-8")
    saved, _, broken = app.save_settings({"snooze_min": "5"}, "ru", False)
    assert (saved, broken) == (False, True)  # без ключа ноль для экстренных кодов не принимаем: файл ждёт согласия
    saved, _, broken = app.save_settings({"snooze_min": "5"}, "ru", True)
    assert (saved, broken) == (True, False)
    fresh = config.load(app.cfg_path)
    assert (fresh.settings.snooze_min, fresh.settings.emergency_unlocks_per_night) == (5, 3)  # последние рабочие настройки


def test_key_made_in_the_window_is_used_at_once(app, tmp_path):
    folder = tmp_path / "stick"
    folder.mkdir()
    app.test, app.test_key_dir = True, str(folder)
    app.core = Core(config.short_settings(), DAY)
    app.flash_secret = "прежний"
    done, message = app.make_key(str(folder) + os.sep)
    assert done, message
    assert key_matches((folder / winapi.KEY_FILE).read_text(encoding="utf-8"), app.cfg.usb_key_sha256)
    assert app.flash_secret is None
    assert app.storage.events[-1].kind == "usb_key_created"


def test_status_lists_drives_and_forbids_the_key_at_night(app, monkeypatch):
    monkeypatch.setattr(winapi, "removable_roots", lambda extra: {"E:\\", "F:\\"})
    monkeypatch.setattr(winapi, "volume_label", lambda root: "KINGSTON" if root == "E:\\" else None)
    status = app._settings_status(DAY)
    assert status["drives"] == [("E:\\", "E:  KINGSTON")]  # картридер без карты не показываем
    assert (status["key_present"], status["key_blocked"]) == (False, "")
    assert "UTC" in status["clock"] and "Standard Time" not in status["clock"]  # внутреннее имя пояса не показываем
    assert app._settings_status(NIGHT)["key_blocked"] == RU["usb_night"].format(report="01:45", morning="08:00")


def test_key_button_switch_waits_for_the_morning(app):
    cfg = config.load(app.cfg_path)
    cfg.usb_key_sha256 = "отпечаток"
    config.save(app.cfg_path, cfg)
    saved, message, broken = app.save_settings({"usb_one_click": True}, "ru", False)
    assert (saved, broken) == (True, False)
    assert message == RU["settings_saved_later"].format(morning="08:00")
    assert app.core.s.usb_one_click is False  # действует прежнее, как у остальных лимитов
    assert app.core.pending_settings.usb_one_click is True


def test_key_button_click_reads_the_drive_again(app, monkeypatch):
    secret = "ab" * 32
    app.cfg.usb_key_sha256 = key_hash(secret)
    app.core = Core(replace(Settings(), usb_one_click=True), NIGHT)
    app.core.restore_night(datetime(2026, 12, 6, 1, 45), 0, 0, None)
    app.core.tick(NIGHT, 0.0, 0, 1000.0)
    assert app.core.lock_visible
    app._flash_root, app.flash_secret = "E:\\", secret
    monkeypatch.setattr(winapi, "read_key", lambda root: secret + "\n")
    assert app.key_unlock() == ""
    assert app.core.flash_used == 1 and app.core.unlock_from == DAY
    # Флешку вынули или ключ на ней подменили после последнего опроса: читаем заново и не открываем
    app.core = Core(replace(Settings(), usb_one_click=True), NIGHT)
    app.core.restore_night(datetime(2026, 12, 6, 1, 45), 0, 0, None)
    app.core.tick(NIGHT, 0.0, 0, 1000.0)
    app._flash_root, app.flash_secret = "E:\\", secret
    monkeypatch.setattr(winapi, "read_key", lambda root: "чужой ключ")
    assert app.key_unlock() == RU["key_click_missing"]
    assert app.core.flash_used == 0 and app.core.unlock_from is None
    assert (app._flash_root, app.flash_secret) == (None, None)


def test_settings_do_not_open_over_a_lock(app):
    app.core = SimpleNamespace(break_visible=False, lock_visible=True)
    app.open_settings()
    assert app.settings_ui.names == []
    app.core = SimpleNamespace(break_visible=False, lock_visible=False)
    app.open_settings()
    assert app.settings_ui.names == ["open"]


def test_lock_closes_the_settings_window(app):
    app._sync_settings("night", NIGHT)
    assert app.settings_ui.names == ["close"]


def test_error_in_the_settings_window_does_not_reach_the_failsafe(app):
    class Broken(Calls):
        def refresh(self, status):
            raise RuntimeError("окно сломалось")

    app.settings_ui = Broken()
    app._sync_settings(None, DAY)  # исключение не выходит наружу: иначе десять таких сняли бы блокировки
    assert app.settings_ui.names == ["close"]
    assert "окно сломалось" in (app.data / "error.log").read_text(encoding="utf-8")


def test_file_reloaded_during_setup_does_not_finish_the_setup(app):
    """Ключ записан на флешку до первого «Сохранить»: периодическая перезагрузка файла не должна закрыть первую настройку."""
    app.core = Core(app.cfg.settings, DAY, setup_open=True)
    config.save(app.cfg_path, replace(app.cfg, usb_key_sha256="ab" * 32))
    app._cfg_mtime = None
    app._reload_config(DAY)
    assert app.core.setup_open


def test_real_window_saves_through_the_runtime(root, app, monkeypatch):
    monkeypatch.setattr(winapi, "foreground", lambda hwnd: None)
    app.settings_ui = SettingsWindow(root, view=app._settings_view, on_save=app.save_settings, on_key=app.make_key)
    app.open_settings()
    try:
        app.settings_ui._vars["break_interval_min"].set("45")
        app.settings_ui._save_button.invoke()
        assert config.load(app.cfg_path).settings.break_interval_min == 45
        assert app.settings_ui._message.cget("text") == RU["settings_saved_later"].format(morning="08:00")
    finally:
        app.settings_ui.close()
