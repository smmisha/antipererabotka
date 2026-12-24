"""Перевод часов и перезагрузка при запуске (PROMPT.md, «Перевод часов»).

Метка загрузки (время создания процесса System) и счётчик тиков решают, была ли перезагрузка: часы для этого не нужны.
Перевод часов ищем только в той же загрузке: прирост time.time() против прироста GetTickCount64, как в Core._check_time.
Днём перевод часов — только событие, ночью — ещё и обход. Winapi и время подменяются: проверяем решение, а не Windows."""

import sqlite3
import time as real_time
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app import config, winapi
from app import runtime as runtime_module
from app.config import Settings
from app.core import CLOCK_TOLERANCE_S, Core, bypass_event, clock_events, same_boot
from app.runtime import Runtime
from app.storage import Storage

SETTINGS = Settings()
BOOT = 134_423_242_621_031_565  # метка этой загрузки (FILETIME)
OTHER_BOOT = BOOT + 3_000_000_000_000  # метка другой загрузки
HOUR_MS = 3_600_000


class FakeTime:
    """Подмена модуля time в runtime: time() отдаёт показанные часы, остальное — настоящий модуль."""

    def __init__(self, wall: float):
        self._wall = wall

    def time(self) -> float:
        return self._wall

    def __getattr__(self, name):
        return getattr(real_time, name)


def patch_clock(monkeypatch, *, wall: float, ticks: int, boot: int) -> None:
    """Показанные часы, GetTickCount64 и метка загрузки в момент проверки."""
    monkeypatch.setattr(winapi, "boot_marker", lambda: boot)
    monkeypatch.setattr(winapi, "tick_ms", lambda: ticks)
    monkeypatch.setattr(runtime_module, "time", FakeTime(wall))


def make_runtime(tmp_path) -> Runtime:
    """Runtime с журналом и ядром, без окон: хватает для _restart_clock и записи heartbeat."""
    rt = Runtime.__new__(Runtime)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.core = Core(SETTINGS, datetime(2026, 12, 21, 1, 0))
    rt._beat_at = 0.0
    rt._beat_state = None
    rt._flush_at = 0.0
    rt._unflushed = 0.0
    rt.tray = rt.root = rt.guard = MagicMock()
    return rt


def start_runtime(tmp_path) -> Runtime:
    """Runtime в том виде, в каком его поднимает start() (как в test_journal_offsets.py)."""
    rt = make_runtime(tmp_path)
    rt.test = False
    rt.settings = SETTINGS
    rt.cfg = config.Config()
    rt._config_error = None
    rt._first_run = False
    rt.data = tmp_path
    rt.cfg_path = tmp_path / config.CONFIG_NAME
    config.save(rt.cfg_path, rt.cfg)
    return rt


@pytest.fixture
def no_windows(monkeypatch):
    """start() без окон и без ночного восстановления."""
    monkeypatch.setattr(Runtime, "_roots", lambda self: [])
    monkeypatch.setattr(Runtime, "_restore_night", lambda self, now: None)


def journal_kinds(rt):
    return [(kind, payload) for _, kind, payload in rt.storage.events(datetime(2000, 1, 1), datetime(2100, 1, 1)) if kind in ("clock_change", "bypass", "restart_during_lock")]


# Чистые правила


@pytest.mark.parametrize("shift", [0.0, 60.0, -119.0, CLOCK_TOLERANCE_S, -CLOCK_TOLERANCE_S])
def test_a_shift_within_tolerance_is_not_recorded(shift):
    assert clock_events(datetime(2026, 12, 21, 1, 10), shift, locked=True) == []


@pytest.mark.parametrize("shift", [CLOCK_TOLERANCE_S + 1, -CLOCK_TOLERANCE_S - 1])
def test_a_shift_beyond_tolerance_is_a_change_and_in_the_night_also_a_bypass(shift):
    now = datetime(2026, 12, 21, 1, 10)
    events = clock_events(now, shift, locked=True)
    assert [(e.kind, e.payload) for e in events] == [("clock_change", {"delta_s": round(shift)}), ("bypass", {"reason": "clock"})]
    assert [e.kind for e in clock_events(now, shift, locked=False)] == ["clock_change"]


def test_same_boot_needs_the_same_mark_and_ticks_that_went_on():
    assert same_boot(1000, BOOT, 5000, BOOT) is True
    assert same_boot(1000, BOOT, 5000, OTHER_BOOT) is False  # другая загрузка, даже если тики уже больше
    assert same_boot(5000, BOOT, 1000, BOOT) is False  # счётчик начался заново


