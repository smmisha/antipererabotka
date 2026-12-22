"""Часовой пояс и перевод часов на летнее время: расписание идёт по местным часам, а отсчёты не растягиваются."""

from datetime import datetime, timedelta, timezone

import pytest

from app import config, runtime, winapi
from app.config import Config, Settings
from app.core import Core, Event, flash_code, flash_window
from app.runtime import Runtime
from app.storage import Storage

NORMAL = Settings()
HOUR = timedelta(hours=1)
FLE, EST = "FLE Standard Time", "Eastern Standard Time"
AZORES, ALASKA = "Azores Standard Time", "Alaskan Standard Time"
OFFSETS = {FLE: 2 * 3600, EST: -5 * 3600, AZORES: -3600, ALASKA: -9 * 3600}  # смещения от UTC в декабре: переходов нет
DAY0 = datetime(2026, 12, 5, 12, 0)  # когда журнал записал прежний пояс


class Clock:
    """Опрос раз в секунду: местное время и часы системы (UTC) идут вместе, кроме сдвига местного времени."""

    def __init__(self, core, now):
        self.core, self.now, self.ticks, self.wall = core, now, 10_000, 1_700_000_000.0
        self.events = core.tick(now, 0.0, self.ticks, self.wall)

    def run(self, seconds, shift=timedelta(0), idle=0.0):
        events = []
        for step in range(seconds):
            self.now += timedelta(seconds=1) + (shift if step == 0 else timedelta(0))
            self.ticks += 1000
            self.wall += 1
            events += self.core.tick(self.now, idle, self.ticks, self.wall)
        return events


@pytest.mark.parametrize("shift", [HOUR, -HOUR, timedelta(hours=3, minutes=45)])  # все три остаются внутри ночи
def test_emergency_wait_keeps_its_real_length(shift):
    clock = Clock(Core(Settings(emergency_wait_min=60), datetime(2026, 3, 29, 3, 0)), datetime(2026, 3, 29, 3, 0))
    assert clock.core.submit(clock.now, clock.wall, clock.core.emergency_code, None) == ""
    clock.run(60)
    left = clock.core.wait_until - clock.now
    clock.run(1, shift)
    assert clock.core.wait_until - clock.now == left - timedelta(seconds=1)
    assert clock.core.lock_visible


def test_unlock_time_survives_the_spring_switch():
    s = NORMAL
    clock = Clock(Core(s, datetime(2026, 3, 29, 2, 30)), datetime(2026, 3, 29, 2, 30))
    secret = "ab" * 32
    assert clock.core.submit(clock.now, clock.wall, flash_code(secret, flash_window(clock.wall, 120), 40), secret) == ""
    clock.run(1)
    assert not clock.core.lock_visible
    clock.run(5 * 60)
    events = clock.run(10 * 60, HOUR)  # часы прыгнули на час вперёд
    assert "clock_change" not in [e.kind for e in events]
    assert not clock.core.lock_visible  # из 30 минут прошло 15
    clock.run(16 * 60)
    assert clock.core.lock_visible


def test_snoozed_break_comes_back_after_ten_real_minutes():
    clock = Clock(Core(NORMAL, datetime(2026, 10, 25, 12, 0)), datetime(2026, 10, 25, 12, 0))
    clock.run(3600 + 300)  # перерыв и пять минут до кнопок
    assert clock.core.break_visible
    assert clock.core.snooze(clock.now)
    clock.run(60)
    clock.run(60, -HOUR)  # осенний перевод: без поправки перерыв ждал бы ещё час
    assert not clock.core.break_visible
    clock.run(9 * 60)
    assert clock.core.break_visible


class FakeClock:
    """Часы процесса. Пояс Windows меняет тест; библиотека C держит пояс, который прочитала последним, или зафиксированное смещение."""

    def __init__(self, utc, windows):
        self.utc, self.windows, self.crt, self.pin, self.refreshed = utc, windows, windows, None, 0

    def local(self):
        return self.utc + timedelta(seconds=self.pin if self.pin is not None else OFFSETS[self.crt])

    def refresh(self):
        self.crt, self.pin = self.windows, None
        self.refreshed += 1


