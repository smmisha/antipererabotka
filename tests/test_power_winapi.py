"""Гибернация, выключение, привилегия и запрет сна. Все вызовы Windows подменены: настоящих команд питания тесты не отдают."""

import ctypes
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import winapi


class Windows:
    """Подмена advapi32, kernel32 и powrprof разом. fail — на каком шаге отказать, code — с каким кодом."""

    def __init__(self, fail: str = "", code: int = 0, hibernate: int = 1, shutdown: int = 0) -> None:
        self.fail, self.code, self.hibernate_allowed, self.shutdown = fail, code, hibernate, shutdown
        self.calls = []

    def _answer(self, name: str) -> int:
        self.calls.append(name)
        if name == self.fail and self.code:  # как в Windows: без кода остаётся прежний, приложение само обнуляет его до вызова
            ctypes.set_last_error(self.code)
        return 0 if name == self.fail else 1

    def GetCurrentProcess(self):
        return -1

    def OpenProcessToken(self, process, access, token):
        assert access == 0x28  # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY
        token._obj.value = 77
        return self._answer("open")

    def LookupPrivilegeValueW(self, system, name, luid):
        assert (system, name) == (None, "SeShutdownPrivilege")
        luid._obj.LowPart = 19
        return self._answer("lookup")

    def AdjustTokenPrivileges(self, token, disable_all, state, size, previous, needed):
        new = state._obj
        assert (token.value, disable_all, new.PrivilegeCount, new.Luid.LowPart, new.Attributes) == (77, False, 1, 19, 2)
        self._answer("adjust")
        if self.fail == "missing":
            ctypes.set_last_error(1300)
        return 0 if self.fail == "adjust" else 1

    def CloseHandle(self, handle):
        self.calls.append(("close", handle.value))
        ctypes.set_last_error(6)  # чужой код после закрытия не должен попасть в ответ
        return 1

    def SetProcessShutdownParameters(self, level, flags):
        self.calls.append(("order", level, flags))
        return 0 if self.fail == "order" else 1

    def InitiateShutdownW(self, *args):
        self.calls.append(("shutdown", *args))
        return self.shutdown

    def IsPwrHibernateAllowed(self):
        return self.hibernate_allowed

    def IsPwrSuspendAllowed(self):
        return 1

    def SetSuspendState(self, *args):
        self.calls.append(("suspend", *args))
        if self.fail == "suspend" and self.code:
            ctypes.set_last_error(self.code)
        return 0 if self.fail == "suspend" else 1


@pytest.fixture
def windows(monkeypatch):
    def install(**kwargs) -> Windows:
        fake = Windows(**kwargs)
        for dll in ("advapi32", "kernel32", "powrprof"):
            monkeypatch.setattr(winapi, dll, fake)
        return fake

    return install


PRIVILEGE = ["open", "lookup", "adjust", ("close", 77)]


def test_hibernate_enables_the_privilege_first(windows):
    fake = windows()
    ctypes.set_last_error(5)  # старый код ошибки не должен испортить ответ
    assert winapi.hibernate() == 0
    assert fake.calls == [*PRIVILEGE, ("suspend", 1, 0, 0)]


def test_shut_down_never_forces_programs(windows):
    fake = windows()
    ctypes.set_last_error(5)
    assert winapi.shut_down() == 0
    assert fake.calls == [*PRIVILEGE, ("order", 0x100, 0), ("shutdown", None, None, 0, 0x8, 0x80000000)]
    assert not fake.calls[-1][4] & 0x3  # SHUTDOWN_FORCE_OTHERS | SHUTDOWN_FORCE_SELF


@pytest.mark.parametrize("action", [winapi.hibernate, winapi.shut_down])
@pytest.mark.parametrize(
    ("fail", "code", "expected"),
    [("open", 5, 5), ("lookup", 1313, 1313), ("adjust", 6, 6), ("missing", 0, 1300), ("open", 0, 31), ("adjust", 0, 31)],
)
def test_without_the_privilege_windows_is_not_asked(windows, action, fail, code, expected):
    fake = windows(fail=fail, code=code)
    ctypes.set_last_error(122)  # старый код не выдаём за причину отказа
    assert action() == expected
    assert not [call for call in fake.calls if call[0] in ("suspend", "shutdown", "order")]
    assert (("close", 77) in fake.calls) == (fail != "open")  # полученный дескриптор закрыт


@pytest.mark.parametrize(("code", "expected"), [(5, 5), (0, 31)])
def test_refused_hibernation_is_never_reported_as_accepted(windows, code, expected):
    windows(fail="suspend", code=code)
    assert winapi.hibernate() == expected


