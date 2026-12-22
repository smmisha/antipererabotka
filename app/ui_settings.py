"""Окно настроек из меню трея: язык, перерывы, ночь, разблокировки и ключ на флешке.
Не поверх всех окон и без модальных диалогов: блокировка и отчёт остаются главными."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from . import winapi
from .settings_form import SECTIONS, Field
from .texts import LANGUAGES
from .ui_button import round_corners
from .ui_lock import ACCENT, ACCENT_ACTIVE, BG, BUTTON, BUTTON_ACTIVE, CODE_BG, FG, LINE, MUTED, ON_ACCENT, SMALL_FONT, WARN, dark_scrollbar, logo

BRAND_FONT = ("Segoe UI", 12, "bold")
TITLE_FONT = ("Segoe UI", 22, "bold")
HEAD_FONT = ("Segoe UI", 14, "bold")
HINT_FONT = ("Segoe UI", 10)
PAD_X = 32  # боковые отступы; это пиксели Tk, при масштабе Windows они не растут
LABEL_WIDTH = 380  # ширина подписей полей при масштабе 100 %
ENTRY_CHARS = 7
CHECK_ROOM = 30  # место под квадрат галочки
BUTTON_ROOM = 36  # поля кнопки слева и справа
MAX_HEIGHT = 0.85  # доля высоты экрана; что не влезло, прокручивается
MIN_SIZE = (460, 420)
CONFIRM_MS = 6000  # столько ждём повторного нажатия


class SettingsWindow:
    """view() — всё для построения окна: тексты, значения полей и статус.
    on_save(изменения, язык, заменить_повреждённый_файл) → (сохранено, сообщение, файл_повреждён).
    on_key(диск) → (ключ_записан, сообщение)."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        view: Callable[[], dict],
        on_save: Callable[[dict, str, bool], tuple[bool, str, bool]],
        on_key: Callable[[str], tuple[bool, str]],
    ) -> None:
        self.root = root
        self.view = view
        self.on_save = on_save
        self.on_key = on_key
        self.win: tk.Toplevel | None = None
        self._armed: tuple[tk.Button, str, str] | None = None  # ждём второго нажатия: кнопка, прежняя подпись, таймер

    def open(self) -> None:
        if self.win is None:
            win = tk.Toplevel(self.root)
            win.configure(bg=BG)
            win.protocol("WM_DELETE_WINDOW", self.close)
            win.bind("<Escape>", lambda _event: self.close())
            win.bind("<MouseWheel>", self._wheel)
            self.win = win
            self._fill(self.view())
            self._place()
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        winapi.foreground(int(self.win.wm_frame(), 16))

    def close(self) -> None:
        if self.win is not None:
            self._disarm()
            self.win.destroy()
            self.win = None

    def refresh(self, status: Callable[[], dict]) -> None:
        """Раз в секунду, пока окно открыто: часы, вставленные флешки, можно ли сейчас записать ключ."""
        if self.win is not None:
            self._show_status(status())

    # Построение

    def _fill(self, view: dict) -> None:
        win = self.win
        t = self._t = view["texts"]
        self._scale = float(win.tk.call("tk", "scaling")) * 72 / 96  # масштаб Windows
        self._wrapped: list[tuple[tk.Widget, int]] = []  # что переносить по ширине окна и сколько ширины занято рядом
        self._vars: dict[str, tk.Variable] = {}
        self._shown = view["values"]
        self._default_values = view["defaults"]
        win.title(f"{t['settings_title']} — {t['app_name']}")
        self._footer = self._build_footer(win)
        canvas = self._canvas = tk.Canvas(win, bg=BG, highlightthickness=0)
        self._scroll = dark_scrollbar(win, canvas.yview)
        canvas.configure(yscrollcommand=self._scroll.set)
        self._scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        body = self._body = tk.Frame(canvas, bg=BG, padx=PAD_X, pady=22)
        item = canvas.create_window(0, 0, window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: self._fit_width(canvas, item, event.width))

        head = tk.Frame(body, bg=BG)
        head.pack(anchor="w")
        logo(head, BG, size=28).pack(side="left")
        tk.Label(head, text=t["app_name"], font=BRAND_FONT, fg=MUTED, bg=BG).pack(side="left", padx=(10, 0))
        self._text(body, t["settings_title"], TITLE_FONT, FG).pack(anchor="w", pady=(10, 0))
        if view["banner"]:
            self._text(body, view["banner"], SMALL_FONT, MUTED).pack(anchor="w")
        if view["broken"]:
            self._text(body, view["broken"], SMALL_FONT, WARN).pack(anchor="w", pady=(8, 0))

        self._heading(body, t["settings_language"])
        self._language = tk.StringVar(master=win, value=view["language"])
        self._languages = tk.Frame(body, bg=BG)
        self._languages.pack(anchor="w")
        for code, name in LANGUAGES.items():
            _choice(self._languages, name, self._language, code).pack(side="left", padx=(0, 8))

        for title, fields in SECTIONS:
            self._heading(body, t[title])
            grid = tk.Frame(body, bg=BG)
            grid.pack(fill="x")
            grid.columnconfigure(0, weight=1)
            for row, field in enumerate(fields):
                self._field(grid, row, field)

        self._heading(body, t["settings_section_key"])
        self._build_key(body)
        _rule(body).pack(fill="x", pady=(18, 12))
        self._clock = self._text(body, "", HINT_FONT, MUTED)
        self._clock.pack(anchor="w")
        self._note = self._text(body, "", HINT_FONT, MUTED)
        self._note.pack(anchor="w", pady=(6, 0))
        self._show_status(view["status"])

    def _build_footer(self, win: tk.Toplevel) -> tk.Frame:
        """Сообщение и кнопки видны всегда, даже когда поля прокручены."""
        footer = tk.Frame(win, bg=BG, padx=PAD_X)
        footer.pack(side="bottom", fill="x")
        footer.columnconfigure(0, weight=1)
        _rule(footer).grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self._message = self._text(footer, "", SMALL_FONT, WARN)
        self._message.grid(row=1, column=0, sticky="w", pady=(0, 10))
        self._message.grid_remove()
        self._replace_button = _button(footer, self._t["settings_replace_broken"], lambda: self._save(replace_broken=True))
        self._wrap_later(self._replace_button, BUTTON_ROOM)
        self._replace_button.grid(row=2, column=0, sticky="w", pady=(0, 10))
        self._replace_button.grid_remove()
        buttons = tk.Frame(footer, bg=BG)
        buttons.grid(row=3, column=0, sticky="ew", pady=(0, 18))
        self._save_button = _button(buttons, self._t["settings_save"], self._save, primary=True)
        self._save_button.pack(side="right")
        _button(buttons, self._t["settings_close"], self.close).pack(side="right", padx=(0, 10))
        _button(buttons, self._t["settings_defaults"], self._defaults).pack(side="left", padx=(0, 24))  # не слипается с «Закрыть»
        return footer

    def _field(self, grid: tk.Frame, row: int, field: Field) -> None:
        win, t = self.win, self._t
        default = self._default_values[field.name]
        cell = tk.Frame(grid, bg=BG)
        if field.kind == "bool":
            var = tk.BooleanVar(master=win, value=self._shown[field.name])
            cell.grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            check = tk.Checkbutton(
                cell, text=t[field.label], variable=var, font=SMALL_FONT, fg=FG, bg=BG, activeforeground=FG,
                activebackground=BG, selectcolor=CODE_BG, highlightthickness=0, justify="left", anchor="w", padx=0,
            )
            check.pack(anchor="w")
            self._wrap_later(check, round(CHECK_ROOM * self._scale))
            default = t["settings_on" if default else "settings_off"]
            indent = self._check_indent(cell)  # подсказка ровно под подписью галочки
            hint = self._text(cell, t["settings_default"].format(value=default), HINT_FONT, MUTED, indent)
            hint.pack(anchor="w", padx=(indent, 0))
        else:
            var = tk.StringVar(master=win, value=self._shown[field.name])
            cell.grid(row=row, column=0, sticky="w", pady=4)
            entry = tk.Entry(
                grid, textvariable=var, width=ENTRY_CHARS, font=SMALL_FONT, justify="center", bg=CODE_BG, fg=FG,
                insertbackground=FG, relief="flat",
            )
            entry.grid(row=row, column=1, sticky="ne", padx=(16, 0), pady=4, ipady=4)
            entry.bind("<Return>", lambda _event: self._save())
            entry.bind("<FocusIn>", lambda _event, widget=entry: self._see(widget))
            room = entry.winfo_reqwidth() + 16
            self._text(cell, t[field.label], SMALL_FONT, FG, room).pack(anchor="w")
            self._text(cell, t["settings_default"].format(value=default), HINT_FONT, MUTED, room).pack(anchor="w")
        self._vars[field.name] = var

    def _build_key(self, body: tk.Frame) -> None:
        frame = tk.Frame(body, bg=BG)
        frame.pack(fill="x")
        self._key_status = self._text(frame, "", SMALL_FONT, FG)
        self._key_status.grid(row=0, column=0, sticky="w")
        self._drives = tk.Frame(frame, bg=BG)
        self._drives.grid(row=1, column=0, sticky="w", pady=(8, 0))
        self._drive = tk.StringVar(master=self.win)
        self._drive_list: list | None = None  # что сейчас нарисовано
        self._key_present = False
        self._key_button = _button(frame, self._t["settings_make_key"], self._make_key, primary=True)
        self._wrap_later(self._key_button, BUTTON_ROOM)
        self._key_button.grid(row=2, column=0, sticky="w", pady=(10, 0))
        self._key_note = self._text(frame, "", SMALL_FONT, WARN)
        self._key_note.grid(row=3, column=0, sticky="w", pady=(8, 0))
        self._key_note.grid_remove()
        self._key_result = self._text(frame, "", SMALL_FONT, FG)
        self._key_result.grid(row=4, column=0, sticky="w", pady=(8, 0))
        self._key_result.grid_remove()

    def _build_drives(self, drives: list) -> None:
        for child in self._drives.winfo_children():
            child.destroy()
        self._drive_list = list(drives)
        roots = [root for root, _ in drives]
        if self._drive.get() not in roots:
            self._disarm()
            self._drive.set(roots[0] if roots else "")
        if not drives:
            tk.Label(self._drives, text=self._t["settings_no_drives"], font=SMALL_FONT, fg=MUTED, bg=BG).pack(anchor="w")
        for root, name in drives:  # обычный список выбора: синяя в разделе только кнопка записи
            tk.Radiobutton(
                self._drives, text=name, variable=self._drive, value=root, command=self._disarm, font=SMALL_FONT, fg=FG,
                bg=BG, activeforeground=FG, activebackground=BG, selectcolor=CODE_BG, highlightthickness=0, justify="left",
                anchor="w", padx=0, wraplength=round(LABEL_WIDTH * self._scale),
            ).pack(anchor="w", pady=2)

    def _show_status(self, status: dict) -> None:
        if status["drives"] != self._drive_list:
            self._build_drives(status["drives"])
        self._key_present = status["key_present"]
        self._key_status.config(text=self._t["settings_key_present" if self._key_present else "settings_key_missing"])
        _optional(self._key_note, status["key_blocked"])
        ready = bool(self._drive.get()) and not status["key_blocked"]
        if not ready:
            self._disarm()
        self._key_button.config(state="normal" if ready else "disabled", bg=ACCENT if ready else BUTTON)  # серая, пока нельзя
        self._clock.config(text=status["clock"])
        self._note.config(text=status["note"])

    # Действия

    def _edits(self) -> dict:
        """Только изменённые поля."""
        edits = {}
        for name, var in self._vars.items():
            value, shown = var.get(), self._shown[name]
            if (value.strip() if isinstance(shown, str) else value) != shown:
                edits[name] = value
        return edits

    def _defaults(self) -> None:
        for name, var in self._vars.items():
            var.set(self._default_values[name])

    def _save(self, replace_broken: bool = False) -> None:
        self._disarm()
        saved, message, broken = self.on_save(self._edits(), self._language.get(), replace_broken)
        if saved:
            self._rebuild()
        self._say(message, FG if saved else WARN)
        if broken:  # повреждённый файл заменяем только отдельной кнопкой, после этого сообщения
            self._replace_button.grid()
        else:
            self._replace_button.grid_remove()

    def _make_key(self) -> None:
        drive = self._drive.get()
        if not drive:
            return
        if self._key_present and self._armed is None:  # старый ключ перестанет работать: переспрашиваем
            self._arm(self._key_button, self._t["settings_key_confirm"])
            return
        self._disarm()
        done, message = self.on_key(drive)
        if done:
            self._key_present = True
            self._key_status.config(text=self._t["settings_key_present"])
        _optional(self._key_result, message, FG if done else WARN)

    def _rebuild(self) -> None:
        """После сохранения: значения из файла и, если сменили, новый язык. Окно остаётся на месте."""
        for child in self.win.winfo_children():
            child.destroy()
        self._fill(self.view())
        self.win.update_idletasks()
        width = max(self.win.winfo_width(), self._limit_width())
        self.win.geometry(f"{width}x{self.win.winfo_height()}")

    def _say(self, message: str, fg: str) -> None:
        _optional(self._message, message, fg)

    def _arm(self, button: tk.Button, text: str) -> None:
        before = button.cget("text")
        button.config(text=text)
        self._armed = (button, before, self.root.after(CONFIRM_MS, self._disarm))

    def _disarm(self) -> None:
        if self._armed is None:
            return
        button, before, timer = self._armed
        self._armed = None
        self.root.after_cancel(timer)
        if button.winfo_exists():
            button.config(text=before)

    # Размеры и прокрутка

    def _limit_width(self) -> int:
        """Уже этого окно не сжать: кнопки внизу и выбор языка перестали бы помещаться."""
        width = max(MIN_SIZE[0], self._footer.winfo_reqwidth(), self._languages.winfo_reqwidth() + 2 * PAD_X + self._scroll.winfo_reqwidth())
        self.win.minsize(width, MIN_SIZE[1])
        return width

    def _place(self) -> None:
        """Окно по содержимому, но не выше MAX_HEIGHT экрана, и по центру. Что не влезло, прокручивается."""
        win = self.win
        win.update_idletasks()
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        width = min(max(self._body.winfo_reqwidth() + self._scroll.winfo_reqwidth(), self._limit_width()), screen_w)
        height = min(self._body.winfo_reqheight() + self._footer.winfo_reqheight(), int(screen_h * MAX_HEIGHT))
        win.geometry(f"{width}x{height}+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 3)}")

    def _fit_width(self, canvas: tk.Canvas, item: int, width: int) -> None:
        """Содержимое занимает ширину окна, подписи переносятся внутри неё."""
        canvas.itemconfigure(item, width=width)
        for widget, room in self._wrapped:
            widget.config(wraplength=max(120, width - 2 * PAD_X - room))

    def _wheel(self, event: tk.Event) -> None:
        self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _see(self, widget: tk.Widget) -> None:
        """Поле, на которое перешли клавишей Tab, прокручиваем в видимую часть."""
        height, shown = self._body.winfo_height(), self._canvas.winfo_height()
        if height <= shown:
            return
        top = widget.winfo_rooty() - self._body.winfo_rooty()
        first, last = self._canvas.yview()
        if top < first * height or top + widget.winfo_height() > last * height:
            self._canvas.yview_moveto(max(0, top - shown // 3) / height)

    # Подписи

    def _check_indent(self, frame: tk.Frame) -> int:
        """Насколько подпись галочки сдвинута вправо относительно обычной подписи: квадрат и промежуток."""
        check = tk.Checkbutton(frame, text="0", font=SMALL_FONT, highlightthickness=0, padx=0)
        label = tk.Label(frame, text="0", font=SMALL_FONT)
        indent = check.winfo_reqwidth() - label.winfo_reqwidth()
        check.destroy()
        label.destroy()
        return indent

    def _heading(self, body: tk.Frame, text: str) -> None:
        _rule(body).pack(fill="x", pady=(18, 12))
        self._text(body, text, HEAD_FONT, FG).pack(anchor="w", pady=(0, 6))

    def _text(self, frame: tk.Frame, text: str, font: tuple, fg: str, room: int = 0) -> tk.Label:
        label = tk.Label(frame, text=text, font=font, fg=fg, bg=BG, justify="left", anchor="w")
        self._wrap_later(label, room)
        return label

    def _wrap_later(self, widget: tk.Widget, room: int) -> None:
        widget.config(wraplength=round(LABEL_WIDTH * self._scale))
        self._wrapped.append((widget, room))


def _optional(label: tk.Label, text: str, fg: str | None = None) -> None:
    """Пустую подпись убираем, чтобы не оставалось пустого места."""
    if not text:
        label.grid_remove()
        return
    label.config(text=text)
    if fg is not None:
        label.config(fg=fg)
    label.grid()


def _rule(frame: tk.Frame) -> tk.Frame:
    return tk.Frame(frame, height=1, bg=LINE)


def _button(frame: tk.Frame, text: str, command: Callable[[], None], primary: bool = False) -> tk.Button:
    bg, active = (ACCENT, ACCENT_ACTIVE) if primary else (BUTTON, BUTTON_ACTIVE)
    fg = ON_ACCENT if primary else FG
    button = tk.Button(
        frame, text=text, font=SMALL_FONT, bg=bg, fg=fg, activebackground=active, activeforeground=fg,
        disabledforeground=MUTED, relief="flat", padx=18, pady=6, command=command,
    )
    return round_corners(button)


def _choice(frame: tk.Frame, text: str, variable: tk.StringVar, value: str) -> tk.Radiobutton:
    """Выбор одного из нескольких в виде кнопок: выбранная синяя."""
    choice = tk.Radiobutton(
        frame, text=text, variable=variable, value=value, indicatoron=False, font=SMALL_FONT, bg=BUTTON, fg=FG,
        selectcolor=ACCENT, activebackground=BUTTON_ACTIVE, activeforeground=FG, relief="flat", offrelief="flat",
        overrelief="flat", borderwidth=0, padx=14, pady=6,
    )
    return round_corners(choice)
