"""Ночное действие в ядре: когда просить сон, гибернацию или выключение, что их задерживает и что бывает после отказа.
Windows здесь нет: Night и Life ведут себя как runtime и только записывают, что попросило ядро."""

import random
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import Settings, short_settings
from app.core import Core, Event, bypass_event
from app.storage import Storage

LOCK = datetime(2026, 10, 26, 2, 0)
MORNING = datetime(2026, 10, 26, 8, 0)
SLEEP = Settings()
SHUTDOWN = Settings(night_action="shutdown", night_action_ack=("shutdown",))
HIBERNATE = Settings(night_action="hibernate", night_action_ack=("hibernate",))
AWAKE = Settings(night_action="awake", night_action_ack=("awake",))


def at(minute: float, second: int = 0) -> datetime:
    return LOCK + timedelta(minutes=minute, seconds=second)


class Night:
    """Опрос раз в секунду с 01:59:55. Начатое действие Windows «приняла» и ничего не делает: так выглядит остановленное выключение."""

    def __init__(self, settings: Settings = SHUTDOWN, start: datetime = at(0, -5), core: Core | None = None) -> None:
        self.core = core or Core(settings, start)
        self.now = start
        self.last_input = start - timedelta(minutes=2)
        self.wall = start.timestamp()
        self.ticks = 10_000_000
        self.program = ""
        self.known = True
        self.call = self.mic = self.ai = self.typing = False
        self.events: list[Event] = []
        self.sleeps: list[datetime] = []
        self.screen: list[tuple[datetime, bool]] = []  # когда блокировка появлялась и уходила

    def tick(self) -> None:
        if self.typing:
            self.last_input = self.now
        self.events += self.core.tick(
            self.now, (self.now - self.last_input).total_seconds(), self.ticks, self.wall, in_call=self.call,
            ai_active=self.ai, ai_names=("claude.exe",), program=self.program, reason="mic" if self.program else "",
            use_known=self.known, mic_busy=self.mic,
        )
        if self.core.power_ready:
            self.events += self.core.power_started(self.now)
        if self.core.take_sleep():
            self.sleeps.append(self.now)
        shown = self.core.lock_visible or self.core.break_visible
        if not self.screen or self.screen[-1][1] != shown:
            self.screen.append((self.now, shown))

    def run(self, until: datetime) -> None:
        while self.now < until:
            self.now += timedelta(seconds=1)
            self.wall += 1
            self.ticks += 1000
            self.tick()

    def pass_asleep(self, seconds: int) -> None:
        """Компьютер спал: время и тики ушли вперёд, опроса не было."""
        self.now += timedelta(seconds=seconds)
        self.wall += seconds
        self.ticks += seconds * 1000

    def move_clock(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)
        self.last_input += timedelta(seconds=seconds)  # простой в секундах от перевода часов не меняется
        self.wall += seconds

    def times(self, kind: str) -> list[datetime]:
        return [e.at for e in self.events if e.kind == kind]

    def accept_code(self) -> None:
        assert self.core.submit(self.now, self.wall, self.core.emergency_code, None) == ""


# Когда действие начинается

@pytest.mark.parametrize("settings", [SHUTDOWN, HIBERNATE])
def test_idle_night_asks_at_0210(settings):
    night = Night(settings)
    night.run(at(9, 59))
    assert night.times("power_request") == []
    assert night.core.power_left(night.now) == 1
    night.run(at(10))
    assert [(e.at, e.payload) for e in night.events if e.kind == "power_request"] == [(at(10), {"action": settings.night_action})]
    assert night.sleeps == []


def test_last_input_leaves_a_calm_minute():
    night = Night()
    night.run(at(9, 50))
    night.last_input = night.now
    night.run(at(10, 20))
    assert night.core.power_left(night.now) == 30  # срок прошёл, но минута без ввода ещё идёт
    night.run(at(11))
    assert night.times("power_request") == [at(10, 50)]


def test_typing_person_is_never_shut_down():
    night = Night()
    night.typing = True
    night.run(at(20))
    assert night.times("power_request") == []
    assert night.core.power_left(night.now) == 60
    night.typing = False
    night.run(at(22))
    assert night.times("power_request") == [at(21)]