class FakeDatetime(datetime):
    clock = None  # задаёт фикстура

    @classmethod
    def now(cls, tz=None):
        return cls.clock.utc if tz is not None else cls.clock.local()


@pytest.fixture
def crt(monkeypatch):
    """Часы и пояс подставные: функции фиксации и смещения подменяются."""
    clock = FakeClock(datetime(2026, 12, 7, 1, 0), FLE)
    FakeDatetime.clock = clock
    monkeypatch.setattr(runtime, "datetime", FakeDatetime)
    monkeypatch.setattr(winapi, "time_zone", lambda: clock.windows)
    monkeypatch.setattr(winapi, "refresh_time_zone", clock.refresh)
    monkeypatch.setattr(winapi, "hold_time_zone", lambda offset: setattr(clock, "pin", offset))
    monkeypatch.setattr(winapi, "held_time_zone", lambda: clock.pin)
    monkeypatch.setattr(winapi, "zone_offset_s", lambda zone, utc: OFFSETS.get(zone))
    return clock


class Journal:
    def __init__(self):
        self.events = []

    def log(self, events):
        self.events.extend(events)


def live_runtime(clock):
    """Работающая программа: пояс в действии — тот, что был при запуске, журнал без записей."""
    rt = Runtime.__new__(Runtime)
    rt._zone = FLE
    rt.core = Core(NORMAL, clock.local())
    rt.storage = Journal()
    return rt


def test_new_zone_is_read_during_the_day(crt):
    rt = live_runtime(crt)
    crt.utc = datetime(2026, 12, 7, 12, 0)  # 14:00 по прежнему поясу
    rt._follow_time_zone()
    assert crt.refreshed == 0
    crt.windows = EST  # по новому поясу 07:00: ночи нет
    rt._follow_time_zone()
    rt._follow_time_zone()
    assert crt.refreshed == 1
    assert [(e.kind, e.payload) for e in rt.storage.events] == [("timezone_changed", {"from": FLE, "to": EST})]


def test_new_zone_waits_for_the_morning_during_the_night(crt):
    rt = live_runtime(crt)
    crt.windows = EST  # 03:00 по прежнему поясу: ночь
    rt._follow_time_zone()
    assert (crt.refreshed, rt.storage.events, crt.local()) == (0, [], datetime(2026, 12, 7, 3, 0))
    crt.utc = datetime(2026, 12, 7, 6, 0)  # 08:00 по прежнему поясу, по новому 01:00
    rt._follow_time_zone()
    assert crt.refreshed == 1
    assert crt.local() == datetime(2026, 12, 7, 1, 0)


def test_morning_switch_follows_the_old_zone_even_if_the_new_clock_is_still_at_night(crt):
    """ТЗ: ночью смена пояса ждёт утра по прежнему поясу. По новым часам в это утро ещё ночь — переключаем всё равно.
    Это решение владельца: последствие (блокировка сразу после переключения) описано в RELEASE_CHECKLIST.md, RUN-3, остаток (2)."""
    rt = live_runtime(crt)
    crt.windows = AZORES  # 03:00 по прежнему поясу: ночь
    rt._follow_time_zone()
    assert crt.refreshed == 0
    crt.utc = datetime(2026, 12, 7, 6, 0)  # 08:00 по прежнему поясу, по Азорам 05:00
    rt._follow_time_zone()
    assert crt.refreshed == 1
    assert rt.core.in_night(crt.local())  # по новым часам ещё ночь: премиса теста
    assert [(e.kind, e.payload) for e in rt.storage.events] == [("timezone_changed", {"from": FLE, "to": AZORES})]


def test_daytime_change_applies_at_once_even_when_the_new_clock_is_at_night(crt):
    rt = live_runtime(crt)
    crt.utc = datetime(2026, 12, 7, 12, 0)  # 14:00 по прежнему поясу
    crt.windows = ALASKA  # по Аляске 03:00: ночь, но смена днём вступает сразу
    rt._follow_time_zone()
    assert crt.refreshed == 1
    assert rt.core.in_night(crt.local())
    assert [e.payload for e in rt.storage.events] == [{"from": FLE, "to": ALASKA}]


