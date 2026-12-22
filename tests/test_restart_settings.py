"""Настройки после перезапуска: действующие берутся из журнала, отложенные ждут утра и не применяются сразу.

Перезапуск — самый короткий путь обойти правило «изменения вступают утром»: без журнала файл, сохранённый ночью, применился бы сразу."""

from datetime import datetime

import pytest

from app import config
from app.__main__ import restore_journal_settings
from app.config import Config, Settings
from app.core import Core, Event
from app.runtime import Runtime
from app.storage import Storage

DAY0 = datetime(2026, 12, 5, 12, 0)  # когда настройки сохранили в прошлый раз
NIGHT = datetime(2026, 12, 6, 1, 50)  # до блокировки: отложенное ждёт утра, 08:00
MORNING = datetime(2026, 12, 6, 8, 0)


def settings_event(at, settings):
    return Event("settings_changed", at, {"settings": config.settings_payload(settings)})


def pending_event(at, settings, until):
    return Event("settings_pending", at, {"settings": config.settings_payload(settings), "until": until.isoformat(timespec="minutes")})


def restart(tmp_path, file_settings, journal=(), usb=""):
    """Runtime в том виде, в каком его поднимает start() до окон: журнал, файл настроек и ключ."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(list(journal))
    path = tmp_path / config.CONFIG_NAME
    config.save(path, Config(settings=file_settings, usb_key_sha256=usb))
    rt = Runtime.__new__(Runtime)
    rt.data, rt.cfg_path, rt.test, rt.storage, rt._config_error = tmp_path, path, False, storage, None
    rt.cfg = config.load(path)
    rt.settings = rt.cfg.settings
    return rt


def start_after_deleted_file(tmp_path, journal):
    """config.json удалён, журнал цел: та же последовательность, что в main() и при запуске (сначала восстановление файла)."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(list(journal))
    path = tmp_path / config.CONFIG_NAME
    cfg = Config()
    config.save(path, cfg)  # загрузка без файла создаёт его с умолчаниями
    restore_journal_settings(path, cfg, storage)
    rt = Runtime.__new__(Runtime)
    rt.data, rt.cfg_path, rt.test, rt.storage, rt._config_error = tmp_path, path, False, storage, None
    rt.cfg = config.load(path)
    rt.settings = rt.cfg.settings
    return rt._core_for_start(NIGHT, setup_open=False), path


def test_deleted_file_with_only_a_pending_change_keeps_sixty_until_the_morning(tmp_path):
    """Старая установка: журнал знает только отложенное изменение. Умолчание 30 не должно стать действующим, отложенное — сброситься."""
    core, path = start_after_deleted_file(tmp_path, [pending_event(DAY0, Settings(break_interval_min=45), MORNING)])
    assert core.s.break_interval_min == 60
    assert core.pending_settings.break_interval_min == 45
    assert config.load(path).settings.break_interval_min == 45


def test_deleted_file_keeps_the_applied_interval_and_the_pending_change(tmp_path):
    """Файл пересоздан: действует применённый интервал, а отложенное изменение не заменяется значением из файла."""
    core, path = start_after_deleted_file(
        tmp_path,
        [settings_event(DAY0, Settings(break_interval_min=45)), pending_event(DAY0, Settings(break_interval_min=50), MORNING)],
    )
    assert core.s.break_interval_min == 45
    assert core.pending_settings.break_interval_min == 50
    assert config.load(path).settings.break_interval_min == 50


def test_deleted_file_with_an_empty_journal_gets_the_defaults(tmp_path):
    """Новая установка: журнал пуст, файл с умолчаниями — правильное поведение, в журнал ничего не восстанавливаем."""
    core, path = start_after_deleted_file(tmp_path, [])
    assert core.s == Settings()
    assert config.load(path).settings == Settings()