@pytest.mark.parametrize("signal", ["call", "mic"])
def test_a_call_holds_shutdown_and_does_not_hold_sleep(signal):
    for settings, asked in ((SHUTDOWN, "power_request"), (HIBERNATE, "power_request"), (SLEEP, None)):
        night = Night(settings)
        night.run(at(5))
        setattr(night, signal, True)
        night.run(at(20))
        assert night.core.lock_visible
        assert night.sleeps == ([] if asked else [at(10)])
        assert night.times("power_request") == []
        setattr(night, signal, False)
        night.run(at(21, 30))
        assert night.times("power_request") == ([at(21)] if asked else [])


def test_unknown_audio_state():
    """Звук не прочитан: выключать нельзя никогда, а обычный сон ждёт, только если в списке есть программы."""
    night = Night(SHUTDOWN)
    night.known = False
    night.run(at(60))
    assert night.times("power_request") == [] and night.sleeps == []
    night = Night(SLEEP)
    night.known = False
    night.run(at(12))
    assert night.sleeps == [at(10)]
    night = Night(Settings(allowed_programs=("Zoom.exe",)))
    night.known = False
    night.run(at(12))
    assert night.sleeps == [] and night.core.lock_visible
    night.known = True
    night.run(at(13))
    assert night.sleeps == [at(12, 1)]


@pytest.mark.parametrize("action", ["hibernate", "shutdown", "awake"])
def test_without_the_acknowledgement_it_is_plain_sleep(action):
    others = tuple(a for a in ("hibernate", "shutdown", "awake") if a != action)
    night = Night(Settings(night_action=action, night_action_ack=others))
    night.run(at(12))
    assert night.core.night_action == "sleep"
    assert not night.core.stay_awake
    assert night.sleeps == [at(10)] and night.times("power_request") == []


def test_stay_awake_lasts_from_the_first_lock_until_the_morning():
    night = Night(AWAKE)
    night.run(at(0, -1))
    assert not night.core.stay_awake
    night.run(at(0))
    assert night.core.stay_awake
    night.run(at(30))
    night.accept_code()
    night.run(at(40))
    assert not night.core.lock_visible and night.core.stay_awake  # и пока экран открыт кодом
    assert night.core.power_left(night.now) is None
    night.run(MORNING - timedelta(seconds=1))
    assert night.core.stay_awake
    night.run(MORNING)
    assert not night.core.stay_awake
    assert night.sleeps == [] and night.times("power_request") == []


@pytest.mark.parametrize("settings", [SLEEP, SHUTDOWN, HIBERNATE])
def test_accepted_code_holds_the_action_until_the_unlock(settings):
    night = Night(replace(settings, emergency_wait_min=5))
    night.run(at(9))
    night.accept_code()
    night.run(at(13, 59))
    assert night.sleeps == [] and night.times("power_request") == []
    assert night.core.power_left(night.now) is not None  # отменить можно и сейчас
    night.run(at(43, 59))
    assert night.times("unlock") == [at(14)]
    assert night.sleeps == [] and night.times("power_request") == []
    night.run(at(55))
    assert night.sleeps + night.times("power_request") == [at(54)]  # блокировка вернулась в 02:44, срок пошёл заново


def test_code_accepted_between_the_poll_and_the_call_stops_the_action():
    for settings in (SLEEP, SHUTDOWN):
        core = Core(settings, LOCK)
        for second in range(601):
            core.tick(at(0, second), second + 100.0, second * 1000, 1e9 + second)
        assert core.power_ready == ("shutdown" if settings is SHUTDOWN else "")
        assert core.sleep_due == (settings is SLEEP)
        assert core.submit(at(10), 1e9 + 600, core.emergency_code, None) == ""
        assert core.power_ready == "" and not core.take_sleep()
        assert core.power_started(at(10)) == []


def test_key_click_between_the_poll_and_the_call_stops_the_action():
    core = Core(replace(SHUTDOWN, usb_one_click=True), LOCK)
    for second in range(601):
        core.tick(at(0, second), second + 100.0, second * 1000, 1e9 + second)
    assert core.power_ready == "shutdown"
    assert core.key_unlock(at(10), "secret") == ""
    assert core.power_ready == ""


@pytest.mark.parametrize(("settings", "sleeps", "requests"), [(SLEEP, [at(15)], []), (SHUTDOWN, [], [at(16)])])
def test_end_of_ai_mode(settings, sleeps, requests):
    """ИИ замолчал в 02:05: режим кончается в 02:15. Сон сразу, а выключение ещё минуту можно отменить."""
    night = Night(settings, start=at(-10))
    night.ai = True
    night.run(at(-9))
    night.core.set_ai_request(True, night.now)
    night.run(at(5))
    night.ai = False
    night.run(at(14, 59))
    assert night.core.power_left(night.now) is None
    night.run(at(15))
    assert night.times("ai_mode_end") == [at(15)]
    if requests:
        assert night.core.power_left(night.now) == 60
    night.run(at(16, 30))
    assert night.sleeps == sleeps and night.times("power_request") == requests