def test_switching_back_to_the_old_zone_releases_the_hold(crt):
    rt = live_runtime(crt)
    crt.pin = OFFSETS[FLE]  # ночью после перезапуска часы зафиксированы на прежнем поясе
    crt.windows = FLE  # пояс вернули обратно
    rt._follow_time_zone()
    assert (crt.pin, crt.refreshed, rt.storage.events) == (None, 1, [])


def test_held_zone_follows_its_own_daylight_change(crt, monkeypatch):
    """Фиксированный пояс повторяет переход на летнее время старого пояса: иначе утро пришло бы на час позже."""
    change = datetime(2026, 3, 29, 1, 0)

    def offset(zone, utc):
        if zone == FLE and utc >= change:
            return OFFSETS[FLE] + 3600
        return OFFSETS.get(zone)

    monkeypatch.setattr(winapi, "zone_offset_s", offset)
    rt = live_runtime(crt)
    crt.utc, crt.crt, crt.pin, crt.windows = datetime(2026, 3, 29, 0, 30), FLE, OFFSETS[FLE], EST
    rt._follow_time_zone()
    assert crt.pin == OFFSETS[FLE]
    crt.utc = change
    rt._follow_time_zone()
    assert (crt.pin, crt.local(), crt.refreshed) == (OFFSETS[FLE] + 3600, datetime(2026, 3, 29, 4, 0), 0)


def test_unknown_zone_is_ignored(crt):
    rt = live_runtime(crt)
    crt.windows = ""
    rt._follow_time_zone()
    assert (crt.refreshed, rt._zone, rt.storage.events) == (0, FLE, [])


def test_zone_switch_into_the_counted_night_starts_its_counts_again(crt):
    rt = live_runtime(crt)
    rt.core._counted_night = datetime(2026, 12, 7, 1, 45)
    rt.core.emergency_used = 2
    crt.utc = datetime(2026, 12, 7, 12, 0)  # день
    crt.windows = ALASKA  # по новому поясу та же ночь
    rt._follow_time_zone()
    assert rt.core.night(crt.local()).report == datetime(2026, 12, 7, 1, 45)  # по новым часам та же ночь
    assert (rt.core.emergency_used, rt.core._counted_night) == (0, None)


def start_runtime(tmp_path, journal=()):
    """Запуск как в Runtime.start() без окон: журнал в файле, пояс и часы подставные."""
    rt = Runtime.__new__(Runtime)
    rt.root, rt.test, rt._first_run, rt._config_error = SimpleRoot(), False, False, None
    rt.tray = SimpleTray()
    rt.cfg = Config(settings=NORMAL)
    rt.cfg_path = tmp_path / config.CONFIG_NAME  # файла нет: размер не читаем
    rt.settings = rt.cfg.settings
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt.storage.log(list(journal))
    rt._roots = lambda: set()
    return rt


class SimpleRoot:
    def after(self, ms, func):
        pass


class SimpleTray:
    def start(self):
        pass


def zone_events(rt):
    return [(e[1], e[2]) for e in rt.storage.events(datetime(2000, 1, 1), datetime(2100, 1, 1)) if e[1] == "timezone_changed"]


def test_restart_at_night_keeps_the_old_zone_until_morning(tmp_path, crt):
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), EST, EST  # 03:00 по прежнему поясу, Windows уже новый
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    assert (crt.pin, rt._zone, rt.core.in_night(crt.local())) == (OFFSETS[FLE], FLE, True)
    assert zone_events(rt) == []  # смена пояса вступит утром, и тогда её запишем
    assert rt.storage.last_zone() == FLE


def test_restart_at_night_releases_the_hold_in_the_morning(tmp_path, crt):
    """Ночной перезапуск держит прежний пояс. Утром фиксацию снимаем, переход записываем в журнал."""
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), EST, EST  # 03:00 по прежнему поясу, Windows уже новый
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    crt.utc = datetime(2026, 12, 7, 6, 0)  # 08:00 по прежнему поясу, по новому 01:00
    rt._follow_time_zone()
    assert (crt.pin, crt.refreshed, rt._zone, crt.local()) == (None, 1, EST, datetime(2026, 12, 7, 1, 0))
    assert zone_events(rt) == [("timezone_changed", {"from": FLE, "to": EST})]
    assert rt.storage.last_zone() == EST


