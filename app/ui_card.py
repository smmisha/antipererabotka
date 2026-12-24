"""Карточка в углу экрана: предупреждения и напоминания в одном виде. Фокус не забирает: печатать в другой программе можно дальше.
Здесь же окно первого запуска."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from . import winapi
from .ui_button import round_corners
from .ui_lock import ACCENT, ACCENT_ACTIVE, BG, BUTTON, BUTTON_ACTIVE, FG, LINE, MUTED, ON_ACCENT, logo

CARD_WIDTH = 400  # ширина текста; как и остальные размеры здесь, в пикселях при 96 DPI
CARD_MARGIN = 16  # отступ от края рабочей области
MESSAGE_WIDTH = 520
BRAND_SIZE = 22
OFFSCREEN = "+-20000+-20000"  # здесь окно появляется впервые: его размер известен только после раскладки
HEAD_FONT = ("Segoe UI", 16, "bold")
BIG_FONT = ("Segoe UI", 30, "bold")
LINE_FONT = ("Segoe UI", 12)
NOTE_FONT = ("Segoe UI", 10)
BUTTON_FONT = ("Segoe UI", 11)


class Card:
    """Окно строится заново, только когда меняется его вид (id, набор строк и кнопок). Минуты и отсчёт меняются на месте:
    иначе перестройка между нажатием и отпусканием кнопки теряла бы щелчок."""

    def __init__(self, root: tk.Tk, *, brand: Callable[[], str], shared: bool = True) -> None:
        """shared=False — просим Windows не показывать окно в записи и трансляции экрана."""
        self.root = root
        self.brand = brand
        self.shared = shared
        self.win: tk.Toplevel | None = None
        self._look: tuple | None = None
        self._title: tk.Label | None = None
        self._big: tk.Label | None = None
        self._note: tk.Label | None = None
        self._lines: list[tk.Label] = []

    def show(self, view: dict) -> None:
        """view: id, title, big, lines, note, buttons — пары (подпись, действие), первая главная; strip — узкая полоска."""
        look = (view["id"], view.get("strip", False), len(view["lines"]), bool(view["note"]), bool(view["big"]), tuple(text for text, _ in view["buttons"]))
        if self.win is not None and self._look != look:
            self.hide()
        if self.win is None:
            try:
                self._build(view)
            except Exception:  # недостроенного окна не оставляем
                self.hide()
                raise
            self._look = look
        self._title.config(text=view["title"])
        if self._big is not None:
            self._big.config(text=view["big"])
        if self._note is not None:
            self._note.config(text=view["note"])
        for label, text in zip(self._lines, view["lines"]):
            label.config(text=text)
        self._place()

    def hide(self) -> None:
        if self.win is not None:
            self.win.destroy()
        self.win = self._look = self._title = self._big = self._note = None
        self._lines = []

    def _build(self, view: dict) -> None:
        win = self.win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(OFFSCREEN)
        win.configure(bg=LINE)
        win.attributes("-topmost", True)
        strip = view.get("strip", False)
        k = _scale(win)
        pad_x, pad_y = (12, 8) if strip else (20, 16)
        body = tk.Frame(win, bg=BG, padx=round(pad_x * k), pady=round(pad_y * k))
        body.pack(padx=1, pady=1)  # видимый край в один пиксель: линия цвета LINE
        if strip:
            logo(body, BG, BRAND_SIZE).pack(side="left")
            self._title = _label(body, LINE_FONT, FG)
            self._title.pack(side="left", padx=(round(8 * k), round(14 * k)))
            for i, (text, command) in enumerate(view["buttons"]):
                _button(body, text, command, main=i == 0).pack(side="left")
        else:
            _brand(body, self.brand()).pack(anchor="w")
            tk.Frame(body, bg=BG, width=round(CARD_WIDTH * k), height=1).pack()  # ширина одна у всех карточек
            self._title = _label(body, HEAD_FONT, FG)
            self._title.pack(anchor="w", pady=(round(10 * k), round(4 * k)))
            self._big = _label(body, BIG_FONT, FG)
            if view["big"]:  # отсчёта нет: пустую строку не оставляем
                self._big.pack(anchor="w")
            for _ in view["lines"]:
                line = _label(body, LINE_FONT, FG)
                line.pack(anchor="w", pady=round(2 * k))
                self._lines.append(line)
            if view["note"]:
                self._note = _label(body, NOTE_FONT, MUTED)
                self._note.pack(anchor="w", pady=(round(8 * k), 0))
            if view["buttons"]:
                row = tk.Frame(body, bg=BG)
                row.pack(anchor="w", pady=(round(14 * k), 0))
                for i, (text, command) in enumerate(view["buttons"]):
                    _button(row, text, command, main=i == 0).pack(side="left", padx=(0, round(8 * k)))

    def _place(self) -> None:
        """Правый нижний угол основного монитора, над панелью задач."""
        win = self.win
        win.update_idletasks()
        winapi.quiet_window(win.winfo_id(), self.shared)
        margin = round(CARD_MARGIN * _scale(win))
        _, _, right, bottom = winapi.work_area()
        at = f"+{right - win.winfo_reqwidth() - margin}+{bottom - win.winfo_reqheight() - margin}"
        if not win.geometry().endswith(at):
            win.geometry(at)


class WarningWindow(Card):
    """Предупреждение перед блокировкой или сообщение об отказе ночного действия."""

    def __init__(self, root: tk.Tk, on_close: Callable[[], None], brand: Callable[[], str] = str) -> None:
        super().__init__(root, brand=brand)
        self.on_close = on_close

    def show(self, view: dict) -> None:
        super().show({
            "id": (view["title"], view["text"]),
            "title": view["title"],
            "big": view["countdown"],
            "lines": [view["text"]],
            "note": "",
            "buttons": [(view["button"], self.on_close)],
        })


def show_message(root: tk.Tk, brand: str, text: str, button: str) -> None:
    """Сообщение первого запуска. Программа ждёт, пока его закроют: кнопкой, крестиком, Enter или Esc."""
    win = tk.Toplevel(root)
    win.title(brand)
    win.configure(bg=BG)
    win.resizable(False, False)
    win.geometry(OFFSCREEN)
    k = _scale(win)
    body = tk.Frame(win, bg=BG, padx=round(28 * k), pady=round(24 * k))
    body.pack()
    _brand(body, brand).pack(anchor="w", pady=(0, round(14 * k)))
    _label(body, LINE_FONT, FG, MESSAGE_WIDTH, text).pack(anchor="w")
    ok = _button(body, button, win.destroy, main=True)
    ok.pack(anchor="w", pady=(round(20 * k), 0))
    for key in ("<Return>", "<Escape>"):
        win.bind(key, lambda _event: win.destroy())
    win.update_idletasks()
    x = max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)
    y = max(0, (win.winfo_screenheight() - win.winfo_reqheight()) // 3)
    win.geometry(f"+{x}+{y}")
    winapi.dark_title(win.winfo_id())
    win.lift()
    ok.focus_force()
    root.wait_window(win)


def _scale(widget: tk.Misc) -> float:
    return float(widget.tk.call("tk", "scaling")) * 72 / 96


def _brand(frame: tk.Frame, text: str) -> tk.Frame:
    row = tk.Frame(frame, bg=BG)
    logo(row, BG, BRAND_SIZE).pack(side="left")
    tk.Label(row, text=text, font=NOTE_FONT, fg=MUTED, bg=BG).pack(side="left", padx=(round(8 * _scale(frame)), 0))
    return row


def _label(frame: tk.Frame, font: tuple, fg: str, width: int = CARD_WIDTH, text: str = "") -> tk.Label:
    return tk.Label(frame, text=text, font=font, fg=fg, bg=BG, wraplength=round(width * _scale(frame)), justify="left")


def _button(frame: tk.Frame, text: str, command: Callable[[], None], *, main: bool) -> tk.Button:
    k = _scale(frame)
    button = tk.Button(
        frame,
        text=text,
        command=command,
        font=(*BUTTON_FONT, "bold") if main else BUTTON_FONT,
        bg=ACCENT if main else BUTTON,
        fg=ON_ACCENT if main else FG,
        activebackground=ACCENT_ACTIVE if main else BUTTON_ACTIVE,
        activeforeground=ON_ACCENT if main else FG,
        relief="flat",
        bd=0,
        padx=round(16 * k),
        pady=round(7 * k),
    )
    return round_corners(button)
