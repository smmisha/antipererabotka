"""Настройки после перезапуска: действующие берутся из журнала, отложенные ждут утра и не применяются сразу.

Перезапуск — самый короткий путь обойти правило «изменения вступают утром»: без журнала файл, сохранённый ночью, применился бы сразу."""

import json
from dataclasses import replace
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


# Программы, ночное действие и фон: днём сразу, ночью утром

NOON = datetime(2026, 12, 5, 14, 0)
WISHED = Settings(
    snooze_min=5, allowed_programs=("Zoom.exe",), night_action="shutdown", night_action_ack=("shutdown",), lock_background="lake"
)


def in_force(s):
    """Что действует: (программы, ночное действие вместе с согласием, фон, обычная настройка)."""
    assert (s.night_action == "shutdown") == (s.night_action_ack == ("shutdown",))  # согласие и действие ходят вместе
    return s.allowed_programs == ("Zoom.exe",), s.night_action == "shutdown", s.lock_background == "lake", s.snooze_min == 5


@pytest.mark.parametrize(
    ("when", "first", "at_once", "expected"),
    [
        (NOON, False, False, (True, True, True, False)),
        (NOON, False, True, (True, True, True, True)),
        (NOON, True, False, (True, True, True, True)),
        (NOON, True, True, (True, True, True, True)),
        (NIGHT, False, False, (False, False, True, False)),
        (NIGHT, False, True, (False, False, True, True)),
        (NIGHT, True, False, (True, False, True, True)),
        (NIGHT, True, True, (True, False, True, True)),
    ],
)
def test_when_a_saved_change_applies(tmp_path, when, first, at_once, expected):
    base, wished = Settings(apply_changes_now=at_once), replace(WISHED, apply_changes_now=at_once)
    core = Core(base, when, setup_open=first)
    core.request_settings(wished, when)
    assert in_force(core.s) == expected
    events = [e for e in core.take_events() if e.kind.startswith("settings")]
    waits = not all(expected)
    assert [e.kind for e in events] == ["settings_changed"] + ["settings_pending"] * waits  # чтение журнала сбрасывает отложенное на settings_changed
    assert (core.pending_settings == wished) == waits

    rt = restart(tmp_path, wished, journal=[settings_event(DAY0, base), *events])  # перезапуск ничего не ускоряет и не теряет
    again = rt._core_for_start(when, setup_open=False)
    assert in_force(again.s) == expected and again.pending_settings == core.pending_settings
    assert again.take_events() == []
    for one in (core, again):
        one.tick(datetime(2026, 12, 6, 7, 59, 59) if when is NIGHT else when, 0.0, 1000, 1e9)
        assert in_force(one.s) == expected
        one.tick(MORNING, 0.0, 1001, 1e9)
        assert one.s == wished and one.pending_settings is None


def test_background_alone_never_waits():
    for when in (NOON, NIGHT, datetime(2026, 12, 6, 2, 30)):
        core = Core(Settings(), when)
        core.request_settings(Settings(lock_background="yard"), when)
        assert core.s.lock_background == "yard" and core.pending_settings is None
        assert [e.kind for e in core.take_events()] == ["settings_changed"]


def test_later_save_replaces_the_waiting_one():
    core = Core(Settings(), NIGHT)
    core.request_settings(WISHED, NIGHT)
    core.request_settings(replace(WISHED, night_action="sleep"), NIGHT)
    core.request_settings(Settings(lock_background="lake"), NIGHT)  # всё, кроме фона, вернули
    assert core.pending_settings is None
    assert [e.payload["settings"] for e in core.take_events() if e.kind == "settings_pending"][-1] is None
    core.tick(MORNING, 0.0, 1000, 1e9)
    assert core.s == Settings(lock_background="lake")


@pytest.mark.parametrize("first", [False, True])
def test_action_does_not_start_in_the_night_that_the_same_save_begins(first):
    """«Сразу» сдвигает начало ночи на прошедшее время: ночь идёт уже сейчас, и её действие остаётся прежним."""
    now = datetime(2026, 12, 6, 0, 30)
    new = replace(WISHED, apply_changes_now=True, report_time="00:10", reminder_time="00:20", night_time="00:25")
    core = Core(Settings(apply_changes_now=True), now, setup_open=first)
    core.request_settings(new, now)
    core.tick(now, 0.0, 1000, 1e9)
    assert core.lock_visible and core.s.report_time == "00:10"
    assert core.s.night_action == "sleep" and core.pending_settings.night_action == "shutdown"
    core.tick(MORNING, 0.0, 1001, 1e9)
    assert core.s == new


def test_action_does_not_start_in_a_night_prolonged_by_the_same_save():
    """Утро перенесли на 10:00, сохранив ночью. В 08:00 расписание вступает, ночь продолжается, а новое действие ждёт её конца."""
    new = replace(WISHED, morning_time="10:00", ai_cap_time="10:00")
    core = Core(Settings(), NIGHT)
    core.request_settings(new, NIGHT)
    core.take_events()
    events = core.tick(MORNING, 0.0, 1000, 1e9)
    assert core.lock_visible and core.s.morning_time == "10:00" and core.s.night_action == "sleep"
    assert [e.kind for e in events if e.kind.startswith("settings")] == ["settings_changed", "settings_pending"]
    core.tick(datetime(2026, 12, 6, 10, 0), 0.0, 1001, 1e9)
    assert core.s == new and core.pending_settings is None


def test_waiting_change_applies_when_the_computer_was_off_all_day(tmp_path):
    """Сохранили ночью, включили компьютер через сутки, снова ночью: утро уже было, действие вступает сразу."""
    rt = restart(tmp_path, WISHED, journal=[settings_event(DAY0, Settings()), pending_event(DAY0, WISHED, MORNING)])
    now = datetime(2026, 12, 7, 2, 30)
    core = rt._core_for_start(now, setup_open=False)
    core.tick(now, 0.0, 1000, 1e9)
    assert core.s == WISHED and core.pending_settings is None


@pytest.mark.parametrize("when", [NOON, NIGHT])
def test_old_file_and_old_journal_change_nothing(tmp_path, when):
    """Файл и журнал прошлой версии не знают новых полей: действуют умолчания, ничего не ждёт и ничего не пишется."""
    names = ("allowed_programs", "night_action", "night_action_ack", "lock_background", "break_move")
    old = {k: v for k, v in config.settings_payload(Settings()).items() if k not in names}
    rt = restart(tmp_path, Settings(), journal=[Event("settings_changed", DAY0, {"settings": old})])
    rt.cfg_path.write_text(json.dumps({"settings": old}), encoding="utf-8")
    rt.cfg = config.load(rt.cfg_path)
    rt.settings = rt.cfg.settings
    core = rt._core_for_start(when, setup_open=False)
    assert core.s == Settings()
    assert core.pending_settings is None and core.take_events() == []


def test_first_setup_at_night_that_changes_only_the_action_records_what_is_in_force(tmp_path):
    """Действует прежний набор, но журнал его ещё не знает: без снимка перезапуск не нашёл бы, что действует до утра."""
    wished = Settings(night_action="shutdown", night_action_ack=("shutdown",))
    core = Core(Settings(), NIGHT, setup_open=True)
    core.request_settings(wished, NIGHT)
    events = core.take_events()
    assert [e.kind for e in events] == ["night_skip", "settings_changed", "settings_pending"]
    assert events[1].payload["settings"] == config.settings_payload(Settings())
    again = restart(tmp_path, wished, journal=events)._core_for_start(NIGHT, setup_open=False)
    assert again.s == Settings() and again.pending_settings == wished