def test_second_restart_in_the_same_night_keeps_the_old_zone(tmp_path, crt):
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), EST, EST
    start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})]).start()
    crt.utc, crt.pin, crt.crt = datetime(2026, 12, 7, 1, 30), None, EST  # ещё один перезапуск: C снова читает новый пояс
    rt = start_runtime(tmp_path)
    rt.start()
    assert (crt.pin, rt._zone) == (OFFSETS[FLE], FLE)


def test_no_hold_when_the_offset_api_disagrees_with_the_clock(tmp_path, crt, monkeypatch):
    """Если API смещения расходится с часами C на новом поясе, фиксацию не ставим: прежнее поведение, а не выдуманное смещение."""
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 2, 0), EST, EST
    table = winapi.zone_offset_s  # подставная таблица смещений из фикстуры
    monkeypatch.setattr(winapi, "zone_offset_s", lambda zone, utc: 0 if zone == EST else table(zone, utc))  # API врёт для EST: UTC+0
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    assert (crt.pin, rt._zone) == (None, EST)
    assert zone_events(rt) == [("timezone_changed", {"from": FLE, "to": EST})]


def test_night_hold_survives_a_delay_between_the_two_clock_reads(tmp_path, crt, monkeypatch):
    """Между чтением UTC и местным временем проходят доли секунды.
    Проверка API из-за этого не должна отказываться от фиксации."""
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), EST, EST  # 03:00 по прежнему поясу
    late = lambda cls, tz=None: cls.clock.utc if tz is not None else cls.clock.local() + timedelta(milliseconds=700)
    monkeypatch.setattr(FakeDatetime, "now", classmethod(late))
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    assert (crt.pin, rt._zone) == (OFFSETS[FLE], FLE)


def test_restart_after_a_daytime_zone_change_logs_it_and_takes_the_new_zone(tmp_path, crt):
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 14, 0), EST, EST  # 16:00 по прежнему поясу, 09:00 по новому
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    assert (crt.pin, rt._zone) == (None, EST)
    assert zone_events(rt) == [("timezone_changed", {"from": FLE, "to": EST})]
    assert rt.storage.last_zone() == EST


def test_restart_at_night_without_a_zone_change_changes_nothing(tmp_path, crt):
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), FLE, FLE
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"time_zone": FLE})])
    rt.start()
    assert (crt.pin, rt._zone, rt.core.in_night(crt.local())) == (None, FLE, True)


def test_journal_without_a_zone_gives_no_hold(tmp_path, crt):
    """Старые журналы без пояса: как раньше, по поясу Windows."""
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), EST, EST
    rt = start_runtime(tmp_path, [Event("settings_loaded", DAY0, {"unlock_min": 1})])
    rt.start()
    assert (crt.pin, rt._zone) == (None, EST)


def test_night_zone_change_without_a_hold_does_not_restore_the_open_unlock(tmp_path, crt):
    """Пояс без перехода на летнее время: фиксацию не поставить, новый пояс применяем сразу. Записи этой ночи сделаны по прежним часам,
    поэтому открытую разблокировку не восстанавливаем. Блокировка вернётся: безопасное направление, решение владельца."""
    crt.utc, crt.windows, crt.crt = datetime(2026, 12, 7, 1, 0), FLE + winapi.NO_DST_SUFFIX, FLE  # 03:00 по прежнему поясу
    rt = start_runtime(
        tmp_path,
        [
            Event("settings_loaded", DAY0, {"time_zone": FLE}),
            Event("emergency_accepted", datetime(2026, 12, 7, 2, 40)),
            Event("unlock", datetime(2026, 12, 7, 2, 55), {"method": "emergency"}),
        ],
    )
    rt.start()
    assert (rt.core.unlock_from, rt.core.emergency_used) == (None, 0)
    assert zone_events(rt) == [("timezone_changed", {"from": FLE, "to": FLE + winapi.NO_DST_SUFFIX})]


