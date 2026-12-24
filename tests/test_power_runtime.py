"""Ночное действие, программы из списка и звонок во всём приложении: настоящие Runtime, Core и Storage, а Windows, окна и часы поддельные.

World — компьютер: часы, ввод, звук и то, как Windows отвечает на сон, гибернацию и выключение. Настоящих вызовов питания здесь нет."""

import json
import re
import sqlite3
import time as real_time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import ai_watch, config, programs, runtime, ui_lock, winapi
from app.config import Config, Settings, settings_payload
from app.core import Event
from app.runtime import Runtime
from app.storage import Storage
from app.texts import RU

LOCK = datetime(2026, 10, 26, 2, 0)
DAY = datetime(2026, 10, 26, 14, 0)
BOOT = 134_423_242_621_031_565
ZOOM = Settings(allowed_programs=("Zoom.exe",))
SHUTDOWN = Settings(night_action="shutdown", night_action_ack=("shutdown",))
HIBERNATE = Settings(night_action="hibernate", night_action_ack=("hibernate",))
AWAKE = Settings(night_action="awake", night_action_ack=("awake",))
POWER_KINDS = ("power_request", "power_done", "power_failed", "power_cancel", "sleep")


def at(minute: float, second: int = 0) -> datetime:
    return LOCK + timedelta(minutes=minute, seconds=second)


class PowerOff(BaseException):
    """Компьютер выключился: программа дальше не идёт. Не Exception, поэтому приложение его не проглотит."""


class Root:
    def __init__(self):
        self.idle_updates = 0

    def after(self, ms, func):
        pass

    def update_idletasks(self):
        self.idle_updates += 1

    def winfo_id(self):
        return 1


class Window:
    """Окно отчёта, предупреждения или настроек: помнит, что на экране."""

    def __init__(self, root, **callbacks):
        self.callbacks = callbacks
        self.view = None
        self.shown = 0
        self.fails = False

    def show(self, view):
        if self.fails:
            raise RuntimeError("окно сломалось")
        self.shown += self.view is None
        self.view = view

    def hide(self):
        self.view = None

    def open(self):
        pass

    close = open

    def refresh(self, status):
        pass


class Lock:
    def __init__(self, root, **callbacks):
        self.callbacks = callbacks
        self.mode = None
        self.view = None
        self.painted = []
        self.show_fails = self.paint_fails = False
        self.stuck = None  # на экране осталось это, хотя ошибки не было

    def show(self, mode, view):
        if self.show_fails:
            raise RuntimeError("экран не построить")
        self.mode, self.view = self.stuck or mode, view

    def hide(self):
        self.mode = self.view = None

    def paint(self, name):
        self.painted.append((name, self.mode))
        if self.paint_fails:
            raise RuntimeError("фон не нарисовать")


class Guard:
    active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class Tray:
    title = ""

    def __init__(self, **callbacks):
        pass

    def start(self):
        pass

    stop = refresh_menu = start

    def set_title(self, title):
        self.title = title


class Camera:
    active = False
    present = None

    def start(self):
        pass

    stop = start


