"""USB-ключ: новый секрет на флешку и его отпечаток в config.json. Общее для окна настроек и команды --make-usb-key."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from . import config, winapi
from .config import Settings
from .core import key_hash, new_usb_secret, usb_key_allowed


def create(
    target: str, cfg_path: Path, now: datetime, test: bool, *, active: Settings | None = None, language: str = "ru"
) -> tuple[bool, str]:
    """Пишет ключ на диск target («E:», в тесте можно папку). Возвращает (получилось, сообщение на языке из файла).
    active — настройки, действующие сейчас: окно настроек передаёт их, чтобы перенесённое на завтра расписание
    не открыло создание ключа ночью. language — язык, если файла настроек ещё нет."""
    cfg, config_error = config.load_for_start(cfg_path, language)
    t = cfg.texts
    if config_error:
        return False, t["usb_config_broken"].format(error=f"config.json: {config_error}")
    settings = active or (config.short_settings() if test else cfg.settings)
    if not usb_key_allowed(now, settings):
        return False, t["usb_night"].format(report=settings.report_time, morning=settings.morning_time)
    drive = re.fullmatch(r"([A-Za-z]):\\?", target)
    if drive:
        root = f"{drive.group(1).upper()}:\\"
        if root not in winapi.removable_roots([]):
            return False, t["usb_not_removable"].format(drive=root)
    elif test and os.path.isdir(target):
        root = os.path.join(target, "")
    else:
        return False, t["usb_need_letter"]
    secret = new_usb_secret()
    previous = cfg.usb_key_sha256
    cfg.usb_key_sha256 = key_hash(secret)
    # Сначала файл настроек, потом флешка: сбой файла не оставляет новый ключ на флешке при прежнем отпечатке.
    try:
        config.save(cfg_path, cfg)
    except OSError as exc:
        cfg.usb_key_sha256 = previous
        return False, t["settings_save_failed"].format(error=exc)
    try:
        winapi.write_key(root, secret)
    except OSError as exc:  # например, флешка защищена от записи или её уже вынули: отпечаток возвращаем, прежняя флешка остаётся рабочей
        cfg.usb_key_sha256 = previous
        try:
            config.save(cfg_path, cfg)
        except OSError as save_exc:  # и файл не вернулся: отпечаток уже не совпадает с прежней флешкой
            return False, "\n".join((t["usb_write_failed"].format(error=exc), t["settings_save_failed"].format(error=save_exc)))
        return False, t["usb_write_failed"].format(error=exc)
    return True, t["usb_done"].format(path=root + winapi.KEY_FILE)