def test_never_on_a_break_in_test_mode_or_in_the_morning():
    day = datetime(2026, 10, 26, 14, 0)
    core = Core(replace(SHUTDOWN, break_interval_min=5), day)
    night = Night(start=day, core=core)
    night.typing = True
    night.run(day + timedelta(minutes=6))
    night.typing = False
    night.run(day + timedelta(minutes=40))
    assert core.break_visible and core.power_left(night.now) is None
    assert night.sleeps == [] and night.times("power_request") == []

    trial = replace(short_settings(), sleep_after_min=0.05, night_action="shutdown", night_action_ack=("shutdown",))
    night = Night(trial, start=day)
    night.run(day + timedelta(minutes=5, seconds=50))
    assert night.core.lock_visible and night.core.power_left(night.now) is None
    assert night.sleeps == [] and night.times("power_request") == []
    night = Night(replace(trial, night_action="awake", night_action_ack=("awake",)), start=day)
    night.run(day + timedelta(minutes=5))
    assert night.core.lock_visible and not night.core.stay_awake

    core = Core(SHUTDOWN, MORNING - timedelta(minutes=9))  # блокировка в 07:51, срок наступил бы в 08:01
    night = Night(start=MORNING - timedelta(minutes=9), core=core)
    night.run(MORNING + timedelta(minutes=30))
    assert night.times("power_request") == [] and night.sleeps == []


def test_action_that_was_not_started_does_not_outlive_the_morning():
    core = Core(SHUTDOWN, MORNING)
    for second in range(-700, 1):
        core.tick(MORNING + timedelta(seconds=second), second + 2000.0, (second + 700) * 1000, 1e9 + second)
        if second == -1:
            assert core.power_ready == "shutdown"
    assert core.power_ready == ""


def test_wake_and_clock_change_start_the_calm_minute_again():
    night = Night()
    night.run(at(9, 30))
    night.move_clock(3600)
    night.tick()
    assert night.core.power_left(night.now) == 60
    night.run(night.now + timedelta(seconds=59))
    assert night.times("power_request") == []
    night.run(night.now + timedelta(seconds=1))
    assert len(night.times("power_request")) == 1

    night = Night()
    night.run(at(9, 30))
    night.pass_asleep(3600)
    night.tick()
    assert night.core.power_left(night.now) == 600  # проснулся: снова весь срок


def test_long_pause_between_polls_does_not_count_as_calm():
    """Опрос завис на 50 секунд: что было в это время, неизвестно, поэтому считаем не больше пяти."""
    night = Night(replace(SHUTDOWN, sleep_after_min=1))
    night.run(at(0, 5))
    night.pass_asleep(54)
    night.run(at(1, 30))
    assert night.times("power_request") == []


# Отмена

def test_cancel_lasts_until_the_morning_and_not_longer():
    for settings in (SHUTDOWN, SLEEP):
        night = Night(settings)
        night.run(at(9, 30))
        night.events += night.core.cancel_power(night.now)
        assert night.core.power_cancelled and night.core.power_left(night.now) is None
        assert night.core.cancel_power(night.now) == []  # второй щелчок события не пишет
        night.run(at(30))
        night.accept_code()  # новая блокировка после разблокировки отмену не снимает
        night.run(MORNING + timedelta(minutes=1))
        assert [(e.at, e.payload) for e in night.events if e.kind == "power_cancel"] == [(at(9, 30), {"action": settings.night_action})]
        assert night.sleeps == [] and night.times("power_request") == []
        night.pass_asleep(int((at(24 * 60 - 1) - night.now).total_seconds()))
        night.run(at(24 * 60 + 11))
        assert night.sleeps + night.times("power_request") == [at(24 * 60 + 10)]


def test_cancel_on_the_very_tick_wins():
    core = Core(SHUTDOWN, LOCK)
    for second in range(601):
        core.tick(at(0, second), second + 100.0, second * 1000, 1e9 + second)
    assert core.power_ready == "shutdown"
    assert [e.kind for e in core.cancel_power(at(10))] == ["power_cancel"]
    assert core.power_ready == "" and core.power_started(at(10)) == []


