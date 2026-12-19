"""Монитор, подключённый во время блокировки, получает своё окно при следующем show(). Старые окна, поле ввода
и введённый код не трогаются, а окно отключённого монитора остаётся до hide()."""

import tkinter as tk

import pytest

from app import winapi
from app.ui_lock import LockScreen

FIRST = (0, 0, 200, 150)  # маленькие прямоугольники: полноэкранная блокировка в тестах не нужна
SECOND = (200, 0, 200, 150)
NIGHT_KEYS = ("title", "now", "flash_label", "flash_code", "flash_timer", "key_button", "code_label", "code", "code_timer", "hint", "button", "wait", "banner")


def night_view():
    """Все ключи, которые читает _update_night. Код задан, поэтому поле ввода показано."""
    view = dict.fromkeys(NIGHT_KEYS, "")
    view.update(title="Блокировка", code="ab12", code_label="Код")
    return view


def break_view():
    """Все ключи, которые читает _update_break."""
    return {"title": "Перерыв", "countdown": "14:59", "water_enabled": False, "water_text": "Пью воду", "snooze": "", "banner": ""}


@pytest.fixture
def monitors(monkeypatch):
    """Прямоугольники, которые видит LockScreen. Тест меняет список, как будто монитор подключили или отключили."""
    current = [FIRST]
    monkeypatch.setattr(winapi, "monitor_rects", lambda: list(current))
    monkeypatch.setattr(winapi, "foreground", lambda hwnd: None)  # тесты не забирают фокус у других окон
    monkeypatch.setattr(tk.Toplevel, "focus_force", lambda self: None, raising=False)
    monkeypatch.setattr(tk.Entry, "focus_force", lambda self: None, raising=False)
    return current


@pytest.fixture
def screen(root, monitors):
    lock = LockScreen(root, on_water=lambda: None, on_snooze=lambda: None, on_code=lambda text: "")
    yield lock
    lock.hide()  # снимает таймер и окна, даже если проверка упала


@pytest.mark.parametrize("mode, view", [("break", break_view), ("night", night_view)])
def test_monitor_connected_during_lock_gets_its_own_window(screen, monitors, mode, view):
    screen.show(mode, view())
    old_win = screen._wins[0][0]
    monitors.append(SECOND)
    screen.show(mode, view())
    assert len(screen._wins) == 2
    assert screen._wins[0][0] is old_win
    new_win, new_widgets = screen._wins[1]
    assert new_win.overrideredirect()
    assert new_win.tk.getboolean(new_win.attributes("-topmost"))
    assert new_win.wm_geometry().endswith("+200+0")  # место нового монитора; размер Tk покажет только после показа окна
    assert new_widgets["title"].cget("text") == view()["title"]  # новое окно сразу получает текущий вид


def test_night_lock_keeps_entry_and_typed_code(screen, monitors):
    screen.show("night", night_view())
    entry = screen._entry
    entry.insert(0, "abc")
    monitors.append(SECOND)
    screen.show("night", night_view())
    assert len(screen._wins) == 2
    assert screen._entry is entry
    assert entry.get() == "abc"


def test_repeated_show_with_the_same_monitors_adds_nothing(screen, monitors):
    screen.show("night", night_view())
    monitors.append(SECOND)
    screen.show("night", night_view())
    for _ in range(3):  # show() вызывается каждую секунду, пока блокировка на экране
        screen.show("night", night_view())
    assert len(screen._wins) == 2


def test_disconnected_monitor_keeps_its_window_until_hide(screen, monitors):
    monitors.append(SECOND)
    screen.show("night", night_view())
    monitors.remove(SECOND)
    screen.show("night", night_view())
    assert len(screen._wins) == 2


def test_empty_monitor_list_adds_nothing(screen, monitors):
    screen.show("break", break_view())
    monitors.clear()
    screen.show("break", break_view())
    assert len(screen._wins) == 1


def test_after_hide_each_current_monitor_gets_one_window(screen, monitors):
    monitors.append(SECOND)
    screen.show("night", night_view())
    screen.hide()
    screen.show("night", night_view())
    assert len(screen._wins) == 2