def test_restart_after_a_westward_morning_switch_does_not_bring_back_the_old_night_unlock(tmp_path):
    """Пояс сменили утром: журнал той же даты хранит ночь по прежнему поясу. Её разблокировка не должна открыться в новой ночи."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(
        [
            Event("emergency_accepted", datetime(2026, 12, 7, 2, 50)),
            Event("unlock", datetime(2026, 12, 7, 3, 0), {"method": "emergency"}),
            Event("timezone_changed", datetime(2026, 12, 7, 1, 0), {"from": FLE, "to": EST}),
        ]
    )
    rt = Runtime.__new__(Runtime)
    rt.storage = storage
    rt.core = Core(NORMAL, datetime(2026, 12, 7, 2, 10))
    rt._restore_night(datetime(2026, 12, 7, 2, 10))
    assert rt.core.unlock_from is None


def test_restart_after_a_westward_morning_switch_counts_only_the_new_night(tmp_path):
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(
        [
            Event("emergency_accepted", datetime(2026, 12, 7, 2, 40)),
            Event("unlock", datetime(2026, 12, 7, 2, 50), {"method": "emergency"}),
            Event("emergency_accepted", datetime(2026, 12, 7, 2, 55)),
            Event("unlock", datetime(2026, 12, 7, 3, 5), {"method": "emergency"}),
            Event("timezone_changed", datetime(2026, 12, 7, 1, 0), {"from": FLE, "to": EST}),
            Event("emergency_accepted", datetime(2026, 12, 7, 1, 50)),
        ]
    )
    rt = Runtime.__new__(Runtime)
    rt.storage = storage
    rt.core = Core(NORMAL, datetime(2026, 12, 7, 2, 10))
    rt._restore_night(datetime(2026, 12, 7, 2, 10))
    assert (rt.core.emergency_used, rt.core.flash_used) == (1, 0)


def test_journal_reports_the_zone_in_effect(tmp_path):
    db = Storage(tmp_path / "journal.sqlite3")
    assert (db.last_zone(), db.zone_change_id()) == (None, 0)
    db.log([Event("settings_loaded", datetime(2026, 12, 5, 9, 0), {"time_zone": FLE})])
    assert db.last_zone() == FLE
    db.log([Event("timezone_changed", datetime(2026, 12, 7, 1, 0), {"from": FLE, "to": EST})])
    assert (db.last_zone(), db.zone_change_id()) == (EST, 2)
    db.log([Event("settings_loaded", datetime(2026, 12, 7, 2, 0), {"time_zone": EST})])
    assert (db.last_zone(), db.zone_change_id()) == (EST, 2)
    assert [kind for _, kind, _ in db.events_since(("settings_loaded",), datetime(2000, 1, 1), 2)] == ["settings_loaded"]
    db.log([Event("settings_loaded", datetime(2026, 12, 7, 3, 0), {"unlock_min": 1})])  # старая запись без пояса: пояс берётся из предыдущей записи с поясом
    assert db.last_zone() == EST
    db.log([Event("settings_loaded", datetime(2026, 12, 7, 4, 0), {"time_zone": ""})])  # пустой пояс тоже не считается
    assert db.last_zone() == EST
    db.close()


def test_a_zone_change_with_a_time_that_is_not_text_does_not_drop_the_night_attempts(tmp_path):
    """Строка смены пояса с BLOB-временем не читается и границу ночи не сдвигает: попытка этой ночи остаётся в счёте.
    Раньше id такой строки становился границей, и попытка до неё пропадала."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(
        [
            Event("emergency_accepted", datetime(2026, 12, 7, 2, 40)),
            Event("unlock", datetime(2026, 12, 7, 2, 50), {"method": "emergency"}),
        ]
    )
    storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, 'timezone_changed', ?)", (b"\x00\x01", '{"from": "FLE", "to": "EST"}'))
    storage.db.commit()
    rt = Runtime.__new__(Runtime)
    rt.storage = storage
    rt.core = Core(NORMAL, datetime(2026, 12, 7, 2, 55))
    rt._restore_night(datetime(2026, 12, 7, 2, 55))
    assert rt.core.emergency_used == 1