def test_hibernation_turned_off_in_windows_is_not_requested(windows):
    fake = windows(hibernate=0)
    assert winapi.hibernate_allowed() is False
    assert winapi.hibernate() == 50
    assert fake.calls == []


def test_shutdown_code_comes_from_windows(windows):
    windows(shutdown=1191)  # ERROR_SHUTDOWN_USERS_LOGGED_ON
    assert winapi.shut_down() == 1191


def test_refused_closing_order_does_not_stop_the_shutdown(windows):
    fake = windows(fail="order")
    assert winapi.shut_down() == 0
    assert fake.calls[-1][0] == "shutdown"


def test_refused_sleep_leaves_its_code(windows):
    windows(fail="suspend", code=5)
    assert winapi.suspend() is False
    assert ctypes.get_last_error() == 5
    windows(fail="suspend", code=0)
    ctypes.set_last_error(1300)
    assert winapi.suspend() is False
    assert ctypes.get_last_error() == 0  # старый код не выдаём за причину отказа


def test_power_abilities_are_read_from_windows():
    assert winapi.sleep_supported() is bool(winapi.powrprof.IsPwrSuspendAllowed())
    assert winapi.hibernate_allowed() is bool(winapi.powrprof.IsPwrHibernateAllowed())
    assert winapi.powrprof.IsPwrHibernateAllowed.restype is winapi.wintypes.BOOLEAN


class Execution:
    def __init__(self, *answers: int) -> None:
        self.answers, self.calls = list(answers), []

    def SetThreadExecutionState(self, flags: int) -> int:
        self.calls.append(flags)
        return self.answers.pop(0)


def test_keep_awake_retries_after_a_refusal(monkeypatch):
    monkeypatch.setattr(winapi, "_awake", False)
    fake = Execution(0, 0x80000000, 0, 0x80000001)
    monkeypatch.setattr(winapi, "kernel32", fake)
    assert winapi.keep_awake(False) is True  # нечего менять
    assert fake.calls == []
    assert winapi.keep_awake(True) is False
    assert winapi.keep_awake(True) is True
    assert winapi.keep_awake(True) is True  # уже включено, Windows не трогаем
    assert fake.calls == [0x80000001, 0x80000001]
    assert winapi.keep_awake(False) is False
    assert winapi.keep_awake(False) is True
    assert fake.calls[2:] == [0x80000000, 0x80000000]


def test_processes_match_this_process():
    table = winapi.processes()
    me = table[os.getpid()]
    assert me.name.lower() == winapi.process_name(os.getpid()).lower()
    assert me.name.lower().startswith("python")
    assert me.parent == os.getppid()
    assert table[winapi._SYSTEM_PID].created == winapi.boot_marker()


def test_process_name_is_empty_when_windows_refuses():
    assert winapi.process_name(winapi._SYSTEM_PID) == ""
    assert winapi.process_name(0) == ""


@pytest.mark.parametrize(
    ("dll", "name", "args"),
    [
        ("powrprof", "SetSuspendState", (1, 0, 0)),
        ("advapi32", "InitiateShutdownW", (None, None, 0, 8, 0)),
        ("user32", "DefWindowProcW", (0, 0x0112, 0xF170, 2)),
    ],
)
def test_real_power_calls_are_forbidden_in_tests(dll, name, args):
    guard = getattr(getattr(winapi, dll), name)
    assert type(guard).__name__ == "PowerGuard"  # иначе следующая строка была бы настоящей командой
    with pytest.raises(pytest.fail.Exception):
        try:
            guard(*args)
        except Exception:  # так ошибки ловит приложение: запрет должен пройти насквозь
            pass


@pytest.mark.parametrize(("preset", "seen"), [(None, "1"), ("4", "4")])
def test_openblas_threads_are_limited_before_opencv_loads(tmp_path, preset, seen):
    """Подставной cv2 печатает, что было в окружении в момент его загрузки."""
    (tmp_path / "cv2.py").write_text(
        "import os\nprint(os.environ.get('OPENBLAS_NUM_THREADS'))\nraise ImportError\n", encoding="utf-8"
    )
    env = {key: value for key, value in os.environ.items() if key != "OPENBLAS_NUM_THREADS"}
    if preset is not None:
        env["OPENBLAS_NUM_THREADS"] = preset
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(Path(winapi.__file__).parents[1])])
    done = subprocess.run(
        [sys.executable, "-c", "import app.presence"], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30
    )
    assert (done.returncode, done.stdout.strip()) == (0, seen), done.stderr
