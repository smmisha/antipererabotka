"""Скруглённые углы кнопок (app/ui_button.py): область окна обрезает углы, кнопка остаётся tk.Button, её команда и состояния работают как раньше."""

import ctypes
import tkinter as tk
from contextlib import contextmanager
from ctypes import wintypes

import pytest

from app.ui_button import round_corners
from app.ui_lock import _button as lock_button
from app.ui_report import _action
from app.ui_settings import _button as settings_button, _choice

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
HRGN = ctypes.c_void_p
gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
gdi32.CreateRectRgn.restype = HRGN
gdi32.DeleteObject.argtypes = [HRGN]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.PtInRegion.argtypes = [HRGN, ctypes.c_int, ctypes.c_int]
gdi32.PtInRegion.restype = wintypes.BOOL
gdi32.GetRgnBox.argtypes = [HRGN, ctypes.POINTER(wintypes.RECT)]
gdi32.GetRgnBox.restype = ctypes.c_int
user32.GetWindowRgn.argtypes = [wintypes.HWND, HRGN]
user32.GetWindowRgn.restype = ctypes.c_int


@contextmanager
def window_region(widget):
    """Область окна виджета (GetWindowRgn). Без области GetWindowRgn вернёт ERROR, тест тогда упадёт."""
    region = gdi32.CreateRectRgn(0, 0, 0, 0)
    try:
        assert user32.GetWindowRgn(widget.winfo_id(), region) == 3  # COMPLEXREGION: скруглённый прямоугольник
        yield region
    finally:
        gdi32.DeleteObject(region)


def inside(widget, x, y):
    with window_region(widget) as region:
        return bool(gdi32.PtInRegion(region, x, y))


def region_size(widget):
    with window_region(widget) as region:
        box = wintypes.RECT()
        gdi32.GetRgnBox(region, ctypes.byref(box))
        return box.right - box.left, box.bottom - box.top


@pytest.fixture
def window(root):
    """Окно с виджетом, созданным фабрикой. Масштаб Tk меняется только на время теста."""
    old_scaling = root.tk.call("tk", "scaling")
    made = []

    def make(factory, dpi=96):
        root.tk.call("tk", "scaling", dpi / 72)  # 96 DPI — 100 %, 192 DPI — 200 %
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.geometry("+100+100")
        made.append(win)
        widget = factory(win)
        widget.pack(padx=20, pady=20)
        win.update()
        return widget

    yield make
    for win in made:
        win.destroy()
    root.tk.call("tk", "scaling", old_scaling)


def test_corners_are_cut_and_the_edges_stay_whole(window):
    button = window(lambda parent: round_corners(tk.Button(parent, text="Проверить код", padx=30, pady=10)))
    w, h = button.winfo_width(), button.winfo_height()
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        assert not inside(button, x, y), (x, y)
    assert inside(button, w // 2, 0)  # верхний край целый
    assert inside(button, w - 1, h // 2)  # правый край: последний столбец в области
    assert inside(button, w // 2, h - 1)  # нижний край: последняя строка в области
    assert region_size(button) == (w, h)


def test_corner_radius_grows_with_the_windows_scale(window):
    """Радиус 1 px: при 100 % пиксель (1, 0) у угла внутри области, при 200 % (радиус 2 px) срезан.
    150 % не берём: там Tk округляет размер экрана в миллиметрах, и радиус 1 px даёт 1 или 2 px в зависимости от ширины экрана."""
    at_100 = window(lambda parent: round_corners(tk.Button(parent, text="ok")), dpi=96)
    assert inside(at_100, 1, 0)
    at_200 = window(lambda parent: round_corners(tk.Button(parent, text="ok")), dpi=192)
    assert not inside(at_200, 1, 0)


def test_region_follows_the_size_after_a_text_change(window):
    button = window(lambda parent: round_corners(tk.Button(parent, text="Понятно")))
    button.config(text="Проверить код, очень длинная подпись для проверки размера")
    button.update()
    assert region_size(button) == (button.winfo_width(), button.winfo_height())


def test_radiobutton_chip_is_rounded_too(window):
    var = tk.StringVar(value="ru")
    chip = window(lambda parent: round_corners(tk.Radiobutton(parent, text="Русский", variable=var, value="ru", indicatoron=False)))
    assert not inside(chip, 0, 0)
    assert inside(chip, chip.winfo_width() // 2, 0)


def test_command_runs_and_disabled_button_stays_silent(window):
    calls = []
    button = window(lambda parent: round_corners(tk.Button(parent, text="ok", command=lambda: calls.append(1))))
    button.invoke()
    button.config(state="disabled")
    button.invoke()
    assert calls == [1]
    assert str(button.cget("state")) == "disabled"


def test_button_class_keeps_its_space_binding(window):
    """Клавиатура: Space у tk.Button задан классом Button (ButtonInvoke); скругление класс не меняет."""
    button = window(lambda parent: round_corners(tk.Button(parent, text="ok")))
    assert "Button" in button.bindtags()
    assert "ButtonInvoke" in button.bind_class("Button", "<space>")


def test_app_button_factories_round_their_buttons(root):
    """Кнопки фабрик приложения скруглены: без round_corners в фабрике этот тест падает."""
    win = tk.Toplevel(root)
    win.overrideredirect(True)
    try:
        frame = tk.Frame(win)
        frame.pack()
        var = tk.StringVar(value="ru")
        widgets = [
            lock_button(frame, lambda: None),
            _action(frame, "ok", lambda: None),
            settings_button(frame, "Сохранить", lambda: None),
            _choice(frame, "Русский", var, "ru"),
        ]
        for widget in widgets:
            widget.pack()
        win.update()
        for widget in widgets:
            assert not inside(widget, 0, 0), widget
    finally:
        win.destroy()