class World:
    def __init__(self, folder: Path, monkeypatch, settings: Settings = Settings(), start: datetime = at(-20)):
        self.folder, self.now = folder, start
        self.last_input = start - timedelta(minutes=2)
        self.wall = start.timestamp()
        self.mono = 5000.0
        self.ticks = 10_000_000
        self.boot: int | None = BOOT
        self.capture: set[str] = set()
        self.playback: set[str] = set()
        self.front = ""
        self.audio_known = True
        self.audio_error = ""
        self.registry_call = False
        self.sleep_exists = False
        self.sleep_answer = True
        self.hibernated_for: timedelta | None = timedelta(hours=1)
        self.power_answer = 0
        self.powers_off = True
        self.awake_refused = False
        self.awake: list[tuple[datetime, bool]] = []
        self.awake_asked = 0
        self.ai_trees = lambda: []
        self.calls: list[tuple[str, datetime]] = []
        self.at_call: dict = {}
        self.warnings: list[tuple[datetime, dict]] = []
        self.locks: list[tuple[datetime, bool]] = []
        self.rt: Runtime | None = None
        world = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(world.wall, tz) if tz is not None else world.now

        class Time:
            def time(self):
                return world.wall

            def monotonic(self):
                return world.mono

            def __getattr__(self, name):
                return getattr(real_time, name)

        class Audio:
            started = stopped = False

            def start(self):
                self.started = True

            def wait_first(self, timeout_s=2.0):
                assert self.started

            def wait_fresh(self, timeout_s=2.0):
                world.audio_stale = False

            def stop(self):
                self.stopped = True

            @property
            def error(self):
                return world.audio_error

            def latest(self):
                return programs.AudioSample(frozenset(world.capture), frozenset(world.playback), world.mono) if world.audio_known and not world.audio_stale else None

        fakes = {
            "idle_seconds": lambda: (world.now - world.last_input).total_seconds(),
            "tick_ms": lambda: world.ticks,
            "boot_marker": lambda: world.boot,
            "time_zone": lambda: "FLE Standard Time",
            "held_time_zone": lambda: None,
            "removable_roots": lambda extra: set(),
            "call_in_progress": lambda webcam=True: world.registry_call,
            "pause_media": lambda: 0,
            "ai_process_trees": lambda names: world.ai_trees(),
            "sleep_supported": lambda: world.sleep_exists,
            "hibernate_allowed": lambda: True,
            "suspend": self._suspend,
            "monitor_off": lambda hwnd: self.calls.append(("monitor_off", self.now)),
            "hibernate": self._hibernate,
            "shut_down": self._shut_down,
            "keep_awake": self._keep_awake,
            "last_error": lambda: 5,
            "KeyboardGuard": Guard,
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(winapi, name, fake)
        monkeypatch.setattr(programs, "AudioWatch", Audio)
        monkeypatch.setattr(programs, "front_name", lambda: world.front)
        monkeypatch.setattr(runtime, "datetime", Clock)
        monkeypatch.setattr(runtime, "time", Time())
        for name, fake in {"LockScreen": Lock, "ReportWindow": Window, "WarningWindow": Window, "Card": Window, "SettingsWindow": Window, "Tray": Tray}.items():
            monkeypatch.setattr(runtime, name, fake)
        monkeypatch.setattr(runtime.presence, "Presence", Camera)
        folder.mkdir(exist_ok=True)
        config.save(folder / config.CONFIG_NAME, Config(settings))

    # Windows

    def _suspend(self):
        self.calls.append(("suspend", self.now))
        return self.sleep_exists and self.sleep_answer

    def _keep_awake(self, on):
        if on:
            self.awake_asked += 1
        if on and self.awake_refused:
            return False
        if not self.awake or self.awake[-1][1] != on:
            self.awake.append((self.now, on))
        return True

    def _look(self, name):
        """Что уже сделано к моменту вызова Windows. Журнал читаем отдельным соединением: видно только записанное на диск."""
        self.calls.append((name, self.now))
        db = sqlite3.connect(self.folder / "journal.sqlite3")
        self.at_call = {
            "last_row": db.execute("SELECT kind, payload FROM events ORDER BY id DESC LIMIT 1").fetchone(),
            "beat": db.execute("SELECT state FROM heartbeat").fetchone()[0],
            "lock": self.rt.lock.mode,
            "guard": self.rt.guard.active,
        }
        db.close()

    def _shut_down(self):
        self._look("shut_down")
        if self.power_answer:
            return self.power_answer
        if self.powers_off:
            raise PowerOff
        return 0

    def _hibernate(self):
        self._look("hibernate")
        if self.power_answer:
            return self.power_answer
        if self.hibernated_for is not None:
            self.skip(self.hibernated_for)
        return 0

    # Время

    audio_stale = False  # образец снят до сна компьютера

    def skip(self, delta: timedelta):
        """Время идёт, а программа нет: компьютер спал или был выключен."""
        self.now += delta
        self.wall += delta.total_seconds()
        self.mono += delta.total_seconds()
        self.ticks += int(delta.total_seconds() * 1000)

    def start(self, storage: Storage | None = None):
        if storage is None:
            storage = Storage(self.folder / "journal.sqlite3")
            storage.db.execute("PRAGMA synchronous=OFF")  # ночь — тысячи записей: тест не ждёт диск
        self.rt = Runtime(
            Root(), data=self.folder, cfg=config.load(self.folder / config.CONFIG_NAME), storage=storage, test=False, test_key_dir=None
        )
        self.rt.start()
        return self.rt

    def crash(self):
        """Программа пропала без штатного конца. Непрочитанное соединение с журналом закрываем: на Windows файл иначе занят."""
        self.rt.storage.db.close()

    def reboot(self, delta: timedelta):
        """Компьютер выключен, потом включён: тики начались заново, метка загрузки новая."""
        self.crash()
        self.skip(delta)
        self.ticks = 60_000
        self.boot = (self.boot or BOOT) + 10_000_000
        self.last_input = self.now
        return self.start()

    def restart(self, delta: timedelta = timedelta(seconds=5)):
        self.crash()
        self.skip(delta)
        return self.start()

    def step(self, seconds: int = 1):
        self.skip(timedelta(seconds=seconds))
        self.rt._loop()
        shown = self.rt.lock.mode is not None
        if not self.locks or self.locks[-1][1] != shown:
            self.locks.append((self.now, shown))
        view = self.rt.warn.view
        if view is not None and (not self.warnings or self.warnings[-1][1]["text"] != view["text"]):
            self.warnings.append((self.now, view))

    def run(self, until: datetime, seconds: int = 1):
        while self.now < until:
            self.step(seconds)

    # Что получилось

    def rows(self, *kinds):
        return self.rt.storage.events_since(kinds, datetime(2000, 1, 1))

    def power(self):
        return [(when, kind, data) for when, kind, data in self.rows(*POWER_KINDS)]

    def errors(self) -> str:
        path = self.folder / "error.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.fixture
def make_world(tmp_path, monkeypatch):
    worlds = []

    def make(settings=Settings(), start=at(-20)):
        worlds.append(World(tmp_path / "data", monkeypatch, settings, start))
        return worlds[-1]

    yield make
    for world in worlds:
        if world.rt is not None:
            world.rt.storage.db.close()


# Целые ночи


def test_default_night_locks_and_sleeps_as_before(make_world):
    w = make_world()
    w.start()
    w.run(at(5))
    assert w.rt.lock.mode == "night" and w.rt.guard.active
    assert w.rt.lock.view["power"] == RU["power_left_sleep"].format(left="05:00")
    assert w.rt.lock.view["power_button"] == RU["power_cancel_button"]
    w.run(at(45))
    w.run(at(6 * 60 + 5), 5)
    assert w.power() == [(at(10), "sleep", {"method": "monitor_off", "ok": False})]  # обычного сна нет, это не отказ
    assert w.calls == [("suspend", at(10)), ("monitor_off", at(10))]
    assert w.locks == [(at(-20, 1), False), (at(0), True), (at(6 * 60), False)]
    assert [k for _, k, _ in w.rows("night_lock_start", "night_lock_end", "bypass", "exception_start")] == ["night_lock_start", "night_lock_end"]
    assert w.warnings == []
    assert w.awake == [(at(-20, 1), False)]
    assert w.errors() == ""


def test_zoom_at_bedtime_holds_the_lock_then_the_night_goes_on(make_world):
    w = make_world(Settings(allowed_programs=("Zoom.exe",), night_action="shutdown", night_action_ack=("shutdown",)))
    w.start()
    w.run(at(-10))
    w.capture = {"zoom.EXE"}
    w.run(at(5))
    assert w.rt.lock.mode is None and not w.rt.guard.active
    assert w.rt.tray.title == RU["tray_waiting"].format(name="Zoom.exe")
    w.run(at(30))
    assert w.warnings == []
    w.capture = set()
    w.run(at(31, 30))
    when, view = w.warnings[0]
    assert when == at(31)
    assert view["text"] == RU["program_warn_text"].format(name="Zoom.exe")
    assert w.rt.warn.view["countdown"] == "00:30"
    with pytest.raises(PowerOff):
        w.run(at(60))
    assert [shown for shown in w.locks if shown[1]] == [(at(32), True)]
    assert w.calls == [("shut_down", at(42))]
    held = w.rows("exception_start", "exception_end", "reminder_shown", "final_warning_shown", "lock_warning")
    assert held == [
        (at(0), "exception_start", {"program": "Zoom.exe", "reason": "mic"}),
        (at(31), "lock_warning", {"method": "program"}),
        (at(32), "exception_end", {"program": "Zoom.exe"}),
    ]
    assert w.errors() == ""


def test_shutdown_accepted_then_a_new_boot_in_the_morning(make_world):
    w = make_world(SHUTDOWN)
    w.start()
    with pytest.raises(PowerOff):
        w.run(at(30))
    assert w.calls == [("shut_down", at(10))]
    assert w.at_call == {
        "last_row": ("power_request", json.dumps({"action": "shutdown"})), "beat": "power", "lock": None, "guard": False,
    }
    w.reboot(timedelta(hours=7))
    w.run(w.now + timedelta(minutes=2))
    assert [(kind, data) for _, kind, data in w.power()] == [("power_request", {"action": "shutdown"}), ("power_done", {"action": "shutdown"})]
    assert w.rows("restart_during_lock", "bypass") == []
    assert w.warnings == []
    w.restart()
    assert len(w.rows("power_done")) == 1  # команда закрыта, второй записи нет


def test_a_new_boot_the_same_night_locks_and_does_not_shut_down_again(make_world):
    w = make_world(SHUTDOWN)
    w.start()
    with pytest.raises(PowerOff):
        w.run(at(30))
    w.reboot(timedelta(minutes=50))
    w.step()
    assert w.rt.lock.mode == "night"
    assert w.rt.lock.view["power"].startswith("Компьютер уснёт через")
    w.run(at(6 * 60 - 10), 5)
    assert [name for name, _ in w.calls] == ["shut_down", "suspend", "monitor_off"]
    assert w.rows("restart_during_lock", "bypass", "power_failed") == []


def test_blocked_shutdown_brings_the_lock_back_and_tells_in_the_morning(make_world):
    w = make_world(SHUTDOWN)
    w.powers_off = False
    w.start()
    w.run(at(11))
    assert w.rt.lock.mode is None and not w.rt.guard.active  # экран открыт: можно ответить программе про несохранённую работу
    w.run(at(12, 10))
    assert w.rt.lock.mode == "night" and w.rt.guard.active
    blocked = RU["power_failed_shutdown"].format(reason=RU["power_reason_blocked"])
    assert (w.rt.lock.view["power"], w.rt.lock.view["power_button"]) == (blocked, RU["power_cancel_button"])
    w.run(at(45))
    w.run(at(6 * 60 - 5), 5)
    assert w.warnings == []  # под блокировкой окна нет
    assert w.rt.lock.view["power"] == blocked
    assert [(when, kind) for when, kind, _ in w.power()] == [(at(10), "power_request"), (at(12), "power_failed"), (at(22), "sleep")]
    w.run(at(6 * 60 + 1))
    assert w.rt.warn.view == {"title": RU["power_notice_title"], "text": blocked, "countdown": "", "button": RU["warn_button"]}
    w.restart()
    w.step()
    assert w.rt.warn.view is not None  # перезапуск окно не теряет
    w.rt.warn.callbacks["on_close"]()
    w.step()
    assert w.rt.warn.view is None
    w.restart()
    w.step()
    assert w.rt.warn.view is None
    assert len(w.rows("power_notice_closed")) == 1


@pytest.mark.parametrize("asleep", [timedelta(seconds=30), timedelta(hours=2)])
def test_hibernation_done_and_resumed_at_night(make_world, asleep):
    w = make_world(HIBERNATE)
    w.hibernated_for = asleep
    w.start()
    w.run(at(10))
    assert w.at_call["beat"] == "power" and w.at_call["lock"] == "night" and w.at_call["guard"]
    woke = w.now
    assert woke == at(10) + asleep
    w.last_input = woke
    w.step()
    assert w.rt.lock.mode == "night"
    w.run(woke + timedelta(minutes=30))
    assert [(kind, data.get("action")) for _, kind, data in w.power()] == [("power_request", "hibernate"), ("power_done", "hibernate"), ("sleep", None)]
    done, sleep = w.power()[1][0], w.power()[2][0]
    assert done == woke + timedelta(seconds=1)
    assert sleep - done == timedelta(minutes=10)
    assert w.rows("power_failed", "bypass", "clock_change") == []


def test_hibernation_until_the_day_ends_the_night(make_world):
    w = make_world(HIBERNATE)
    w.hibernated_for = timedelta(hours=8)
    w.start()
    w.run(at(10))
    w.step()
    assert w.rt.lock.mode is None
    assert [kind for _, kind, _ in w.power()] == ["power_request", "power_done"]
    assert w.warnings == []


def test_hibernation_that_never_happened_is_reported(make_world):
    w = make_world(HIBERNATE)
    w.hibernated_for = None
    w.start()
    w.run(at(13))
    assert w.rt.lock.mode == "night"
    assert w.power()[1] == (at(12), "power_failed", {"action": "hibernate", "reason": "blocked", "code": 0})


@pytest.mark.parametrize("settings", [Settings(), SHUTDOWN, HIBERNATE])
def test_cancel_lasts_through_a_restart_until_the_next_night(make_world, settings):
    w = make_world(settings)
    w.start()
    w.run(at(5))
    w.rt.lock.callbacks["on_cancel"]()
    w.step()
    assert (w.rt.lock.view["power"], w.rt.lock.view["power_button"]) == (RU["power_cancelled"], "")
    w.restart()
    w.step()
    assert w.rt.lock.view["power"] == RU["power_cancelled"]
    w.run(at(6 * 60 + 5), 5)
    assert w.calls == []
    assert w.power() == [(at(5), "power_cancel", {"action": settings.night_action})]
    w.skip(at(24 * 60 - 1) - w.now)
    if settings is SHUTDOWN:
        with pytest.raises(PowerOff):
            w.run(at(24 * 60 + 15))
    else:
        w.run(at(24 * 60 + 11))
    assert w.calls[0][1] == at(24 * 60 + 10)  # следующей ночью действие снова есть


def test_cancel_is_found_after_the_report_time_was_moved_the_same_night(make_world):
    w = make_world(Settings(night_action="shutdown", night_action_ack=("shutdown",), apply_changes_now=True))
    w.start()
    w.run(at(5))
    w.rt.cancel_power()
    w.rt.core.request_settings(Settings(night_action="shutdown", night_action_ack=("shutdown",), apply_changes_now=True, report_time="02:06", reminder_time="02:07", night_time="02:08"), w.now)
    config.save(w.folder / config.CONFIG_NAME, Config(w.rt.core.s))
    w.run(at(9))
    w.restart()
    assert w.rt.core.s.report_time == "02:06"
    w.run(at(40))
    assert w.calls == []


@pytest.mark.parametrize("cancelled", [False, True])
def test_a_night_prolonged_by_a_waiting_change_remembers_the_attempt_after_a_restart(make_world, cancelled):
    """Утро сдвинули с 06:00 на 08:00, срок изменения прошёл, пока программы не было: ночь та же, второй попытки нет."""
    early = replace(SHUTDOWN, morning_time="06:00", ai_cap_time="06:00")
    w = make_world(early)
    w.start()
    w.step()
    later = replace(early, morning_time="08:00")
    w.rt.core.request_settings(later, w.now)
    config.save(w.folder / config.CONFIG_NAME, Config(later))
    if cancelled:
        w.run(at(5))
        w.rt.cancel_power()
        w.run(at(6))
        w.restart(at(4 * 60 + 30) - w.now)
    else:
        with pytest.raises(PowerOff):
            w.run(at(15))
        w.reboot(at(4 * 60 + 30) - w.now)
    before = [name for name, _ in w.calls].count("shut_down")
    w.run(at(4 * 60 + 45))
    assert w.rt.core.s.morning_time == "08:00" and w.rt.lock.mode == "night"
    assert [name for name, _ in w.calls].count("shut_down") == before
    if cancelled:
        assert w.calls == []


def test_stay_awake_from_the_lock_until_the_morning(make_world):
    w = make_world(AWAKE)
    w.start()
    w.run(at(45))
    assert w.rt.lock.view["power"] == w.rt.lock.view["power_button"] == ""
    w.run(at(6 * 60 + 5), 5)
    assert w.awake == [(at(-20, 1), False), (at(0), True), (at(6 * 60), False)]
    assert w.calls == [] and w.power() == []


def test_refused_stay_awake_is_said_once_and_tried_again(make_world):
    w = make_world(AWAKE)
    w.awake_refused = True
    w.start()
    w.run(at(3))
    assert w.power() == [(at(0), "power_failed", {"action": "awake", "reason": "error", "code": 5})]
    assert w.rt.lock.view["power"] == RU["power_failed_awake"].format(reason=RU["power_reason_error"].format(code=5))
    assert w.awake_asked > 100
    w.awake_refused = False
    w.run(at(4))
    assert w.awake[-1][1] is True


def ai_worker(world, until, broken=lambda now: False):
    """claude.exe занимает целое ядро до until. broken — когда чтение процессов падает."""

    def trees():
        if broken(world.now):
            raise OSError("процессы не читаются")
        cpu = min(world.now, until).timestamp()
        return [ai_watch.Tree(("claude.exe", 10, 1.0), "claude.exe", (ai_watch.Proc((10, 1.0), cpu, 0.0),))]

    world.ai_trees = trees


def test_ai_mode_keeps_the_computer_on_and_then_gives_a_minute(make_world):
    w = make_world(SHUTDOWN)
    ai_worker(w, until=at(60))
    w.start()
    w.run(at(-10))
    w.rt.report.callbacks["on_ai"](True)
    w.run(at(50))
    assert w.rt.lock.view["ai_view"] is True
    assert w.rt.lock.view["power"] == w.rt.lock.view["power_button"] == ""
    assert w.calls == [] and w.awake[-1] == (at(0), True)
    with pytest.raises(PowerOff):
        w.run(at(90))
    (ended, _, data), = w.rows("ai_mode_end")
    assert data == {"reason": "quiet"}
    assert at(70) <= ended <= at(71, 30)
    assert w.calls == [("shut_down", ended + timedelta(seconds=60))]


def test_ai_read_errors_do_not_end_the_mode(make_world):
    """Ошибка опроса — не тишина: иначе ночное действие оборвало бы идущую работу ИИ."""
    w = make_world(SHUTDOWN)
    ai_worker(w, until=at(500), broken=lambda now: now > at(5))
    w.start()
    w.run(at(-10))
    w.rt.report.callbacks["on_ai"](True)
    w.run(at(40))
    assert w.rt.core.ai_mode and w.rt._ai_last == (True, ("claude.exe",))
    assert w.calls == [] and w.rows("ai_mode_end") == []
    assert "процессы не читаются" in w.errors()


def test_ai_mode_lost_by_a_restart_leaves_only_plain_sleep(make_world):
    w = make_world(SHUTDOWN)
    ai_worker(w, until=at(500))
    w.start()
    w.run(at(-10))
    w.rt.report.callbacks["on_ai"](True)
    w.run(at(5))
    w.restart()
    w.run(at(30))
    assert [name for name, _ in w.calls] == ["suspend", "monitor_off"]


def test_ai_box_ticked_before_the_lock_survives_a_restart(make_world):
    w = make_world(SHUTDOWN)
    ai_worker(w, until=at(500))
    w.start()
    w.run(at(-10))
    w.rt.report.callbacks["on_ai"](True)
    w.run(at(-5))
    w.restart()
    w.run(at(30))
    assert "shut_down" not in [name for name, _ in w.calls]


def test_ai_mode_paused_by_an_unlock_survives_a_restart(make_world):
    w = make_world(SHUTDOWN)
    ai_worker(w, until=at(500))
    w.start()
    w.run(at(-10))
    w.rt.report.callbacks["on_ai"](True)
    w.run(at(5))
    w.rt.storage.log([Event("ai_mode_end", w.now, {"reason": "unlock"})])
    w.restart()
    w.run(at(30))
    assert "shut_down" not in [name for name, _ in w.calls]


# Рискованное действие: порядок и отказы


@pytest.mark.parametrize("how", ["locked", "memory"])
def test_without_a_journal_on_disk_windows_is_not_called(make_world, monkeypatch, how):
    w = make_world(SHUTDOWN)
    w.start(Storage(Path(":memory:")) if how == "memory" else None)
    w.run(at(9, 59))
    if how == "locked":
        log = w.rt.storage.log

        def refuse(events):
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(w.rt.storage, "log", refuse)
        w.run(at(10, 5))
        monkeypatch.setattr(w.rt.storage, "log", log)
    w.run(at(10, 10))
    assert w.calls == []
    assert w.rt.lock.mode == "night"
    assert w.rt.lock.view["power"] == RU["power_failed_shutdown"].format(reason=RU["power_reason_journal"])
    assert [(when, kind) for when, kind, _ in w.power()] == [(at(10), "power_request"), (at(10), "power_failed")]  # строки не потерялись


@pytest.mark.parametrize("settings, name", [(SHUTDOWN, "shut_down"), (HIBERNATE, "hibernate")])
def test_a_refusal_shows_the_windows_code_and_keeps_the_lock(make_world, settings, name):
    w = make_world(settings)
    w.power_answer = 1300
    w.start()
    w.run(at(10, 1))
    assert w.calls == [(name, at(10))]
    assert w.rt.lock.mode == "night" and w.rt.guard.active
    assert "1300" in w.rt.lock.view["power"]
    w.run(at(45))
    assert [n for n, _ in w.calls] == [name, "suspend", "monitor_off"]


def test_a_crash_inside_the_call_is_a_refusal(make_world, monkeypatch):
    w = make_world(SHUTDOWN)

    def broken():
        raise OSError("вызов сломался")

    monkeypatch.setattr(winapi, "shut_down", broken)
    w.start()
    w.run(at(10, 1))
    assert w.power()[-1][2] == {"action": "shutdown", "reason": "error", "code": winapi.ERROR_GEN_FAILURE}
    assert w.rt.lock.mode == "night"
    assert "вызов сломался" in w.errors()


@pytest.mark.parametrize("settings", [Settings(), SHUTDOWN, HIBERNATE])
def test_nothing_happens_while_the_lock_is_not_on_screen(make_world, settings):
    """Экран не построился: ни сна, ни выключения. Когда он появился, действие выполняется."""
    w = make_world(settings)
    w.powers_off = False
    w.start()
    w.rt.lock.show_fails = True
    w.run(at(15))
    assert w.calls == []
    assert "экран не построить" in w.errors()
    w.rt.lock.show_fails = False
    w.step()
    assert w.calls and w.calls[0][1] == at(15, 1)


@pytest.mark.parametrize("settings", [Settings(), SHUTDOWN, HIBERNATE])
def test_another_screen_instead_of_the_night_lock_stops_the_action(make_world, settings):
    w = make_world(settings)
    w.start()
    w.rt.lock.stuck = "break"
    w.run(at(12))
    assert w.calls == [] and w.power() == []


def test_a_refused_sleep_is_told_once_a_night(make_world):
    w = make_world()
    w.sleep_exists, w.sleep_answer = True, False
    w.start()
    w.run(at(11))
    assert w.rt.lock.view["power"] == RU["power_failed_sleep"].format(reason=RU["power_reason_error"].format(code=5))
    w.last_input = w.now  # экран снова включили: через 10 минут сон просят опять
    w.run(at(25))
    assert [name for name, _ in w.calls] == ["suspend", "monitor_off"] * 2
    assert [kind for _, kind, _ in w.power()] == ["sleep", "power_failed", "sleep"]


def test_an_action_without_consent_is_written_once_and_replaced_by_sleep(make_world):
    w = make_world(Settings(night_action="shutdown"))
    w.start()
    w.run(at(15))
    assert [name for name, _ in w.calls] == ["suspend", "monitor_off"]
    assert w.errors().count("night_action_ack") == 1


# Следующий запуск


@pytest.mark.parametrize(
    ("settings", "boot", "kind", "reason"),
    [
        (SHUTDOWN, "new", "power_done", None),
        (SHUTDOWN, "same", "power_failed", "same_boot"),
        (SHUTDOWN, "unreadable", "power_failed", "same_boot"),
        (HIBERNATE, "new", "power_failed", "no_resume"),
        (HIBERNATE, "same", "power_failed", "same_boot"),
    ],
)
@pytest.mark.parametrize("beat", ["power", "night"])
def test_next_start_closes_the_request(make_world, monkeypatch, settings, boot, kind, reason, beat):
    w = make_world(settings)
    w.hibernated_for = None
    if beat == "night":  # программа пропала между записью команды и heartbeat
        monkeypatch.setattr(Runtime, "_beat", lambda self, now, real=Runtime._beat: None if self.core.power_running else real(self, now))
    w.start()
    if settings is SHUTDOWN:
        with pytest.raises(PowerOff):
            w.run(at(11))
    else:
        w.run(at(10))
    assert w.at_call["beat"] == beat
    if boot == "new":
        w.reboot(timedelta(minutes=5))
    else:
        w.boot = None if boot == "unreadable" else w.boot
        w.restart(timedelta(minutes=5))
    action = settings.night_action
    payload = {"action": action} if reason is None else {"action": action, "reason": reason, "code": 0}
    assert [(k, d) for _, k, d in w.rows("power_done", "power_failed")] == [(kind, payload)]
    assert w.rows("bypass", "restart_during_lock") == []
    w.step()
    text = w.rt.lock.view["power"]
    if reason is None:
        assert text.startswith("Компьютер уснёт через")
    else:
        assert RU[f"power_reason_{reason}"] in text
    w.run(w.now + timedelta(minutes=15))
    assert [name for name, _ in w.calls][1:] == ["suspend", "monitor_off"]  # второй попытки за ночь нет


def test_windows_closing_the_app_late_is_not_a_bypass(make_world):
    """Windows закрывает программы не сразу: heartbeat после команды уже был."""
    w = make_world(SHUTDOWN)
    w.powers_off = False
    w.start()
    w.run(at(11, 30))
    assert w.rt.storage.last_beat()[0] > at(10)
    w.restart()
    assert w.rows("bypass", "restart_during_lock") == []
    assert [data["reason"] for _, _, data in w.rows("power_failed")] == ["same_boot"]


def test_the_same_boot_after_a_failed_request_is_still_a_bypass(make_world):
    """Отказ уже записан, блокировка вернулась: снятая после этого программа — обычный обход."""
    w = make_world(SHUTDOWN)
    w.power_answer = 5
    w.start()
    w.run(at(11))
    w.restart()
    assert [data["reason"] for _, _, data in w.rows("bypass")] == ["restart"]
    w.step()
    assert "5" in w.rt.lock.view["power"] and w.rt.lock.view["power"].startswith("Компьютер не выключился")  # отказ пережил перезапуск


def test_yesterdays_failure_is_a_notice_and_not_tonights_lock_line(make_world):
    w = make_world(HIBERNATE)
    w.hibernated_for = None
    w.start()
    w.run(at(10))
    w.reboot(timedelta(hours=23, minutes=40))  # 01:50 следующей ночи
    w.step()
    assert w.rt.warn.view["text"] == RU["power_failed_hibernate"].format(reason=RU["power_reason_no_resume"])
    w.run(at(24 * 60 + 5))
    assert w.rt.lock.view["power"] == RU["power_left_hibernate"].format(left="05:00")  # новая ночь: своя попытка и чистая строка
    assert w.rt.warn.view is None


def test_a_refused_sleep_does_not_close_a_request(make_world):
    w = make_world(SHUTDOWN, start=DAY)
    storage = Storage(w.folder / "journal.sqlite3")
    storage.log([
        Event("power_request", at(10), {"action": "shutdown"}),
        Event("power_failed", at(10), {"action": "awake", "reason": "error", "code": 5}),
    ])
    storage.beat(at(10), "power", 0.0, at(10).timestamp(), 1_000_000, BOOT)
    w.boot = BOOT + 1
    w.start(storage)
    assert [data for _, _, data in w.rows("power_done")] == [{"action": "shutdown"}]


def test_damaged_power_rows_do_not_stop_the_start(make_world):
    w = make_world(SHUTDOWN, start=at(20))
    storage = Storage(w.folder / "journal.sqlite3")
    bad = ["null", "[]", '{"action": []}', '{"action": "shutdown", "reason": {}, "code": 1}', '{"action": "x", "reason": "error"}', "{bad"]
    for payload in bad:
        for kind in ("power_failed", "power_request", "power_done", "power_notice_closed", "ai_mode_end"):
            storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-26T02:10:00", kind, payload))
    storage.db.commit()
    w.start(storage)
    w.run(at(45))
    assert w.rt.lock.mode == "night"
    assert [name for name, _ in w.calls] == ["suspend", "monitor_off"]  # испорченная команда — тоже попытка: второго выключения нет


# Окно об отказе


def test_the_notice_waits_for_a_program_and_for_another_warning(make_world):
    w = make_world(ZOOM, start=DAY)
    w.start()
    w.rt._write_journal([Event("power_failed", w.now, {"action": "sleep", "reason": "error", "code": 7})])
    w.capture = {"Zoom.exe"}
    w.step()
    assert w.rt.warn.view is None
    w.capture = set()
    w.rt.core._warning_on = True
    w.rt._sync_ui(w.now)
    assert w.rt.warn.view["title"] == RU["warn_title"]
    w.rt.warn.callbacks["on_close"]()  # закрыли «Скоро блокировка», а не сообщение об отказе
    assert w.rows("power_notice_closed") == []
    w.run(w.now + timedelta(minutes=3))
    assert w.rt.warn.view["title"] == RU["power_notice_title"]


def test_a_broken_notice_window_does_not_reach_the_failsafe(make_world):
    w = make_world(start=DAY)
    w.start()
    w.rt._write_journal([Event("power_failed", w.now, {"action": "sleep", "reason": "error", "code": 7})])
    w.rt.warn.fails = True
    for _ in range(12):
        w.step()
    assert w.rt._failsafe.count == 0
    assert w.errors().count("окно сломалось") >= 1


# Программы из списка и звонок


def test_a_program_added_at_night_does_not_lift_the_lock(make_world):
    w = make_world()
    w.start()
    w.run(at(1))
    config.save(w.folder / config.CONFIG_NAME, Config(ZOOM))
    w.capture = {"Zoom.exe"}
    w.run(at(8))
    assert w.rt.cfg.settings.allowed_programs == ("Zoom.exe",)  # файл уже прочитан, но список ждёт утра
    assert w.rt.lock.mode == "night"


def test_a_window_in_front_holds_the_lock_only_while_it_is_used(make_world):
    w = make_world(ZOOM)
    w.start()
    w.front = "Zoom.exe"
    w.run(at(-1))
    w.last_input = w.now  # последний ввод в 01:59, active_gap_s 120
    w.run(at(2, 50))
    assert w.rt.lock.mode is None
    w.run(at(3))
    assert w.rt.lock.mode == "night"  # до 02:01 окном ещё пользовались, потом прошли 120 секунд ожидания
    w.last_input = w.now
    w.run(at(5))
    assert w.rt.lock.mode == "night"  # под блокировкой окно впереди не считается


def test_a_break_waits_for_a_program_and_comes_after_it(make_world):
    w = make_world(ZOOM, start=DAY)
    w.capture = {"Zoom.exe"}
    w.start()
    w.rt.core.restore_active(30 * 60 - 60)
    for _ in range(180):
        w.last_input = w.now
        w.step()
    assert w.rt.lock.mode is None
    assert [data for _, _, data in w.rows("break_postponed")] == [{"reason": "program", "program": "Zoom.exe"}]
    w.capture = set()
    ended = w.now
    w.run(ended + timedelta(seconds=119))
    assert w.rt.lock.mode is None and w.rt.warn.view["text"] == RU["program_warn_text"].format(name="Zoom.exe")
    w.run(ended + timedelta(seconds=121))
    assert w.rt.lock.mode == "break"


def test_getting_up_during_a_call_counts_the_break_and_the_water(make_world):
    """Весь путь через опрос и кнопки карточки: предупреждение, карточка, отсчёт, вода. Экран ни разу не блокируется."""
    w = make_world(ZOOM, start=DAY)
    w.capture = {"Zoom.exe"}
    w.start()
    w.rt.core.restore_active(30 * 60)
    w.last_input = w.now
    w.step()
    card = w.rt.remind
    assert card.view["title"] == RU["remind_title"].format(minutes="5 минут") and w.rt.warn.view is None
    card.view["buttons"][0][1]()
    w.step(2)
    assert card.view["id"] == "walk"
    w.capture = set()  # собеседники разошлись, пока человек ходит
    w.run(w.now + timedelta(minutes=5))
    assert card.view["id"] == "done" and w.rt.warn.view is None
    card.view["buttons"][0][1]()
    w.step()
    assert card.view is None and w.locks == [(w.locks[0][0], False)]
    assert [kind for _, kind, _ in w.rows("break_reminder", "break_walk", "break_done", "water_drunk")] == [
        "break_reminder", "break_walk", "break_done", "water_drunk"
    ]


@pytest.mark.parametrize(
    ("names", "in_call", "mic_busy"),
    [(set(), False, False), ({"Teams.exe"}, True, True), ({"DiscordPTB.exe"}, False, True), ({"Discord.exe", "Zoom.exe"}, True, True), ({"?"}, True, True)],
)
def test_who_records_decides_the_call(make_world, names, in_call, mic_busy):
    w = make_world(start=DAY)
    w.start()
    w.capture = names
    assert w.rt._poll_use(0.0) == (programs.Use(), in_call, mic_busy)


@pytest.mark.parametrize("signal", ["capture", "registry"])
def test_a_call_lasts_15_seconds_after_its_last_sign(make_world, signal):
    w = make_world(start=DAY)
    w.start()
    w.capture, w.registry_call = ({"Teams.exe"}, False) if signal == "capture" else (set(), True)
    w.step()
    w.capture, w.registry_call = set(), False
    w.step(14)
    assert w.rt._in_call
    w.step(1)
    assert not w.rt._in_call


def test_a_call_that_only_core_audio_sees_postpones_the_break(make_world):
    """Реестр доступа к микрофону бывает устаревшим: звонок виден только по потоку записи."""
    w = make_world(start=DAY)
    w.capture = {"Teams.exe"}
    w.start()
    w.rt.core.restore_active(30 * 60)
    w.step()
    assert w.rt.lock.mode is None
    assert [data for _, _, data in w.rows("break_postponed")] == [{"reason": "call"}]


@pytest.mark.parametrize("settings", [SHUTDOWN, HIBERNATE, Settings()])
def test_a_busy_microphone_holds_only_the_risky_action(make_world, settings):
    w = make_world(settings)
    w.powers_off = False
    w.capture = {"Discord.exe"}
    w.start()
    w.run(at(20))
    if settings.night_action == "sleep":
        assert w.calls[0] == ("suspend", at(10))
        return
    assert w.calls == []
    assert (w.rt.lock.view["power"], w.rt.lock.view["power_button"]) == (RU["power_wait_call"], RU["power_cancel_button"])
    w.capture = set()
    w.run(at(20) + timedelta(seconds=61))
    assert w.calls == [(("hibernate" if settings is HIBERNATE else "shut_down"), at(21))]


@pytest.mark.parametrize("error", ["", "AudioError: 0x80070005"])
def test_unreadable_audio_is_logged_and_only_holds_what_it_must(make_world, error):
    w = make_world(SHUTDOWN)
    w.audio_known, w.audio_error = False, error
    w.start()
    w.run(at(20))
    assert w.calls == []
    assert w.rt.lock.view["power"] == RU["power_wait_unknown"]
    assert (error or "Windows не отвечает") in w.errors()
    assert w.errors().count("Звук не прочитан") <= 45  # не чаще раза в минуту
    assert w.rt._failsafe.count == 0


def test_unreadable_audio_with_an_empty_list_does_not_change_plain_sleep(make_world):
    w = make_world()
    w.audio_known = False
    w.start()
    w.run(at(9))
    assert w.rt.lock.view["power"] == RU["power_left_sleep"].format(left="01:00")
    w.run(at(11))
    assert w.calls[0] == ("suspend", at(10))


def test_a_broken_foreground_check_does_not_reach_the_failsafe(make_world, monkeypatch):
    w = make_world(ZOOM, start=DAY)
    w.start()

    def broken():
        raise OSError("окно не прочитать")

    monkeypatch.setattr(programs, "front_name", broken)
    for _ in range(12):
        w.last_input = w.now
        w.step()
    assert w.rt._failsafe.count == 0
    assert "окно не прочитать" in w.errors()


# Экран


def test_an_accepted_code_hides_the_power_row(make_world):
    """Рядом с отсчётом разблокировки кнопка «Отменить на эту ночь» читалась бы как отмена разблокировки."""
    w = make_world()
    w.start()
    w.run(at(1))
    assert w.rt.emergency(w.rt.core.emergency_code) == ""
    w.step()
    assert (w.rt.lock.view["power"], w.rt.lock.view["power_button"]) == ("", "")


def test_the_background_comes_from_the_file_and_is_painted_after_the_lock(make_world):
    w = make_world(Settings(lock_background="lake"))
    w.start()
    w.run(at(0, 2))
    assert w.rt.lock.painted == [("lake", "night")] * 3
    config.save(w.folder / config.CONFIG_NAME, Config(Settings(lock_background="ridge")))
    w.rt._cfg_mtime = None
    w.run(at(0, 10))
    assert w.rt.lock.painted[-1] == ("ridge", "night")


def test_a_paint_error_keeps_the_lock_and_the_failsafe_quiet(make_world):
    w = make_world(Settings(lock_background="lake"))
    w.start()
    w.rt.lock.paint_fails = True
    w.run(at(1))
    assert w.rt.lock.mode == "night" and w.rt.guard.active
    assert w.rt._failsafe.count == 0
    assert "фон не нарисовать" in w.errors()


def test_test_mode_has_no_power_line():
    rt = Runtime.__new__(Runtime)
    rt.cfg = Config()
    s = config.short_settings()
    from app.core import Core

    rt.core = Core(s, DAY)
    lock = DAY + timedelta(minutes=4, seconds=1)
    rt.core.tick(lock, 0.0, 0, 0.0)
    assert rt.core.lock_visible
    assert rt._power_line(lock) == ("", "")


def test_a_brace_in_an_own_reason_text_does_not_break_the_lock(make_world):
    w = make_world()
    w.start()
    w.rt.cfg.texts["power_reason_blocked"] = "{ой"
    assert w.rt._failure_text(("shutdown", "blocked", 0)) == RU["power_failed_shutdown"].format(reason="{ой")


def test_the_settings_window_gets_programs_preview_and_hibernation(make_world, monkeypatch):
    w = make_world(start=DAY)
    w.start()
    offered = w.rt.settings_ui.callbacks
    monkeypatch.setattr(programs, "running", lambda: ["Zoom.exe"])
    assert offered["on_programs"]() == ["Zoom.exe"]
    picture = offered["on_preview"]("lake", 1920, 1200)
    assert picture.size == (1920, 1200)
    assert len(picture.getcolors(1 << 24)) > 5  # это рисунок, а не ровный фон
    assert picture.getpixel((960, 600)) == tuple(bytes.fromhex(ui_lock.BG[1:]))  # под текстом фон ровный
    monkeypatch.setattr(winapi, "hibernate_allowed", lambda: False)
    assert w.rt._settings_status(w.now)["hibernate"] is False

    def broken(*args):
        raise OSError("список не прочитан")

    monkeypatch.setattr(programs, "running", broken)
    assert offered["on_programs"]() == []
    assert offered["on_preview"]("нет такого", 1920, 1200) is None
    assert "список не прочитан" in w.errors()


def test_exit_stops_the_audio_thread_and_keeps_the_request_open_for_the_next_start(make_world):
    w = make_world(SHUTDOWN)
    w.powers_off = False
    w.start()
    w.run(at(10, 30))
    audio = w.rt._audio
    w.rt.shutdown()  # Windows закрывает программу штатно
    assert audio.stopped
    assert w.awake[-1][1] is False
    w.reboot(timedelta(hours=7))
    assert [data for _, _, data in w.rows("power_done")] == [{"action": "shutdown"}]


def test_every_new_event_is_in_the_readme():
    """Журнал читают по README: событие, которого там нет, не разобрать."""
    readme = (Path(runtime.__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    kinds = {"exception_start", "exception_end", "power_request", "power_done", "power_cancel", "power_failed", "power_notice_closed"}
    assert kinds <= set(re.findall(r"`(\w+)`", readme))
    assert {"allowed_programs", "night_action", "night_action_ack", "lock_background"} <= set(re.findall(r"`(\w+)`", readme))


def test_an_older_journal_without_the_new_settings_changes_nothing(make_world):
    """Обновление: в файле и журнале новых ключей нет. Ничего не откладывается, ночь та же."""
    w = make_world(start=DAY)
    path = w.folder / config.CONFIG_NAME
    raw = json.loads(path.read_text(encoding="utf-8"))
    old = {k: v for k, v in settings_payload(Settings()).items() if k not in ("allowed_programs", "night_action", "night_action_ack", "lock_background", "break_move")}
    path.write_text(json.dumps({**raw, "settings": old}), encoding="utf-8")
    storage = Storage(w.folder / "journal.sqlite3")
    storage.log([Event("settings_changed", DAY - timedelta(days=1), {"settings": old})])
    w.start(storage)
    w.step()
    assert Counter(kind for _, kind, _ in w.rows("settings_changed", "settings_pending")) == {"settings_changed": 1}
    assert w.rt.core.s == Settings()


def test_waking_with_a_program_in_use_does_not_flash_the_lock(make_world):
    """Первый опрос после сна идёт раньше нового образца звука: старый ничего не говорит о программе."""
    w = make_world(ZOOM, start=at(-5))
    w.playback = {"Zoom.exe"}
    w.start()
    w.run(at(5))
    assert w.rt.lock.mode is None
    w.skip(timedelta(hours=1))
    w.audio_stale = True
    w.run(w.now + timedelta(seconds=5))
    assert not any(shown for _, shown in w.locks)
    assert w.rows("media_pause") == [] and w.errors() == ""


@pytest.mark.parametrize("names, title", [({"obs64.exe"}, RU["tray_waiting"].format(name="obs64.exe")), ({programs.UNKNOWN_NAME}, RU["tray_call"])])
def test_the_tray_says_why_the_break_waits(make_world, names, title):
    w = make_world(start=DAY)
    w.start()
    w.capture = names
    w.rt.core.active_s = 60 * 60
    w.run(w.now + timedelta(seconds=3))
    assert w.rt.tray.title == title
    w.capture = set()
    w.run(w.now + timedelta(seconds=20))
    assert w.rt.lock.mode == "break" and w.rt.tray.title != title
