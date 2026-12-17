"""Первая настройка: до сохранения программа ничего не показывает; после сохранения расписание меняется утром или сразу, как выбрал пользователь."""

from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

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


SKIP_TS = "2026-10-26T03:00:00"  # время строки пропуска ночи, как его пишет Core
PAYLOADS = (
    "[]",  # не объект
    "null",
    '"текст"',  # строка вместо объекта
    "5",  # число вместо объекта
    "true",  # логическое значение вместо объекта
    "{}",  # нет срока
    '{"until": null}',
    '{"until": 5}',  # срок не строка
    '{"until": ""}',  # пустой срок
    '{"until": "не дата"}',
    '{"until": "2026-10-26T08:00:00+00:00"}',  # срок с часовым поясом
)


def journal_with_night_skip(tmp_path, *rows):
    """Журнал со строками пропуска ночи: пары (время, текст payload). Storage.log кодирует payload через json.dumps и битый JSON
    не запишет, поэтому строки пишутся прямой вставкой: текст остаётся ровно тем, что задан в тесте."""
    rt = Runtime.__new__(Runtime)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.test = False
    rt.settings = NORMAL
    rt.cfg = config.Config()
    rt._config_error = None
    for ts, payload in rows:
        rt.storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (ts, "night_skip", payload))
    rt.storage.db.commit()
    return rt


def readable_night_skip_rows(rt):
    return rt.storage.events_since(("night_skip",), datetime(2000, 1, 1))


@pytest.mark.parametrize("payload", PAYLOADS)
def test_damaged_night_skip_row_gives_no_skip(tmp_path, payload):
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, payload))
    assert len(readable_night_skip_rows(rt)) == 1  # строка читается: отказ идёт от её данных, а не от пустого журнала
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) is None


@pytest.mark.parametrize("payload", PAYLOADS)
def test_damaged_night_skip_row_does_not_stop_the_night_lock(tmp_path, payload):
    """Запуск с испорченной строкой: к 02:02 ночь блокируется, как без пропуска."""
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, payload))
    assert len(readable_night_skip_rows(rt)) == 1
    core = rt._core_for_start(datetime(2026, 10, 26, 1, 50), setup_open=False)
    clock = Clock(core, datetime(2026, 10, 26, 1, 50))
    clock.run(12)  # 02:02
    assert clock.core.lock_visible


@pytest.mark.parametrize("payload", PAYLOADS)
def test_damaged_night_skip_row_does_not_stop_the_start(tmp_path, monkeypatch, payload):
    """Пункт (g) из «Найдено проверкой правки (e)»: испорченная строка пропуска ночи раньше роняла start() при каждом запуске вне тестового режима."""
    monkeypatch.setattr(Runtime, "_roots", lambda self: [])
    monkeypatch.setattr(Runtime, "_restore_night", lambda self, now: None)
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, payload))
    assert len(readable_night_skip_rows(rt)) == 1
    rt.cfg_path = tmp_path / config.CONFIG_NAME
    config.save(rt.cfg_path, rt.cfg)
    rt._first_run = False
    rt.data = tmp_path
    rt.tray = rt.root = MagicMock()
    rt.start()
    assert rt.core.s == NORMAL  # старт дошёл до ядра, построенного из настроек
    assert rt.core._night_skip_until is None  # пропуск ночи в ядро не попал
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) is None


@pytest.mark.parametrize("payload", PAYLOADS)
def test_damaged_last_row_closes_an_earlier_valid_skip(tmp_path, payload):
    """Решает последняя читаемая строка: испорченная последняя закрывает пропуск, который дала ранняя годная строка."""
    rt = journal_with_night_skip(tmp_path, ("2026-10-26T02:50:00", '{"until": "2026-10-26T08:00"}'), (SKIP_TS, payload))
    assert len(readable_night_skip_rows(rt)) == 2
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) is None


@pytest.mark.parametrize(
    "bad_row",
    [
        (SKIP_TS, '{не json'),  # JSON не читается
        ("не время", '{"until": "2026-10-26T09:00"}'),  # время не читается; срок другой, чтобы было видно, если строку всё же возьмут
    ],
)
def test_unreadable_later_row_is_ignored_like_in_the_rest_of_the_journal(tmp_path, bad_row):
    """Строку с нечитаемым временем или JSON журнал не отдаёт, как и для других видов событий: действует предыдущая читаемая строка."""
    rt = journal_with_night_skip(tmp_path, ("2026-10-26T02:50:00", '{"until": "2026-10-26T08:00"}'), bad_row)
    assert len(readable_night_skip_rows(rt)) == 1
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) == datetime(2026, 10, 26, 8, 0)