@pytest.mark.parametrize("settings", [SHUTDOWN, SLEEP])
def test_cancel_survives_a_restart(settings):
    night = Night(settings, start=at(120))
    night.core.restore_night(at(-15), 0, 0, None)
    night.core.restore_power("cancelled")
    night.core.restore_power("tried")  # отмена главнее, в каком бы порядке ни читали журнал
    night.run(MORNING)
    assert night.sleeps == [] and night.times("power_request") == []


@pytest.mark.parametrize("used", ["cancelled", "tried"])
def test_schedule_changed_at_once_does_not_give_a_second_attempt(used):
    """С «сразу» начало ночи можно сдвинуть прямо ночью. Ночь от этого новой не становится."""
    fast = replace(SHUTDOWN, apply_changes_now=True)
    night = Night(fast)
    if used == "cancelled":
        night.run(at(5))
        night.events += night.core.cancel_power(night.now)
    else:
        night.run(at(12, 5))
        assert len(night.times("power_request")) == 1
    night.core.request_settings(replace(fast, report_time="01:30", morning_time="09:00", ai_cap_time="09:00"), night.now)
    night.run(MORNING + timedelta(minutes=59))
    assert len(night.times("power_request")) == (1 if used == "tried" else 0)
    assert night.core.power_cancelled == (used == "cancelled")


@pytest.mark.parametrize("used", ["cancelled", "tried"])
def test_night_prolonged_in_the_morning_does_not_give_a_second_attempt(used):
    """Ночью сохранили утро в 10:00. В 08:00 оно вступает, блокировка остаётся: это та же ночь, и отмена в ней действует."""
    night = Night()
    night.core.request_settings(replace(SHUTDOWN, morning_time="10:00", ai_cap_time="10:00"), night.now)
    night.run(at(5))
    if used == "cancelled":
        night.events += night.core.cancel_power(night.now)
    night.run(MORNING + timedelta(minutes=1))
    assert night.core.lock_visible and night.core.s.morning_time == "10:00"
    night.last_input = night.now
    night.run(MORNING + timedelta(minutes=119))
    assert len(night.times("power_request")) == (1 if used == "tried" else 0)
    assert night.core.power_cancelled == (used == "cancelled")
    night.pass_asleep(int((at(24 * 60 - 1) - night.now).total_seconds()))
    night.run(at(24 * 60 + 11))
    assert night.times("power_request")[-1] == at(24 * 60 + 10)  # следующая ночь обычная


def test_both_ends_of_the_night_moved_at_once_keep_the_cancel():
    """Сначала отодвинули утро, потом начало ночи — уже за прежнее утро. Ночь всё та же."""
    longer = replace(SHUTDOWN, apply_changes_now=True, morning_time="10:00", ai_cap_time="10:00")
    night = Night(replace(SHUTDOWN, apply_changes_now=True))
    night.run(at(5))
    night.events += night.core.cancel_power(night.now)
    night.core.request_settings(longer, night.now)
    night.run(MORNING + timedelta(minutes=30))
    night.core.request_settings(replace(longer, report_time="08:10", reminder_time="08:15", night_time="08:20"), night.now)
    night.run(MORNING + timedelta(minutes=60))
    assert night.core.lock_visible and night.core.power_cancelled and night.times("power_request") == []


def test_clock_round_trip_does_not_give_a_second_attempt():
    night = Night()
    night.run(at(12, 5))
    night.move_clock(7 * 3600)
    night.run(night.now + timedelta(seconds=5))
    assert not night.core.lock_visible
    night.move_clock(-7 * 3600)
    night.run(at(40))
    assert len(night.times("power_request")) == 1


# После запроса

def test_blocked_shutdown_brings_the_lock_back_and_then_only_sleeps():
    night = Night()
    night.run(at(10))
    assert night.core.power_running == "shutdown"
    assert night.core.heartbeat_state() == "power"
    night.run(at(11))
    assert not night.core.lock_visible  # программы спрашивают про несохранённую работу: до них надо дотянуться
    night.run(at(40))
    assert [(e.at, e.payload) for e in night.events if e.kind == "power_failed"] == [
        (at(12), {"action": "shutdown", "reason": "blocked", "code": 0})
    ]
    assert night.screen[1:] == [(LOCK, True), (at(10, 1), False), (at(12), True)]
    assert night.core.power_error == ("shutdown", "blocked", 0)
    assert night.core.power_running == "" and night.core.heartbeat_state() == "night"
    assert night.times("power_request") == [at(10)]
    assert night.sleeps == [at(22)]