def test_zone_offsets_follow_windows_rules():
    assert winapi.zone_offset_s(EST, datetime(2026, 3, 8, 6, 59)) == -5 * 3600
    assert winapi.zone_offset_s(EST, datetime(2026, 3, 8, 7, 0)) == -4 * 3600
    assert winapi.zone_offset_s(EST, datetime(2026, 11, 1, 5, 59)) == -4 * 3600
    assert winapi.zone_offset_s(EST, datetime(2026, 11, 1, 6, 0)) == -5 * 3600
    aus = "AUS Eastern Standard Time"  # южное полушарие: лето зимой
    assert winapi.zone_offset_s(aus, datetime(2026, 1, 15)) == 11 * 3600
    assert winapi.zone_offset_s(aus, datetime(2026, 7, 15)) == 10 * 3600
    assert winapi.zone_offset_s(aus, datetime(2026, 4, 4, 15, 59)) == 11 * 3600
    assert winapi.zone_offset_s(aus, datetime(2026, 4, 4, 16, 0)) == 10 * 3600
    assert winapi.zone_offset_s(aus, datetime(2026, 10, 3, 15, 59)) == 10 * 3600
    assert winapi.zone_offset_s(aus, datetime(2026, 10, 3, 16, 0)) == 11 * 3600
    assert winapi.zone_offset_s("India Standard Time", datetime(2026, 7, 15)) == 5 * 3600 + 1800


def test_unknown_or_no_dst_zone_has_no_offset():
    assert winapi.zone_offset_s("Nowhere Standard Time", datetime(2026, 1, 1)) is None
    assert winapi.zone_offset_s("X" * 200, datetime(2026, 1, 1)) is None  # слишком длинное имя из журнала не валит запуск
    assert winapi.zone_offset_s(EST + winapi.NO_DST_SUFFIX, datetime(2026, 7, 1)) is None  # флаг API не учитывает: такой пояс не фиксируем
    assert winapi.zone_offset_s("", datetime(2026, 7, 1)) is None


def test_zone_offset_ignores_the_fraction_of_a_second():
    """Часы приходят с микросекундами, API работает с целыми секундами. Дробная секунда не должна съедать секунду смещения."""
    assert winapi.zone_offset_s(FLE, datetime(2026, 12, 7, 2, 0, 0, 700_000)) == OFFSETS[FLE]
    assert winapi.zone_offset_s(FLE, datetime(2026, 12, 7, 2, 0, 0, 999_999)) == OFFSETS[FLE]


def test_zone_offset_matches_the_c_runtime_for_this_computer():
    zone = winapi.time_zone()
    if not zone or zone.endswith(winapi.NO_DST_SUFFIX):
        pytest.skip("пояс не прочитан или без перехода на летнее время")
    at = datetime(2026, 1, 1)
    while at < datetime(2028, 1, 1):
        local = datetime.fromtimestamp((at - datetime(1970, 1, 1)).total_seconds())  # часы библиотеки C
        assert winapi.zone_offset_s(zone, at) == round((local - at).total_seconds()), at
        at += timedelta(minutes=30)


def test_held_offset_moves_the_clock_until_refresh():
    def offset():
        return round((datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds())

    usual = offset()
    try:
        winapi.hold_time_zone(14 * 3600)  # не совпадает ни с одним летним или зимним смещением этой машины
        assert (winapi.held_time_zone(), offset()) == (14 * 3600, 14 * 3600)
    finally:
        winapi.refresh_time_zone()
    assert winapi.held_time_zone() is None
    assert offset() == usual


def test_windows_zone_can_be_read():
    assert winapi.time_zone()


def test_refresh_makes_python_read_the_zone_again(monkeypatch):
    """Без _tzset Python держит пояс, прочитанный при запуске."""

    def offset_hours():
        return round((datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds() / 3600)

    usual = offset_hours()
    monkeypatch.setenv("TZ", "AAA-14")  # UTC+14: такой смещённый пояс не совпадёт с поясом машины
    try:
        winapi.refresh_time_zone()
        assert offset_hours() == 14
    finally:
        monkeypatch.delenv("TZ")
        winapi.refresh_time_zone()
    assert offset_hours() == usual
