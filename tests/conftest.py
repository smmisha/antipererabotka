import time
import tkinter as tk

import pytest

from app import icons, programs, winapi


class PowerGuard:
    """Стоит на месте функции Windows, которая усыпляет или выключает компьютер. pytest.fail — не Exception: приложение его не проглотит."""

    def __init__(self, dll, name: str, forbidden=lambda *args: True) -> None:
        self._real, self._name, self._forbidden = getattr(dll, name), name, forbidden
        self.restype, self.argtypes = self._real.restype, self._real.argtypes
        setattr(dll, name, self)

    def __call__(self, *args):
        if self._forbidden(*args):
            pytest.fail(f"тест дошёл до настоящего вызова {self._name}{args}")
        return self._real(*args)


# Ставим при загрузке, а не фикстурой: отмена monkeypatch и запоздавший поток вернутся к запрету, а не к настоящей функции.
PowerGuard(winapi.powrprof, "SetSuspendState")
PowerGuard(winapi.advapi32, "InitiateShutdownW")
PowerGuard(winapi.user32, "DefWindowProcW", lambda hwnd, msg, wparam, lparam: msg == winapi.WM_SYSCOMMAND and wparam & 0xFFF0 == winapi.SC_MONITORPOWER)


@pytest.fixture(autouse=True)
def quiet_programs(monkeypatch):
    """Звонок или музыка на компьютере разработчика не должны менять итог теста: звука нет, окна впереди нет."""
    monkeypatch.setattr(programs, "read_audio", lambda: programs.AudioSample(frozenset(), frozenset(), time.monotonic()))
    monkeypatch.setattr(programs, "front_name", lambda: "")
    monkeypatch.setattr(programs, "running", lambda: [])
    monkeypatch.setattr(icons, "load", lambda names, px: {})  # настоящие значки читает только tests/test_icons.py


@pytest.fixture(autouse=True)
def no_leftover_widgets():
    """Виджеты теста не переживают его: пока жив хоть один, Tk держит его шрифты в прежнем масштабе, и замеры следующих тестов неверны."""
    yield
    if tk._default_root is not None:
        for child in tk._default_root.winfo_children():
            child.destroy()


@pytest.fixture
def unfocused(monkeypatch):
    """Окно настроек в тестах не забирает фокус: иначе Esc, нажатый в чужом окне, закрывает его посреди теста.
    На Windows deiconify делает окно активным, а новому окну он и не нужен: оно появляется само."""
    monkeypatch.setattr(winapi, "foreground", lambda hwnd: None)
    monkeypatch.setattr(tk.Toplevel, "focus_force", lambda self: None, raising=False)
    monkeypatch.setattr(tk.Toplevel, "deiconify", lambda self: None, raising=False)


@pytest.fixture(scope="session")
def root():
    """Один Tk на весь прогон: каждый новый Tk заново читает файлы Tcl, а на Windows это иногда срывается."""
    winapi.set_dpi_aware()  # как в приложении: масштаб Windows доходит до Tk
    tk_root = tk.Tk()
    tk_root.withdraw()
    yield tk_root
    tk_root.destroy()