def test_valid_night_skip_row_reaches_the_core_at_start(tmp_path):
    """Годная строка пропуска доходит до ядра при запуске: до 08:00 ночью блокировки нет."""
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, '{"until": "2026-10-26T08:00"}'))
    core = rt._core_for_start(datetime(2026, 10, 26, 1, 50), setup_open=False)
    assert core._night_skip_until == datetime(2026, 10, 26, 8, 0)
    clock = Clock(core, datetime(2026, 10, 26, 1, 50))
    clock.run(12)  # 02:02
    assert not clock.core.lock_visible


def test_other_kinds_after_the_skip_row_do_not_change_it(tmp_path):
    """Пропуск решает строка своего вида: более поздние записи других видов его не сбрасывают."""
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, '{"until": "2026-10-26T08:00"}'))
    rt.storage.log([Event("settings_saved", datetime(2026, 10, 26, 3, 5))])
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) == datetime(2026, 10, 26, 8, 0)


def test_the_last_written_skip_row_wins_not_the_latest_time(tmp_path):
    """Порядок записи, а не времени: после отката часов время идёт назад, поэтому читается по порядку записи."""
    rt = journal_with_night_skip(
        tmp_path,
        (SKIP_TS, '{"until": "2026-10-26T08:00"}'),
        ("2026-10-26T02:50:00", '{"until": "2026-10-26T07:00"}'),
    )
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) == datetime(2026, 10, 26, 7, 0)


def test_empty_journal_gives_no_skip_and_the_night_lock_shows(tmp_path):
    """Пустой журнал не глушит ночную блокировку: пропуска нет, к 02:02 экран блокировки виден."""
    rt = journal_with_night_skip(tmp_path)
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) is None
    core = rt._core_for_start(datetime(2026, 10, 26, 1, 50), setup_open=False)
    clock = Clock(core, datetime(2026, 10, 26, 1, 50))
    clock.run(12)  # 02:02
    assert clock.core.lock_visible


def test_test_mode_does_not_take_the_skip_from_the_journal(tmp_path):
    """В тестовом режиме пропуск из журнала не берётся, даже если строка годная."""
    rt = journal_with_night_skip(tmp_path, (SKIP_TS, '{"until": "2026-10-26T08:00"}'))
    rt.test = True
    assert rt._night_skip_state(datetime(2026, 10, 26, 3, 30)) is None


def test_pending_change_row_is_not_taken_as_the_night_skip(tmp_path):
    """Пропуск даёт только строка night_skip. Отложенное изменение тоже хранит срок (until), но это срок вступления настроек, а не пропуска ночи."""
    rt = journal_with_night_skip(tmp_path)
    pending = {"settings": config.settings_payload(replace(NORMAL, flash_unlocks_per_night=1)), "until": "2026-10-26T08:00"}
    rt.storage.log([Event("settings_pending", datetime(2026, 10, 25, 15, 0), pending)])
    assert rt._night_skip_state(datetime(2026, 10, 26, 1, 50)) is None
    core = rt._core_for_start(datetime(2026, 10, 26, 1, 50), setup_open=False)
    assert core._night_skip_until is None
    clock = Clock(core, datetime(2026, 10, 26, 1, 50))
    clock.run(12)  # 02:02
    assert clock.core.lock_visible


def test_night_skip_survives_a_restart_once_settings_are_saved(tmp_path):
    """Первое сохранение днём при «утром» даёт пропуск ночи. После него журнал знает настройки, и перезапуск ночью идёт
    по ветке с сохранёнными настройками: пропуск должен сохраниться."""
    setup = Core(Settings(), datetime(2026, 10, 25, 15, 0), setup_open=True)
    setup.request_settings(Settings(), datetime(2026, 10, 25, 15, 0))
    rt = journal_with_night_skip(tmp_path)
    rt.storage.log(setup.take_events())
    assert rt._journal_settings()[0] is not None  # журнал знает действующие настройки: ветка с сохранёнными
    core = rt._core_for_start(datetime(2026, 10, 26, 1, 50), setup_open=False)
    assert core._night_skip_until == datetime(2026, 10, 26, 8, 0)
    clock = Clock(core, datetime(2026, 10, 26, 1, 50))
    clock.run(12)  # 02:02
    assert not clock.core.lock_visible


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