def test_lock_stays_on_screen_while_windows_hibernates():
    night = Night(HIBERNATE)
    night.run(at(11))
    assert night.core.power_running == "hibernate" and night.core.lock_visible
    assert night.core.power_left(night.now) is None
    night.run(at(23))
    assert night.times("power_failed") == [at(12)]
    assert night.sleeps == [at(22)]


@pytest.mark.parametrize("minutes", [0.5, 60])  # короткую паузу ядро само пробуждением не считает
def test_after_hibernation_there_is_only_plain_sleep(minutes):
    night = Night(HIBERNATE)
    night.run(at(10))
    night.pass_asleep(int(minutes * 60))
    night.events += night.core.power_done(night.now)
    night.tick()
    assert [(e.at, e.payload) for e in night.events if e.kind == "power_done"] == [(at(10 + minutes), {"action": "hibernate"})]
    assert night.core.power_running == "" and night.core.lock_visible and night.core.power_error is None
    night.run(at(200))
    assert night.sleeps == [at(20 + minutes)]
    assert night.times("power_request") == [at(10)] and night.times("power_failed") == []


def test_refused_call_starts_the_delay_again():
    night = Night()
    night.run(at(10))
    night.events += night.core.power_failed(night.now, "shutdown", "error", 1300)
    night.run(at(25))
    assert night.core.power_error == ("shutdown", "error", 1300)
    assert night.screen[1:] == [(LOCK, True)]  # Windows отказала сразу: экран не открывался
    assert night.sleeps == [at(20)] and night.times("power_request") == [at(10)]


def test_refused_sleep_is_written_once_and_keeps_the_rhythm():
    """Отказ сна не должен менять, когда сон попросят снова: только после ввода и через те же десять минут."""
    plain, refused = Night(SLEEP), Night(SLEEP)
    for night in (plain, refused):
        night.run(at(10))
        if night is refused:
            night.events += night.core.power_failed(night.now, "sleep", "error", 5)
        night.run(at(40))
        night.last_input = night.now
        night.run(at(51))
        if night is refused:
            assert night.core.power_failed(night.now, "sleep", "error", 5) == []
        night.run(at(90))
    assert plain.sleeps == refused.sleeps
    assert len(plain.sleeps) == 2
    assert refused.times("power_failed") == [at(10)]
    assert refused.core.power_error == ("sleep", "error", 5)


def test_refused_stay_awake_is_written_once_per_night():
    night = Night(AWAKE)
    night.run(at(1))
    first = night.core.power_failed(night.now, "awake", "error", 8)
    assert [e.payload for e in first] == [{"action": "awake", "reason": "error", "code": 8}]
    assert night.core.power_failed(night.now, "awake", "error", 8) == []
    night.pass_asleep(24 * 3600)
    night.run(at(24 * 60 + 5))
    assert night.core.power_error is None  # новая ночь: прежняя ошибка уже не про неё
    assert len(night.core.power_failed(night.now, "awake", "error", 8)) == 1


def test_failure_found_after_a_restart():
    night = Night(start=at(120))
    night.core.restore_night(at(-15), 0, 0, None)
    night.core.restore_power("tried")
    night.events += night.core.power_failed(night.now, "shutdown", "same_boot")
    night.run(at(131))
    assert night.core.power_error == ("shutdown", "same_boot", 0)  # до утра видно на блокировке
    assert night.times("power_request") == [] and len(night.sleeps) == 1

    day = Night(start=datetime(2026, 10, 25, 23, 0))
    day.events += day.core.power_failed(day.now, "hibernate", "no_resume")
    day.pass_asleep(3 * 3600 - 10)
    day.run(at(10))
    assert day.core.power_error is None  # узнали днём: это не про следующую ночь
    assert day.times("power_request") == [at(10)]


def test_nothing_is_written_without_an_action():
    core = Core(SHUTDOWN, LOCK)
    core.tick(LOCK, 0.0, 1000, 1e9)
    assert core.power_started(LOCK) == [] and core.power_done(LOCK) == []
    assert core.night_action == "shutdown"  # попытка не истрачена


