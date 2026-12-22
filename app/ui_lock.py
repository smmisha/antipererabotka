"""Блокирующие окна: перерыв на воду и ночная блокировка. По одному окну на каждый монитор."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from . import winapi
from .ui_button import round_corners

BG = "#15171c"
FG = "#e9e9ec"
MUTED = "#9aa1ac"
WARN = "#f0b060"
BUTTON = "#2d3440"
BUTTON_ACTIVE = "#3b4555"
ACCENT = "#3a7bd5"  # главное действие и знак: спокойный синий
ACCENT_ACTIVE = "#4d8ae0"
ON_ACCENT = "#ffffff"  # текст на синей кнопке
LINE = "#262b35"  # тонкие разделители между блоками
CODE_BG = "#1e2229"
DARK_BG = "#07080a"  # тёмный вид режима «ИИ»: спокойный экран без яркого света
DARK_CODE_BG = "#101216"
TITLE_FONT = ("Segoe UI", 36, "bold")
TEXT_FONT = ("Segoe UI", 18)
SMALL_FONT = ("Segoe UI", 13)
CODE_FONT = ("Consolas", 24, "bold")


def dark_scrollbar(master: tk.Misc, command: Callable[..., object]) -> ttk.Scrollbar:
    """Полоса прокрутки в цветах окна. Классическая полоса Windows светлая и цвета не принимает, поэтому берём ttk.
    Её цвета рисует только тема clam. Тема общая для Tk, но других ttk-виджетов в приложении нет."""
    style = ttk.Style(master)
    style.theme_use("clam")
    style.configure(
        "Dark.Vertical.TScrollbar",
        troughcolor=BG,
        background=BUTTON,
        bordercolor=BG,
        lightcolor=BUTTON,
        darkcolor=BUTTON,
        arrowcolor=MUTED,
    )
    style.map("Dark.Vertical.TScrollbar", background=[("active", BUTTON_ACTIVE), ("pressed", BUTTON_ACTIVE)])
    return ttk.Scrollbar(master, orient="vertical", style="Dark.Vertical.TScrollbar", command=command)


class LockScreen:
    def __init__(
        self,
        root: tk.Tk,
        *,
        on_water: Callable[[], None],
        on_snooze: Callable[[], None],
        on_code: Callable[[str], str],
        on_test_exit: Callable[[], None] | None = None,
        on_key: Callable[[], str] | None = None,
    ) -> None:
        self.root = root
        self.on_water = on_water
        self.on_snooze = on_snooze
        self.on_code = on_code
        self.on_key = on_key  # «Разблокировать флешкой»: возвращает текст для строки сообщения, '' — открыто
        self.mode: str | None = None
        self._wins: list[tuple[tk.Toplevel, dict]] = []
        self._rects: list[tuple[int, int, int, int]] = []  # прямоугольник монитора для каждого окна из _wins
        self._view: dict = {}
        self._after: str | None = None
        self._entry: tk.Entry | None = None
        self._dark = False
        if on_test_exit is not None:
            root.bind_all("<Control-Shift-F12>", lambda _event: on_test_exit())

    def show(self, mode: str, view: dict) -> None:
        dark = mode == "night" and bool(view.get("ai_view"))  # режим «ИИ» — та же ночная блокировка, другой вид
        if self.mode != mode or self._dark != dark:
            self.hide()
            self.mode = mode
            self._dark = dark
            self._build(mode)
        else:
            for rect in winapi.monitor_rects():  # монитор подключили при показанной блокировке: окно только для него
                if rect not in self._rects:
                    self._add_window(mode, rect)
        self._view = view
        for _win, w in self._wins:
            if mode == "break":
                _update_break(w, view)
            else:
                _update_night(w, view)

    def hide(self) -> None:
        if self._after is not None:
            self.root.after_cancel(self._after)
            self._after = None
        for win, _ in self._wins:
            win.destroy()
        self._wins = []
        self._rects = []
        self._entry = None
        self.mode = None

    def _build(self, mode: str) -> None:
        rects = winapi.monitor_rects() or [(0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())]
        for rect in rects:
            self._add_window(mode, rect)
        self._after = self.root.after(1000, self._keep_front)
        if mode == "night" and self._wins:
            self._entry = self._wins[0][1]["entry"]
            self._entry.focus_force()

    def _add_window(self, mode: str, rect: tuple[int, int, int, int]) -> None:
        """Окно на один монитор. Таймер и фокус здесь не трогаем: их ведут _build и _keep_front."""
        x, y, width, height = rect
        bg = DARK_BG if self._dark else BG
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.configure(bg=bg)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, bg=bg)
        frame.pack(expand=True)
        if mode == "break":
            widgets = self._break_widgets(frame)
        else:
            widgets = self._night_widgets(frame)
        self._wins.append((win, widgets))
        self._rects.append(rect)

    def _keep_front(self) -> None:
        self._after = self.root.after(1000, self._keep_front)
        for win, _ in self._wins:
            win.attributes("-topmost", True)
            win.lift()
        if self._wins:
            win = self._wins[0][0]
            winapi.foreground(int(win.wm_frame(), 16))
            if self.mode == "night" and self._entry is not None and self._entry.winfo_manager():  # поле на экране
                if self.root.focus_get() is not self._entry:
                    self._entry.focus_force()
            else:
                win.focus_force()

    def _break_widgets(self, frame: tk.Frame) -> dict:
        w = {
            "logo": logo(frame, BG, size=56),
            "title": _label(frame, TITLE_FONT, FG),
            "countdown": _label(frame, TEXT_FONT, MUTED),
            "water": _button(frame, self.on_water, primary=True),
            "snooze": _button(frame, self.on_snooze),
            "banner": _label(frame, SMALL_FONT, MUTED),
        }
        for row, name in enumerate(w):
            w[name].grid(row=row, column=0, pady=12)
        return w

    def _night_widgets(self, frame: tk.Frame) -> dict:
        bg = DARK_BG if self._dark else BG
        w = {
            "logo": logo(frame, bg, size=56),
            "title": _label(frame, TEXT_FONT if self._dark else TITLE_FONT, FG, bg),
            "now": _label(frame, TEXT_FONT, MUTED, bg),
            "flash_label": _label(frame, SMALL_FONT, MUTED, bg),
            "flash_code": _label(frame, CODE_FONT, FG, bg),
            "flash_timer": _label(frame, SMALL_FONT, WARN, bg),
            "code_label": _label(frame, SMALL_FONT, MUTED, bg),
            "code": _label(frame, CODE_FONT, FG, bg),
            "code_timer": _label(frame, SMALL_FONT, WARN, bg),
            "hint": _label(frame, SMALL_FONT, MUTED, bg),
            "entry": _entry(frame, DARK_CODE_BG if self._dark else CODE_BG),
            "actions": tk.Frame(frame, bg=bg),  # строка кнопок: «Разблокировать флешкой» (если включено) и «Проверить код»
            "message": _label(frame, SMALL_FONT, WARN, bg),
            "wait": _label(frame, TEXT_FONT, FG, bg),
            "banner": _label(frame, SMALL_FONT, MUTED, bg),
        }
        entry = w["entry"]
        button = _button(w["actions"], lambda: None, primary=True)
        key_button = _button(w["actions"], lambda: None)  # тёмная: главное действие на экране остаётся «Проверить код»
        entry.bind("<FocusIn>", lambda _event, en=entry: setattr(self, "_entry", en))
        button.config(command=lambda: self._submit(entry, w["message"]))
        key_button.config(command=lambda: self._key_click(w["message"]))
        entry.bind("<Return>", lambda _event: self._submit(entry, w["message"]))
        for row, name in enumerate(w):
            w[name].grid(row=row, column=0, pady=10)
        button.grid(row=0, column=1, padx=8)  # в строке кнопок «Проверить код» справа, «Разблокировать флешкой» слева
        key_button.grid(row=0, column=0, padx=8)
        w["button"], w["key_button"] = button, key_button
        return w

    def _submit(self, entry: tk.Entry, message: tk.Label) -> None:
        text = entry.get()
        entry.delete(0, "end")
        message.config(text=self.on_code(text))

    def _key_click(self, message: tk.Label) -> None:
        if self.on_key is not None:
            message.config(text=self.on_key())


def _label(frame: tk.Frame, font: tuple, fg: str, bg: str = BG) -> tk.Label:
    return tk.Label(frame, font=font, fg=fg, bg=bg, wraplength=1100, justify="center")


def logo(frame: tk.Frame, bg: str, size: int = 40) -> tk.Canvas:
    """Знак: часы со стрелками, без символа паузы. Рисуется линиями, файл-картинка не нужен. size — в пикселях при 96 DPI."""
    px = round(size * float(frame.tk.call("tk", "scaling")) * 72 / 96)  # масштаб Windows, как у шрифтов
    canvas = tk.Canvas(frame, width=px, height=px, bg=bg, highlightthickness=0)
    inset = px * 0.06
    hand = max(2, round(px / 12))
    mid = px / 2
    canvas.create_oval(inset, inset, px - inset, px - inset, outline=ACCENT, width=hand)
    canvas.create_line(mid, mid, mid, px * 0.24, fill=ACCENT, width=hand, capstyle="round")
    canvas.create_line(mid, mid, px * 0.70, mid + px * 0.08, fill=ACCENT, width=hand, capstyle="round")
    canvas.create_oval(mid - hand, mid - hand, mid + hand, mid + hand, fill=ACCENT, outline="")
    return canvas


def _button(frame: tk.Frame, command: Callable[[], None], primary: bool = False) -> tk.Button:
    """Основное действие синей кнопкой, остальные — тёмной."""
    bg, active = (ACCENT, ACCENT_ACTIVE) if primary else (BUTTON, BUTTON_ACTIVE)
    fg = ON_ACCENT if primary else FG
    button = tk.Button(
        frame,
        font=TEXT_FONT,
        bg=bg,
        fg=fg,
        activebackground=active,
        activeforeground=fg,
        disabledforeground=MUTED,
        relief="flat",
        padx=30,
        pady=10,
        command=command,
    )
    return round_corners(button)


def _entry(frame: tk.Frame, bg: str = CODE_BG) -> tk.Entry:
    entry = tk.Entry(
        frame,
        font=CODE_FONT,
        width=44,
        justify="center",
        bg=bg,
        fg=FG,
        insertbackground=FG,
        relief="flat",
    )
    # Вставка запрещена: код нужно набрать вручную.
    for sequence in ("<<Paste>>", "<Control-v>", "<Control-V>", "<Shift-Insert>", "<Button-3>"):
        entry.bind(sequence, lambda _event: "break")
    return entry


def _toggle(widget: tk.Widget, shown: bool) -> None:
    if shown:
        widget.grid()
    else:
        widget.grid_remove()


def _update_break(w: dict, view: dict) -> None:
    w["title"].config(text=view["title"])
    w["countdown"].config(text=view["countdown"])
    enabled = bool(view["water_enabled"])  # пока кнопка заблокирована, она серая, а не синяя с плохим текстом
    w["water"].config(text=view["water_text"], state="normal" if enabled else "disabled", bg=ACCENT if enabled else BUTTON)
    w["snooze"].config(text=view["snooze"] or "")
    _toggle(w["snooze"], bool(view["snooze"]))
    w["banner"].config(text=view["banner"])
    _toggle(w["banner"], bool(view["banner"]))


def _update_night(w: dict, view: dict) -> None:
    waiting = bool(view["wait"])
    dark = bool(view.get("ai_view"))
    typing = not waiting and bool(view["code"] or view["flash_code"])  # на экране есть код, который можно набрать
    w["title"].config(text=view["title"])
    w["now"].config(text=view["now"])
    w["flash_label"].config(text=view["flash_label"])
    w["flash_code"].config(text=view["flash_code"])
    w["flash_timer"].config(text=view["flash_timer"])
    w["code_label"].config(text=view["code_label"])
    w["code"].config(text=view["code"])
    w["code_timer"].config(text=view["code_timer"])
    w["hint"].config(text=view["hint"])
    w["button"].config(text=view["button"])
    w["key_button"].config(text=view["key_button"])
    w["wait"].config(text=view["wait"])
    w["banner"].config(text=view["banner"])
    for name in ("flash_label", "flash_code", "flash_timer", "code_label", "code", "code_timer"):
        _toggle(w[name], not waiting and bool(view[name]))
    _toggle(w["entry"], typing)
    # В тёмном виде одна строка текста и поле кода: без «Проверить код» и подсказок, код вводится клавишей Enter. Кнопка флешки остаётся, если включена.
    _toggle(w["logo"], not dark)  # в тёмном виде режима «ИИ» знака нет: экран спокойный
    _toggle(w["now"], not dark)
    _toggle(w["hint"], typing and not dark)
    _toggle(w["button"], typing and not dark)
    key_shown = not waiting and bool(view["key_button"])  # флешка в порту и разблокировки на эту ночь есть
    _toggle(w["key_button"], key_shown)
    _toggle(w["actions"], (typing and not dark) or key_shown)
    _toggle(w["message"], typing)
    _toggle(w["wait"], waiting)
    _toggle(w["banner"], bool(view["banner"]))
    w["entry"].config(state="normal")