def test_change_saved_before_the_restart_waits_for_the_morning(tmp_path):
    rt = restart(tmp_path, Settings(flash_unlocks_per_night=1), journal=[settings_event(DAY0, Settings())])
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 7  # действует прежнее, как до перезапуска
    assert core.pending_settings.flash_unlocks_per_night == 1
    core.tick(MORNING, 0.0, 1000, 1.0)
    assert core.s.flash_unlocks_per_night == 1


def test_pending_change_keeps_its_morning_after_a_missed_deadline(tmp_path):
    """Окно настроек сохранили в 23:00, программа была выключена и включилась в 09:30: изменение уже должно действовать."""
    saved = Settings(flash_unlocks_per_night=1)
    rt = restart(
        tmp_path,
        saved,
        journal=[settings_event(DAY0, Settings()), pending_event(DAY0, saved, MORNING)],
    )
    core = rt._core_for_start(datetime(2026, 12, 6, 9, 30), setup_open=False)
    core.tick(datetime(2026, 12, 6, 9, 30), 0.0, 1000, 1.0)
    assert core.s.flash_unlocks_per_night == 1  # срок 08:00 уже прошёл: пересчитывать его на завтра нельзя


def test_file_changed_while_the_program_was_off_waits_for_the_next_morning(tmp_path):
    rt = restart(tmp_path, Settings(flash_unlocks_per_night=1), journal=[settings_event(DAY0, Settings())])
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.pending_settings.flash_unlocks_per_night == 1
    assert core.pending_settings is not None and core.s.flash_unlocks_per_night == 7


def test_reverted_file_clears_the_pending_change(tmp_path):
    saved = Settings(flash_unlocks_per_night=1)
    rt = restart(tmp_path, Settings(), journal=[settings_event(DAY0, Settings()), pending_event(DAY0, saved, MORNING)])
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.pending_settings is None


def test_without_a_journal_the_file_is_the_active_set_and_is_recorded(tmp_path):
    rt = restart(tmp_path, Settings(flash_unlocks_per_night=1))
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 1
    assert core.pending_settings is None
    events = core.take_events()
    assert [(e.kind, e.payload["settings"]["flash_unlocks_per_night"]) for e in events] == [("settings_changed", 1)]


def test_journal_snapshot_that_breaks_the_night_exit_is_ignored(tmp_path):
    """Снимок с нулём экстренных кодов и без ключа на флешке не даёт выхода ночью: берём файл."""
    unsafe = Settings(emergency_unlocks_per_night=0)
    rt = restart(tmp_path, Settings(), journal=[settings_event(DAY0, unsafe)])
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.emergency_unlocks_per_night == Settings().emergency_unlocks_per_night


def test_setup_adds_no_pending_change(tmp_path):
    """Первая настройка при установке: пока её не сохранили, отложенных изменений быть не может."""
    rt = restart(tmp_path, Settings(flash_unlocks_per_night=1), journal=[settings_event(DAY0, Settings())])
    core = rt._core_for_start(NIGHT, setup_open=True)
    assert core.pending_settings is None


def test_saving_outside_the_morning_rule_records_the_deadline(tmp_path):
    rt = restart(tmp_path, Settings(), journal=[settings_event(DAY0, Settings())])
    core = rt._core_for_start(NIGHT, setup_open=False)
    core.take_events()
    core.request_settings(Settings(flash_unlocks_per_night=1), NIGHT)
    (pending,) = [e for e in core.take_events() if e.kind == "settings_pending"]
    assert pending.payload["until"] == "2026-12-06T08:00"
    assert pending.payload["settings"]["flash_unlocks_per_night"] == 1


def test_first_setup_saved_unchanged_then_a_day_change_waits_after_a_restart(tmp_path):
    """Первую настройку сохранили без изменений, днём поменяли: перезапуск до утра не должен применить изменение сразу."""
    setup = Core(Settings(), DAY0, setup_open=True)
    setup.request_settings(Settings(), DAY0)
    changed = Settings(flash_unlocks_per_night=1)
    setup.request_settings(changed, DAY0)
    rt = restart(tmp_path, changed, journal=setup.take_events())
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 7
    assert core.pending_settings.flash_unlocks_per_night == 1