def due(settings: Settings) -> Core:
    """02:10, пора спать или выключаться, но шаг опроса сорвался и действие не забрали."""
    core = Core(settings, LOCK)
    for second in range(601):
        core.tick(at(0, second), second + 100.0, second * 1000, 1e9 + second)
    assert core.power_ready == "shutdown" or core.sleep_due
    return core


def test_sleep_that_was_not_taken_waits_for_the_obstacle_and_comes_back():
    core = due(Settings(allowed_programs=("Zoom.exe",)))
    core.tick(at(10, 1), 701.0, 601_000, 1e9 + 601, use_known=False)
    assert not core.take_sleep()
    core.tick(at(10, 2), 702.0, 602_000, 1e9 + 602)
    assert core.take_sleep()


@pytest.mark.parametrize("settings", [SLEEP, SHUTDOWN])
def test_action_that_was_not_taken_does_not_outlive_input_or_the_lock(settings):
    for idle, program in ((2.0, ""), (705.0, "Zoom.exe")):  # человек уже вернулся; экран снят из-за программы
        core = due(settings)
        core.tick(at(10, 5), idle, 605_000, 1e9 + 605, program=program)
        assert core.power_ready == "" and not core.take_sleep()


def test_new_night_after_a_zone_change_starts_clean():
    night = Night()
    night.run(at(12, 5))
    night.core.zone_changed()
    assert night.core.night_action == "shutdown" and night.core.power_error is None


# Журнал

def test_stopping_during_a_shutdown_is_not_a_bypass():
    assert bypass_event(LOCK, "power", False) is None
    assert bypass_event(LOCK, "power", False, rebooted=True) is None


def test_memory_journal_is_not_durable(tmp_path):
    assert Storage(tmp_path / "journal.sqlite3").durable
    assert not Storage(Path(":memory:")).durable


# Случайные ночи

RISKY = ("hibernate", "shutdown")


