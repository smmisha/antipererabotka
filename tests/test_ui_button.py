"""Сглаженные углы кнопок (app/ui_button.py): на углах точки цвета фона, кнопка остаётся tk.Button, её команда и состояния работают как раньше."""

import tkinter as tk

import pytest

from app.ui_button import round_corners
from app.ui_lock import _button as lock_button
from app.ui_report import _action
from app.ui_settings import _button as settings_button, _choice


def dots(widget):
    """Точки на углах: (x, y, ширина, высота) относительно кнопки."""
    return sorted((d.winfo_rootx() - widget.winfo_rootx(), d.winfo_rooty() - widget.winfo_rooty(), d.winfo_width(), d.winfo_height()) for d in widget.winfo_children())


def corners(widget, px):
    right, bottom = widget.winfo_width() - px, widget.winfo_height() - px
    return sorted((x, y, px, px) for x in (0, right) for y in (0, bottom))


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


def test_corners_have_the_background_colour(window):
    button = window(lambda parent: round_corners(tk.Button(parent, text="Проверить код", padx=30, pady=10)))
    assert dots(button) == corners(button, 1)
    assert {str(dot.cget("bg")) for dot in button.winfo_children()} == {str(button.master.cget("bg"))}


def test_corner_radius_grows_with_the_windows_scale(window):
    button = window(lambda parent: round_corners(tk.Button(parent, text="ok")), dpi=192)
    assert dots(button) == corners(button, 2)


def test_corners_follow_the_size_after_a_text_change(window):
    button = window(lambda parent: round_corners(tk.Button(parent, text="Понятно")))
    button.config(text="Проверить код, очень длинная подпись для проверки размера")
    button.update()
    assert dots(button) == corners(button, 1)


def test_radiobutton_chip_is_rounded_too(window):
    var = tk.StringVar(value="ru")
    chip = window(lambda parent: round_corners(tk.Radiobutton(parent, text="Русский", variable=var, value="ru", indicatoron=False)))
    assert dots(chip) == corners(chip, 1)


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
            assert dots(widget) == corners(widget, dots(widget)[0][2]), widget
    finally:
        win.destroy()