def test_pending_without_a_snapshot_waits_for_the_morning(tmp_path):
    """В журнале есть отложенное изменение, а действующего снимка нет: до него действовали умолчания, изменение ждёт утра."""
    changed = Settings(flash_unlocks_per_night=1)
    rt = restart(tmp_path, changed, journal=[pending_event(DAY0, changed, MORNING)])
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 7
    core.tick(MORNING, 0.0, 1000, 1.0)
    assert core.s.flash_unlocks_per_night == 1


@pytest.mark.parametrize("payload", ["[]", "{broken"])
def test_a_damaged_settings_row_does_not_stop_the_start(tmp_path, payload):
    """Испорченная строка журнала: запуск продолжается, остальные строки не теряются."""
    rt = restart(tmp_path, Settings(flash_unlocks_per_night=1), journal=[settings_event(DAY0, Settings())])
    rt.storage.db.execute("UPDATE events SET payload = ? WHERE kind = 'settings_changed'", (payload,))
    rt.storage.db.commit()
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 1  # снимка нет: действует файл, запуск не падает


def test_pending_with_a_timezone_offset_in_the_journal_is_ignored(tmp_path):
    """Срок с часовым поясом попал в журнал вручную: местное время ядра с ним несравнимо, такую запись не берём и не падаем."""
    saved = Settings(flash_unlocks_per_night=1)
    bad = Event("settings_pending", DAY0, {"settings": config.settings_payload(saved), "until": "2026-12-06T08:00+03:00"})
    rt = restart(tmp_path, saved, journal=[settings_event(DAY0, Settings()), bad])
    core = rt._core_for_start(NIGHT, setup_open=False)
    core.tick(NIGHT, 0.0, 1000, 1.0)
    core.tick(MORNING, 0.0, 1000, 1.0)
    assert core.s.flash_unlocks_per_night == 1


def test_a_change_saved_after_a_clock_rollback_keeps_its_deadline(tmp_path):
    """Часы откатили назад: отложенное изменение записано позже применённого, но с более ранним временем. Важен порядок записи."""
    changed = Settings(flash_unlocks_per_night=1)
    rt = restart(
        tmp_path,
        changed,
        journal=[settings_event(datetime(2026, 12, 5, 10, 0), Settings()), pending_event(datetime(2026, 12, 5, 9, 0), changed, MORNING)],
    )
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.s.flash_unlocks_per_night == 7
    assert core.pending_settings.flash_unlocks_per_night == 1


def test_broken_start_with_an_empty_journal_records_sixty_minutes_in_force(tmp_path):
    """Файл битый, журнал пуст: действуют прежние 60 минут (умолчание новой установки 30 сюда не относится), и журнал записывает их как действующие. Без записи перезапуск после правки файла
    при выключенной программе применил бы его сразу, минуя правило утра."""
    rt = Runtime.__new__(Runtime)
    rt.data, rt.cfg_path, rt.test = tmp_path, tmp_path / config.CONFIG_NAME, False
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.cfg, rt.settings, rt._config_error = Config(), Settings(), "config.json: не читается"
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert [(e.kind, e.payload["settings"]["break_interval_min"], e.payload["settings"]["flash_unlocks_per_night"]) for e in core.take_events()] == [("settings_changed", 60, 7)]


def test_broken_config_file_does_not_replace_the_working_settings_in_the_morning(tmp_path):
    """Файл не прочитан: умолчания от битого файла не заменяют утром действующие настройки из журнала."""
    rt = restart(tmp_path, Settings(), journal=[settings_event(DAY0, Settings(flash_unlocks_per_night=1))])
    rt.settings = Settings()  # так start() берёт умолчания, если файл не читается
    rt._config_error = "config.json: не читается"
    core = rt._core_for_start(NIGHT, setup_open=False)
    assert core.pending_settings is None
    core.tick(MORNING, 0.0, 1000, 1.0)
    assert core.s.flash_unlocks_per_night == 1