class Life:
    """Случайные три ночи. Что должно быть на экране и что можно, считается только по входным данным, а не по полям ядра."""

    def __init__(self, seed: int) -> None:
        self.rnd = random.Random(seed)
        self.calmness = self.rnd.choice((0.2, 1.0, 3.0))  # во сколько раз чаще или реже что-то происходит
        self.wait_min = self.rnd.choice((0, 1, 5))
        self.report = "01:45"
        self.action = self.rnd.choice(("sleep", "hibernate", "shutdown", "shutdown", "awake"))
        self.acked = self.rnd.random() < 0.9
        self.programs: tuple[str, ...] = self.rnd.choice(((), ("Zoom.exe",)))
        self.delay = self.rnd.choice((1, 3, 10))
        self.saved = None  # (программы, действие, согласие, срок)
        self.now = datetime(2026, 10, 26, 1, 0)
        self.wall, self.mono = 1e9, 100.0  # mono — настоящие секунды, вместе со сном
        self.on = {"program": False, "call": False, "mic": False, "unknown": False, "ai": False}
        self.last_input = self.last_trouble = self.patience = self.mono
        self.hold = 0.0
        self.running, self.running_left = "", 0.0
        self.wait: datetime | None = None
        self.open: tuple[datetime, datetime] | None = None
        self.codes = 0
        self.used = ""
        self.used_night = self.code_night = None
        self.was_visible = False
        self.wake = False
        self.count: Counter = Counter()
        self.core = Core(self.settings(), self.now)

    def settings(self) -> Settings:
        ack = (self.action,) if self.acked and self.action != "sleep" else ()
        return Settings(
            apply_changes_now=True, report_time=self.report, sleep_after_min=self.delay, emergency_wait_min=self.wait_min, unlock_min=5,
            ai_quiet_min=2, emergency_unlocks_per_night=50, allowed_programs=self.programs, night_action=self.action, night_action_ack=ack,
        )

    def clock(self) -> str:
        return self.now.strftime("%H:%M")

    def in_night(self) -> bool:
        return self.report <= self.clock() < "08:00"

    def in_lock(self) -> bool:
        return "02:00" <= self.clock() < "08:00"

    def opened(self) -> bool:
        return self.open is not None and self.open[0] <= self.now < self.open[1]

    def effective(self) -> str:
        if self.action != "sleep" and not self.acked:
            return "sleep"
        return "sleep" if self.action in RISKY and self.used == "tried" else self.action

    def chance(self, per_hour: float) -> bool:
        return self.rnd.random() < per_hour * self.calmness * self.step / 3600

    def advance(self, seconds: float, clock: float = 0.0) -> None:
        self.mono += seconds
        self.wall += seconds + clock
        self.now += timedelta(seconds=seconds + clock)

    def surprises(self) -> None:
        """То, что случается между опросами."""
        self.step = self.rnd.choice((1, 1, 2, 5))
        self.wake = False
        for name, starts, ends in (("program", 1.5, 20), ("call", 1.5, 20), ("mic", 1.5, 20), ("unknown", 1, 30), ("ai", 3, 6)):
            if self.chance(ends if self.on[name] else starts):
                self.on[name] = not self.on[name]
        self.advance(self.step)
        if self.chance(20):
            self.last_input = self.mono
        if self.chance(0.5):
            self.count["wake"] += 1
            self.advance(self.rnd.randint(70, 3000))
            self.wake, self.last_trouble = True, self.mono
        elif self.chance(0.7):
            self.count["clock"] += 1
            self.advance(0, self.rnd.choice((-1, 1)) * self.rnd.randint(180, 5400))
            self.last_trouble = self.mono
            self.patience = self.mono + 5400  # часы назад отодвигают срок действия

    def people(self) -> None:
        """Кнопки, настройки и перезапуск: после опроса, как в главном потоке."""
        core = self.core
        if self.on["ai"] and self.chance(60):
            core.set_ai_request(True, self.now)
        if core.lock_visible and self.chance(1.5) and core.submit(self.now, self.wall, core.emergency_code, None) == "":
            self.count["code"] += 1
            self.codes += 1
            self.wait = self.now + timedelta(minutes=self.wait_min)
        if self.chance(0.4) and core.cancel_power(self.now):
            self.count["cancel"] += 1
            self.used = "cancelled"
        if self.chance(1 if self.in_night() else 4):
            self.save()
        if self.in_night() and self.chance(0.7):
            self.restart()

    def save(self) -> None:
        self.count["save"] += 1
        was_night = self.in_night()
        action, acked, programs = self.action, self.acked, self.programs
        self.report, self.delay = self.rnd.choice(("01:20", "01:30", "01:45")), self.rnd.choice((1, 3, 10))
        self.action = self.rnd.choice(("sleep", "hibernate", "shutdown", "awake"))
        self.acked = self.rnd.random() < 0.9
        self.programs = self.rnd.choice(((), ("Zoom.exe",)))
        self.core.request_settings(self.settings(), self.now)
        self.saved = None
        if was_night or self.in_night():  # программы и действие ждут утра
            morning = self.now.replace(hour=8, minute=0, second=0, microsecond=0)
            self.saved = (self.programs, self.action, self.acked, morning)
            self.action, self.acked, self.programs = action, acked, programs

    def restart(self) -> None:
        """Перезапуск программы: ядро новое, прошлое берётся из журнала, как в runtime._restore_night."""
        self.count["restart"] += 1
        if self.core.ai_mode and self.used != "cancelled":
            self.used = "tried"
        ai_core, self.core = self.core, Core(self.settings(), self.now)
        if ai_core.pending_settings is not None:
            self.core.restore_pending(*ai_core._pending)
        hours, minutes = map(int, self.report.split(":"))
        self.core.restore_night(self.now.replace(hour=hours, minute=minutes, second=0), 0, self.codes, None)
        self.core.wait_until = self.wait
        self.code_night = (self.now.date(), self.report)
        if self.open is not None and (self.open[1] <= self.now or self.wait is not None):
            self.open = None  # кончилась до перезапуска или после неё приняли новый код: часы назад её уже не вернут
        if self.open is not None:
            self.core.restore_unlock(self.open[0], "emergency", self.now)
        if self.used:
            self.core.restore_power(self.used)
        self.hold, self.running, self.running_left, self.was_visible = 0.0, "", 0.0, False

    def expect(self, dt: float) -> bool:
        """Должна ли блокировка быть на экране после этого опроса."""
        if self.saved is not None and self.now >= self.saved[3]:
            self.programs, self.action, self.acked, _ = self.saved
            self.saved = None
        night = self.now.date()
        if self.in_night() and night != self.used_night:
            self.used, self.used_night = "", night
        if self.in_night() and (night, self.report) != self.code_night:  # начало ночи сдвинули настройками «сразу»: принятый код ядро забывает, так было и раньше
            self.code_night, self.wait = (night, self.report), None
        self.hold = 120.0 if self.on["program"] else 0.0 if self.wake else max(0.0, self.hold - dt)
        if self.running:
            self.running_left -= dt
            if self.running_left <= 0:
                self.count["blocked"] += 1
                self.running = ""
        if not self.in_night():
            self.open = None
        elif self.wait is not None and self.now >= self.wait:
            self.open, self.wait = (self.now, self.now + timedelta(minutes=5)), None
        return self.in_lock() and not self.opened() and self.hold == 0 and self.running != "shutdown"

    def poll(self) -> None:
        dt = min(self.step, 5) if not self.wake else 5
        visible = self.expect(dt)
        program = "Zoom.exe" if self.on["program"] else ""
        self.core.tick(
            self.now, self.mono - self.last_input, round(self.mono * 1000), self.wall, in_call=self.on["call"], ai_active=self.on["ai"],
            ai_names=("claude.exe",), program=program, reason="mic", use_known=not self.on["unknown"], mic_busy=self.on["mic"],
        )
        where = f"{self.now} {self.count}"
        assert self.core.lock_visible == visible, where
        assert self.core.power_running == self.running, where
        assert not visible or not self.core.break_visible, where
        self.count["hold"] += self.hold > 0 and self.in_lock()
        blocked = self.on["call"] or self.on["mic"] or self.on["unknown"] or self.core.ai_mode or self.wait is not None
        if blocked or not visible or not self.was_visible:
            self.last_trouble = self.mono
        self.was_visible = visible
        ready, sleep = self.core.power_ready, self.core.take_sleep()
        if ready or sleep:
            assert not (ready and sleep), where
            assert visible and not self.running, where
            assert self.used != "cancelled", where
            assert self.wait is None and not self.core.ai_mode, where
        if sleep:
            self.count["sleep"] += 1
            assert self.effective() == "sleep", where
            assert not (self.on["unknown"] and self.programs), where
        if ready:
            self.request(ready, where)
        quiet = self.mono - max(self.last_trouble, self.last_input, self.patience)
        if visible and quiet > 680 and self.effective() in RISKY and self.used == "":
            raise AssertionError(f"тихо {quiet} с, а действия нет: {where}")

    def request(self, ready: str, where: str) -> None:
        self.count[ready] += 1
        assert ready == self.action and self.acked, where
        assert self.used == "", where  # не больше одной попытки за ночь
        assert self.mono - self.last_trouble >= 60 and self.mono - self.last_input >= 60, where
        assert [e.payload for e in self.core.power_started(self.now)] == [{"action": ready}], where
        self.used, self.running, self.running_left = "tried", ready, 120.0
        outcome = self.rnd.choice(("refused", "accepted", "worked"))
        if outcome == "refused":
            self.core.power_failed(self.now, ready, "error", 5)
            self.running = ""
        elif outcome == "worked":
            self.advance(self.rnd.randint(70, 3000))
            self.last_trouble = self.mono
            if ready == "shutdown":
                if self.in_night():
                    self.restart()
                else:
                    self.core, self.running = Core(self.settings(), self.now), ""
            else:
                assert [e.kind for e in self.core.power_done(self.now)] == ["power_done"], where
                self.running = ""

    def live(self) -> Counter:
        self.step = 1
        self.core.tick(self.now, 0.0, round(self.mono * 1000), self.wall)
        for day in range(3):
            while self.now < datetime(2026, 10, 26 + day, 8, 10):
                self.surprises()
                self.poll()
                self.people()
                if "04:00" <= self.clock() < "07:50":  # дальше ночь такая же: остаток пропускаем, чтобы тест был короче
                    self.pass_asleep(self.now.replace(hour=7, minute=50, second=0))
            self.on = dict.fromkeys(self.on, False)
            self.pass_asleep(datetime(2026, 10, 27 + day, 1, 0))
        return self.count

    def pass_asleep(self, until: datetime) -> None:
        self.advance((until - self.now).total_seconds())
        self.wake, self.step, self.last_trouble = True, 5, self.mono
        self.poll()


@pytest.mark.parametrize("group", range(3))
def test_random_nights(group):
    total: Counter = Counter()
    for seed in range(group * 4, group * 4 + 4):
        try:
            total += Life(seed).live()
        except AssertionError as exc:
            raise AssertionError(f"seed {seed}: {exc}") from exc
    total["risky"] = total["hibernate"] + total["shutdown"]
    for what in ("hold", "wake", "clock", "code", "cancel", "save", "restart", "sleep", "risky"):
        assert total[what] > 0, (what, total)  # ядро, которое ничего не делает, проверку тоже прошло бы
