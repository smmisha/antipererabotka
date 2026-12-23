"""Сон во время ночной блокировки: без обычного сна гибернацию не включаем, гасим экран и повторяем, если его снова включили."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import winapi
from app.config import Settings
from app.core import Core
from app.runtime import Runtime

LOCK = datetime(2026, 10, 26, 2, 0)
OWN_HWND = 0x1234


class Power:
    """Подмена powrprof: какой сон есть у компьютера и что вызвали."""

    def __init__(self, allowed: int, answer: int = 1) -> None:
        self.allowed, self.answer, self.calls = allowed, answer, []

    def IsPwrSuspendAllowed(self) -> int:
        return self.allowed

    def SetSuspendState(self, *args) -> int:
        self.calls.append(args)
        return self.answer


class User:
    """Подмена user32: любой другой вызов, в том числе рассылка всем окнам, упадёт с AttributeError."""

    def __init__(self) -> None:
        self.calls = []

    def DefWindowProcW(self, *args) -> int:
        self.calls.append(args)
        return 0


@pytest.mark.parametrize(
    ("allowed", "answer", "power_calls", "screen_off", "payload", "accepted"),
    [
        (0, 1, [], True, {"method": "monitor_off", "ok": False}, True),  # Modern Standby: гибернацию не просим, погашенный экран — не отказ
        (1, 1, [(0, 0, 0)], False, {"method": "suspend", "ok": True}, True),
        (1, 0, [(0, 0, 0)], True, {"method": "monitor_off", "ok": False}, False),
    ],
)
def test_sleep_method(tmp_path, monkeypatch, allowed, answer, power_calls, screen_off, payload, accepted):
    power, user = Power(allowed, answer), User()
    monkeypatch.setattr(winapi, "powrprof", power)
    monkeypatch.setattr(winapi, "user32", user)
    rt = Runtime.__new__(Runtime)
    rt.root = SimpleNamespace(winfo_id=lambda: OWN_HWND)
    logged = []
    rt.storage = SimpleNamespace(log=logged.extend)
    assert rt._sleep(LOCK) is accepted
    assert power.calls == power_calls
    assert user.calls == ([(OWN_HWND, 0x0112, 0xF170, 2)] if screen_off else [])
    assert [(e.kind, e.payload) for e in logged] == [("sleep", payload)]


class Night:
    """Ночь с блокировкой в 02:00, опрос раз в секунду без пауз. last_input — время последнего ввода."""

    def __init__(self) -> None:
        self.core = Core(Settings(), LOCK - timedelta(seconds=5))
        self.now = LOCK - timedelta(seconds=5)
        self.last_input = self.now
        self.sleeps = []
        self.zone = timedelta(0)  # на сколько сдвинули часовой пояс: местное время прыгает, UTC идёт ровно

    def run(self, until: datetime) -> None:
        while self.now < until:
            self.now += timedelta(seconds=1)
            s = (self.now - self.zone).timestamp()
            self.core.tick(self.now, (self.now - self.last_input).total_seconds(), int(s * 1000), s)
            if self.core.take_sleep():
                self.sleeps.append(self.now)


def at(minute: int, second: int = 0) -> datetime:
    return LOCK + timedelta(minutes=minute, seconds=second)


def test_no_input_after_sleep_asks_for_sleep_only_once():
    night = Night()
    night.run(at(60))
    assert night.sleeps == [at(10)]


def test_input_after_sleep_asks_again_after_the_same_delay():
    night = Night()
    night.run(at(10, 20))
    night.last_input = at(10, 20)  # экран включили через 20 секунд: паузы в опросе не было
    night.run(at(60))
    assert night.sleeps[0] == at(10)
    assert len(night.sleeps) == 2
    assert at(20, 20) <= night.sleeps[1] <= at(20, 22)


@pytest.mark.parametrize("before_s", [0, 1])
def test_input_just_before_sleep_does_not_repeat_it(before_s):
    night = Night()
    night.run(at(10) - timedelta(seconds=1))
    night.last_input = at(10) - timedelta(seconds=before_s)
    night.run(at(60))
    assert night.sleeps == [at(10)]


def test_input_after_ai_mode_sleep_asks_again():
    night = Night()
    night.run(at(1))
    night.core._ai_mode = True
    night.core._end_ai_mode(night.now, "quiet", [])
    night.run(at(2))
    night.last_input = at(2)
    night.run(at(30))
    assert len(night.sleeps) == 2
    assert at(12) <= night.sleeps[1] <= at(12, 2)


@pytest.mark.parametrize("hours", [1, -1])
def test_zone_change_after_sleep_is_not_input_and_does_not_hide_it(hours):
    night = Night()
    night.run(at(80))
    shift = timedelta(hours=hours)
    night.zone = shift
    night.now += shift
    night.last_input += shift  # простой в секундах от смены пояса не меняется
    night.run(at(100) + shift)
    assert night.sleeps == [at(10)]
    night.last_input = night.now
    night.run(at(115) + shift)
    assert len(night.sleeps) == 2
    assert at(110) + shift <= night.sleeps[1] <= at(110, 2) + shift


def test_new_lock_after_unlock_sleeps_again_without_new_input():
    night = Night()
    night.run(at(11))
    night.core._begin_unlock(night.now, "emergency", 5)
    night.run(at(40))
    assert len(night.sleeps) == 2
    assert at(26) <= night.sleeps[1] <= at(26, 2)


def test_windows_functions_have_one_byte_answers():
    assert winapi.powrprof.IsPwrSuspendAllowed() in (0, 1)
    assert winapi.powrprof.SetSuspendState.restype is winapi.wintypes.BOOLEAN