def test_the_night_lock_runs_from_the_report_time_to_the_morning():
    core = Core(SETTINGS, datetime(2026, 12, 21, 10, 0))
    assert core.night_locked(datetime(2026, 12, 21, 1, 50)) is True  # после времени отчёта 01:45
    assert core.night_locked(datetime(2026, 12, 21, 7, 59)) is True
    assert core.night_locked(datetime(2026, 12, 21, 8, 0)) is False  # утро
    assert core.night_locked(datetime(2026, 12, 21, 1, 30)) is False  # до отчёта
    assert core.night_locked(datetime(2026, 12, 21, 12, 0)) is False


# Хранилище: метка загрузки, тики и миграция старого журнала


def test_an_old_journal_gets_the_clock_columns_and_keeps_its_rows(tmp_path):
    path = tmp_path / "journal.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE heartbeat (id INTEGER PRIMARY KEY CHECK (id = 1), ts TEXT NOT NULL, state TEXT NOT NULL, active_s REAL NOT NULL);
        INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, '2026-12-21T02:30:00', 'night', 5.0);
        """
    )
    old.commit()
    old.close()
    db = Storage(path)
    assert [row[1] for row in db.db.execute("PRAGMA table_info(heartbeat)")] == ["id", "ts", "state", "active_s", "wall", "ticks", "boot"]
    assert db.last_beat() == (datetime(2026, 12, 21, 2, 30), "night", 5.0)
    assert db.last_clock() is None
    # версия 1.0.2.0 пишет heartbeat именованными столбцами: после миграции это по-прежнему работает
    db.db.execute("INSERT OR REPLACE INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, ?, ?)", ("2026-12-21T02:31:00", "night", 6.0))
    db.db.commit()
    assert db.last_beat() == (datetime(2026, 12, 21, 2, 31), "night", 6.0)
    assert db.last_clock() is None
    db.close()


def test_the_heartbeat_keeps_the_clock_and_reopening_keeps_it(tmp_path):
    db = Storage(tmp_path / "journal.sqlite3")
    db.beat(datetime(2026, 12, 21, 1, 55), "night", 5.0, 1_797_850_662.5, 123_456, BOOT)
    db.close()
    again = Storage(tmp_path / "journal.sqlite3")  # столбцы уже есть: миграция не нужна
    assert again.last_clock() == (1_797_850_662.5, 123_456, BOOT)
    assert again.last_beat() == (datetime(2026, 12, 21, 1, 55), "night", 5.0)
    again.close()


def test_a_beat_without_the_clock_has_no_clock(tmp_path):
    db = Storage(tmp_path / "journal.sqlite3")
    db.beat(datetime(2026, 12, 21, 1, 55), "night", 5.0)
    assert db.last_clock() is None
    db.close()


@pytest.mark.parametrize(
    "wall, ticks, boot",
    [(1.7e9, 5, 0), (1.7e9, 5, None), (1.7e9, None, BOOT), (1.7e9, -5, BOOT), (1e12, 5, BOOT), (0.0, 5, BOOT), ("abc", 5, BOOT)],
)
def test_damaged_clock_values_are_not_used(tmp_path, wall, ticks, boot):
    db = Storage(tmp_path / "journal.sqlite3")
    db.db.execute(
        "INSERT INTO heartbeat (id, ts, state, active_s, wall, ticks, boot) VALUES (1, '2026-12-21T02:30:00', 'night', 5.0, ?, ?, ?)",
        (wall, ticks, boot),
    )
    db.db.commit()
    assert db.last_clock() is None
    db.close()


# Перезагрузка и перевод часов при запуске (_restart_clock)


def test_the_same_boot_without_a_clock_change_records_nothing(tmp_path, monkeypatch):
    """Два часа простоя ночью: тики шли вместе со временем (сон), часы не менялись."""
    beat = datetime(2026, 12, 21, 2, 10)
    patch_clock(monkeypatch, wall=beat.timestamp() + 7200, ticks=1_000_000 + 7_200_000, boot=BOOT)
    rt = make_runtime(tmp_path)
    assert rt._restart_clock(beat + timedelta(hours=2), beat, (beat.timestamp(), 1_000_000, BOOT)) == (False, [])


def test_a_clock_set_back_in_the_daytime_is_only_a_change(tmp_path, monkeypatch):
    beat = datetime(2026, 12, 21, 10, 0)
    patch_clock(monkeypatch, wall=beat.timestamp() + 1800 - 4800, ticks=1_000_000 + 1_800_000, boot=BOOT)
    rt = make_runtime(tmp_path)
    rebooted, events = rt._restart_clock(datetime(2026, 12, 21, 8, 50), beat, (beat.timestamp(), 1_000_000, BOOT))
    assert rebooted is False
    assert [(e.kind, e.payload) for e in events] == [("clock_change", {"delta_s": -4800})]


def test_a_clock_set_back_at_night_while_down_is_a_bypass(tmp_path, monkeypatch):
    """Убили в 01:30 (до отчёта 01:45), запустили в 02:30 по настоящему времени, часы показывают 01:10.
    Время самого перевода неизвестно: ночь в момент heartbeat или сейчас — обход."""
    beat = datetime(2026, 12, 21, 1, 30)
    patch_clock(monkeypatch, wall=beat.timestamp() + 3600 - 4800, ticks=1_000_000 + HOUR_MS, boot=BOOT)
    rt = make_runtime(tmp_path)
    rebooted, events = rt._restart_clock(datetime(2026, 12, 21, 1, 10), beat, (beat.timestamp(), 1_000_000, BOOT))
    assert rebooted is False
    assert [(e.kind, e.payload) for e in events] == [("clock_change", {"delta_s": -4800}), ("bypass", {"reason": "clock"})]


def test_a_reboot_a_day_later_with_a_longer_uptime_is_not_a_bypass(tmp_path, monkeypatch):
    """Heartbeat на 3-й минуте после загрузки, перезагрузка, запуск через сутки на 10-й минуте: счётчик тиков не начался заново,
    но загрузка другая. Ложного обхода быть не должно."""
    beat = datetime(2026, 12, 20, 2, 10)
    patch_clock(monkeypatch, wall=(beat + timedelta(days=1)).timestamp(), ticks=600_000, boot=OTHER_BOOT)
    rt = make_runtime(tmp_path)
    rebooted, events = rt._restart_clock(datetime(2026, 12, 21, 3, 0), beat, (beat.timestamp(), 180_000, BOOT))
    assert (rebooted, events) == (True, [])
    assert bypass_event(datetime(2026, 12, 21, 3, 0), "night", False, rebooted).kind == "restart_during_lock"


def test_ticks_that_started_again_mean_a_reboot(tmp_path, monkeypatch):
    beat = datetime(2026, 12, 21, 2, 10)
    patch_clock(monkeypatch, wall=beat.timestamp() + 600, ticks=5_000, boot=BOOT)
    rt = make_runtime(tmp_path)
    assert rt._restart_clock(beat + timedelta(minutes=10), beat, (beat.timestamp(), 900_000, BOOT)) == (True, [])


def test_without_a_boot_mark_the_clock_is_not_checked(tmp_path, monkeypatch):
    """Метку не прочитать: перезагрузку не исключить, поэтому и обход по часам не пишем."""
    beat = datetime(2026, 12, 21, 2, 10)
    patch_clock(monkeypatch, wall=beat.timestamp() + 3600 - 4800, ticks=1_000_000 + HOUR_MS, boot=BOOT)
    monkeypatch.setattr(winapi, "boot_marker", lambda: None)
    monkeypatch.setattr(Runtime, "_rebooted_since", lambda self, beat_at: False)
    rt = make_runtime(tmp_path)
    assert rt._restart_clock(beat + timedelta(hours=1), beat, (beat.timestamp(), 1_000_000, BOOT)) == (False, [])


def test_an_old_heartbeat_without_the_clock_keeps_the_old_reboot_estimate(tmp_path, monkeypatch):
    beat = datetime(2026, 12, 21, 2, 10)
    monkeypatch.setattr(winapi, "boot_marker", lambda: pytest.fail("строка старой версии не должна читать метку"))
    monkeypatch.setattr(Runtime, "_rebooted_since", lambda self, beat_at: True)
    rt = make_runtime(tmp_path)
    assert rt._restart_clock(beat, beat, None) == (True, [])


# Запись heartbeat и запуск: время и тики пишутся вместе с меткой


def test_a_heartbeat_writes_the_clock_and_the_boot_mark(tmp_path, monkeypatch):
    now = datetime(2026, 12, 21, 10, 0)
    wall = now.timestamp() + 42
    patch_clock(monkeypatch, wall=wall, ticks=777_000, boot=BOOT)
    rt = make_runtime(tmp_path)
    rt._persist(now)
    assert rt.storage.last_clock() == (wall, 777_000, BOOT)


def test_shutdown_writes_the_clock_with_the_stopped_beat(tmp_path, monkeypatch):
    now = datetime(2026, 12, 21, 10, 0)
    wall = now.timestamp() + 5
    patch_clock(monkeypatch, wall=wall, ticks=9_000, boot=BOOT)
    monkeypatch.setattr(winapi, "keep_awake", lambda on: None)
    rt = make_runtime(tmp_path)
    rt.shutdown()
    assert rt.storage.last_beat()[1] == "stopped"
    assert rt.storage.last_clock() == (wall, 9_000, BOOT)


def test_start_after_a_daytime_clock_change_records_only_the_change(tmp_path, monkeypatch, no_windows):
    beat = datetime(2026, 12, 21, 10, 0)
    monkeypatch.setattr(runtime_module, "datetime", LocalClock)  # днём по показанным часам, а не по настоящим: иначе тест зависит от времени суток
    rt = start_runtime(tmp_path)
    rt.storage.beat(beat, "ok", 0.0, beat.timestamp(), 1_000_000, BOOT)
    wall, ticks = beat.timestamp() + 1800 - 4800, 1_000_000 + 1_800_000
    patch_clock(monkeypatch, wall=wall, ticks=ticks, boot=BOOT)
    rt.start()
    assert journal_kinds(rt) == [("clock_change", {"delta_s": -4800})]
    assert rt.storage.last_clock() == (wall, ticks, BOOT)  # новая метка уже записана: следующий запуск не найдёт тот же сдвиг


def test_start_after_a_night_clock_change_records_a_bypass(tmp_path, monkeypatch, no_windows):
    beat = datetime(2026, 12, 21, 2, 10)
    rt = start_runtime(tmp_path)
    rt.storage.beat(beat, "ok", 0.0, beat.timestamp(), 1_000_000, BOOT)
    patch_clock(monkeypatch, wall=beat.timestamp() + 1800 - 4800, ticks=1_000_000 + 1_800_000, boot=BOOT)
    rt.start()
    assert journal_kinds(rt) == [("clock_change", {"delta_s": -4800}), ("bypass", {"reason": "clock"})]


class LocalClock(datetime):
    """datetime.now() в runtime идёт по показанным часам: перевод часов сдвигает и время, и часы, как в Windows."""

    @classmethod
    def now(cls, tz=None):
        return datetime.fromtimestamp(runtime_module.time.time())


def test_a_clock_change_while_running_rewrites_the_heartbeat_at_once(tmp_path, monkeypatch):
    """Перевод часов в работающем приложении: метка переписывается в этом же шаге. Иначе перезапуск до следующего heartbeat найдёт тот же сдвиг по старой строке и запишет его второй раз."""
    day = datetime(2026, 12, 21, 10, 0)  # днём: только событие, не обход
    wall, ticks = day.timestamp(), 1_000_000
    monkeypatch.setattr(runtime_module, "datetime", LocalClock)
    monkeypatch.setattr(winapi, "idle_seconds", lambda: 0.0)
    monkeypatch.setattr(winapi, "call_in_progress", lambda **kwargs: False)
    rt = make_runtime(tmp_path)
    rt._unlogged = []
    rt.presence = SimpleNamespace(active=False, present=None)
    rt._follow_time_zone = lambda: None
    rt._reload_config = lambda now: None
    rt._process_actions = lambda now: None
    rt._poll_ai = lambda now: (False, ())
    rt._sync_ui = lambda now: None
    rt._keep_awake = lambda: None
    patch_clock(monkeypatch, wall=wall, ticks=ticks, boot=BOOT)
    rt._step()  # первый шаг задаёт базу часов и пишет heartbeat
    assert rt.storage.last_clock() == (wall, ticks, BOOT)

    rt._beat_at = 1e12  # очередной heartbeat по времени далеко: метку переписывает только перевод часов
    shown = wall + 30 - 4800  # 30 с прошло, часы отставили на 80 минут
    patch_clock(monkeypatch, wall=shown, ticks=ticks + 30_000, boot=BOOT)
    rt._step()

    assert journal_kinds(rt) == [("clock_change", {"delta_s": -4800})]
    assert rt.storage.last_clock() == (shown, ticks + 30_000, BOOT)


def test_a_forward_jump_into_the_night_during_the_downtime_is_a_bypass(tmp_path, monkeypatch):
    """Часы перевели вперёд во время простоя: показанное время уже ночное, хотя на heartbeat и по настоящему времени ночи не было. Работающая программа в такой момент считает обход по показанному времени; при перезапуске так же."""
    beat = datetime(2026, 12, 21, 1, 30)  # до отчёта: ночи ещё нет
    rt = make_runtime(tmp_path)
    rt.storage.beat(beat, "ok", 0.0, beat.timestamp(), 1_000_000, BOOT)
    patch_clock(monkeypatch, wall=beat.timestamp() + 60 + 3600, ticks=1_000_000 + 60_000, boot=BOOT)  # 60 с прошло, часы на час вперёд
    rebooted, events = rt._restart_clock(datetime(2026, 12, 21, 2, 31), beat, rt.storage.last_clock())  # показанное время при запуске: в ночи
    assert rebooted is False
    assert [(e.kind, e.payload) for e in events] == [("clock_change", {"delta_s": 3600}), ("bypass", {"reason": "clock"})]
