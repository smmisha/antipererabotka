import os
from dataclasses import replace
from datetime import datetime

from app import config
from app.config import Settings
from app.core import Core
from app.failsafe import ErrorThrottle
from app.runtime import Runtime
from app.texts import EN, RU, UK
from app.tray import Tray


def runtime_for(path, data):
    """Runtime без окна: _reload_config читает только эти поля."""
    rt = Runtime.__new__(Runtime)
    rt.cfg_path = path
    rt.data = data
    rt.test = False
    rt.storage = None
    rt.cfg = config.load(path)
    rt.core = Core(rt.cfg.settings, datetime(2026, 10, 26, 19, 0))
    rt._throttle = ErrorThrottle()
    rt._cfg_mtime = rt._mtime()
    rt._cfg_checked = 0.0
    return rt


class Calls:
    """Трей и окна: записывает, какие методы вызваны."""

    def __init__(self):
        self.names = []

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.names.append(name)


def test_language_change_applies_at_once_and_rebuilds_the_menu_and_windows(tmp_path):
    path = tmp_path / config.CONFIG_NAME
    config.save(path, config.Config())
    rt = runtime_for(path, tmp_path)
    rt.tray, rt.report, rt.warn = Calls(), Calls(), Calls()
    changed = config.load(path)
    config.set_language(changed, "en")
    config.save(path, changed)
    os.utime(path, ns=(10**18, 10**18 + 10**9))

    rt._reload_config(datetime(2026, 10, 26, 19, 36))

    assert rt.cfg.texts == EN
    assert (rt.tray.names, rt.report.names, rt.warn.names) == (["refresh_menu"], ["hide"], ["hide"])
    assert rt.core.pending_settings is None  # язык не настройка расписания: утра не ждёт


def test_tray_menu_labels_follow_the_current_texts():
    texts = dict(RU)
    tray = Tray(
        title=texts["app_name"],
        break_label=lambda: texts["tray_break_now"],
        break_enabled=lambda: False,
        on_break=lambda: None,
        stats_label=lambda: texts["tray_stats"],
        settings_label=lambda: texts["tray_settings"],
        on_stats=lambda: None,
        on_settings=lambda: None,
    )
    assert [item.text for item in tray.icon.menu] == [RU["tray_stats"], RU["tray_break_now"], RU["tray_settings"]]
    assert [item.enabled for item in tray.icon.menu] == [True, False, True]
    texts.update(UK)
    assert [item.text for item in tray.icon.menu] == [UK["tray_stats"], UK["tray_break_now"], UK["tray_settings"]]


def test_settings_file_that_could_not_be_read_is_read_again(tmp_path, monkeypatch):
    path = tmp_path / config.CONFIG_NAME
    config.save(path, config.Config())
    rt = runtime_for(path, tmp_path)

    changed = replace(config.Config(), settings=replace(Settings(), break_min_lock_s=120))
    config.save(path, changed)
    os.utime(path, ns=(10**18, 10**18 + 10**9))  # время изменения точно другое, чем при первом чтении

    real_load = config.load
    calls = []

    def load_busy_once(p):
        calls.append(p)
        if len(calls) == 1:
            raise PermissionError("файл занят другим процессом")
        return real_load(p)

    monkeypatch.setattr(config, "load", load_busy_once)
    now = datetime(2026, 10, 26, 19, 36)

    rt._reload_config(now)  # первое чтение не удалось
    assert rt.core._pending is None
    rt._cfg_checked = 0.0
    rt._reload_config(now)  # следующая проверка читает файл снова
    assert rt.core._pending is not None
    assert rt.core._pending[0].break_min_lock_s == 120
