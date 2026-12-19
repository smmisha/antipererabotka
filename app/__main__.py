"""Точка входа: python -m app [--test] [--make-usb-key ДИСК] [--test-key-dir ПАПКА]."""

from __future__ import annotations

import argparse
import sqlite3
import sys
import traceback
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox

from . import ai_watch, config, usbkey, winapi
from .core import night_for
from .failsafe import append_error_log
from .runtime import Runtime
from .storage import Storage
from .tray import set_window_icon

MUTEX_NORMAL = "Local\\antipererabotka-main"
MUTEX_TEST = "Local\\antipererabotka-test"


def open_storage(path: Path) -> Storage:
    """Журнал нужен, но блокировка не должна пропадать из-за него: если файл не открылся, работаем в памяти и пишем причину."""
    try:
        return Storage(path)
    except (sqlite3.Error, OSError) as exc:
        append_error_log(path.parent, f"Журнал не открылся, события этого запуска не сохранятся на диск: {exc}")
        return Storage(Path(":memory:"))


def is_first_run(cfg_existed: bool, storage: Storage) -> bool:
    """Первый запуск: файла настроек не было и журнал пуст. Файл, удалённый вручную, первым запуском не считаем: иначе настройка открыла бы обход ночи."""
    return not cfg_existed and not storage.has_history()


def make_usb_key(target: str, test: bool) -> int:
    """Команда из PowerShell. То же самое делает кнопка в окне настроек."""
    cfg_path = config.data_dir(test) / config.CONFIG_NAME
    done, message = usbkey.create(target, cfg_path, datetime.now(), test, language=winapi.ui_language())
    print(message)
    return 0 if done else 1


def watch_ai() -> int:
    """Калибровка порогов ИИ: без окон и блокировок, только запись CPU и IO в ai_watch.log тестовой папки."""
    try:
        ai_watch.watch(config.data_dir(True) / config.AI_LOG_NAME, lambda: winapi.ai_process_trees(config.AI_PROCESSES))
    except KeyboardInterrupt:
        pass
    return 0


def command_name(program: str) -> str:
    """Чем запускать команды из PowerShell: из MSIX-пакета свой псевдоним, из папки проекта — Python."""
    return "antipererabotka" if Path(program).name.lower().startswith("antipererabotka") else "python -m app"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=command_name(sys.argv[0]), description="Блокировка экрана для воды и сна.")
    parser.add_argument("--test", action="store_true", help="тестовый режим: короткие интервалы, отдельная база")
    parser.add_argument("--make-usb-key", metavar="ДИСК", help="создать USB-ключ, например E:")
    parser.add_argument("--test-key-dir", metavar="ПАПКА", help="тест: папка, которая считается съёмным диском")
    parser.add_argument("--ai-watch", action="store_true", help="калибровка порогов ИИ: писать ai_watch.log (только с --test)")
    args = parser.parse_args(argv)
    if args.make_usb_key:
        return make_usb_key(args.make_usb_key, args.test)
    if args.ai_watch:
        if not args.test:
            parser.error("--ai-watch работает только вместе с --test")
        return watch_ai()

    data = config.data_dir(args.test)
    cfg_path = data / config.CONFIG_NAME
    cfg_existed = cfg_path.exists()  # раньше загрузки: та создаёт файл по умолчанию
    cfg, config_error = config.load_for_start(cfg_path, winapi.ui_language())  # новый файл — на языке Windows
    winapi.set_dpi_aware()
    winapi.set_error_mode()
    winapi.set_app_id()  # до первого окна: иначе панель задач покажет значок Python
    instance = winapi.single_instance(MUTEX_TEST if args.test else MUTEX_NORMAL)
    if instance is None:
        return 0
    storage = open_storage(data / config.DB_NAME)
    first_run = is_first_run(cfg_existed, storage)
    root = tk.Tk()
    root.withdraw()
    set_window_icon(root)
    if first_run and not args.test:
        now = datetime.now()
        night = night_for(now, cfg.settings)
        text = cfg.texts["first_run"].format(
            interval=int(cfg.settings.break_interval_min),
            report=cfg.settings.report_time,
            night=cfg.settings.night_time,
            morning=cfg.settings.morning_time,
        )
        if night.report <= now < night.morning:
            text += "\n\n" + cfg.texts["first_run_night"]
        messagebox.showinfo(cfg.texts["first_run_title"], text, parent=root)
    runtime = Runtime(
        root,
        data=data,
        cfg=cfg,
        storage=storage,
        test=args.test,
        test_key_dir=args.test_key_dir,
        config_error=config_error,
        first_run=first_run and not args.test,
    )
    try:
        runtime.start()
    except Exception:
        append_error_log(data, traceback.format_exc())  # без этого причина остаётся только в окне с ошибкой, которого нет у пользователя
        raise
    if runtime.core.setup_open:
        runtime.open_settings()  # пока настройки не сохранены, программа не работает: окно открываем при каждом запуске
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        runtime.shutdown()
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
