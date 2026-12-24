"""Окно настроек из меню трея: пять вкладок и общая кнопка «Сохранить».
Не поверх всех окон и без модальных диалогов: блокировка и отчёт остаются главными."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import replace

from PIL import Image, ImageTk

from . import winapi
from .config import ACK_ACTIONS, PROGRAMS_MAX, Settings
from .settings_form import FIELDS, REFUSED_PROGRAMS, TABS, Field, FormError, apply_form
from .texts import LANGUAGES
from .ui_button import round_corners
from .ui_lock import ACCENT, ACCENT_ACTIVE, BG, BRAND_FONT, BUTTON, BUTTON_ACTIVE, CODE_BG, FG, LINE, MUTED, ON_ACCENT, SMALL_FONT, WARN, dark_scrollbar, logo

TITLE_FONT = ("Segoe UI", 22, "bold")
HEAD_FONT = ("Segoe UI", 14, "bold")
HINT_FONT = ("Segoe UI", 10)
INFO_FONT = ("Segoe UI", 11)  # пояснение к ночному действию: его надо прочитать
PAD_X = 32  # боковые отступы; это пиксели Tk, при масштабе Windows они не растут
LABEL_WIDTH = 380  # ширина подписей полей при масштабе 100 %
ENTRY_CHARS = 7
NAME_CHARS = 22  # поле для имени программы
CHECK_ROOM = 30  # место под квадрат галочки
LABEL_ROOM = 6  # поля самой подписи Tk слева и справа
BUTTON_ROOM = 36  # поля кнопки слева и справа, в пикселях
BUTTON_FRAME = 16  # рамка, которую Tk добавляет кнопке сам: растёт с масштабом
INFO_PAD = 14  # поля плашки с пояснением
GAP = 8  # между соседними кнопками
MAX_HEIGHT = 0.85  # доля высоты экрана; что не влезло, прокручивается
MIN_SIZE = (460, 420)
CONFIRM_MS = 6000  # столько ждём повторного нажатия
PREVIEW_FROM = (1920, 1200)  # фон рисуем как для настоящего экрана и уменьшаем: пропорции те же
PREVIEW_WIDTH = 256  # ширина образца фона при масштабе 100 %
ICON_SIZE = 24  # значок программы при масштабе 100 %
ICON_GAP = 10  # от значка до имени

POWER_INFO = {
    "sleep": "power_info_sleep",
    "hibernate": "power_info_hibernate",
    "shutdown": "power_info_shutdown",
    "awake": "power_info_awake",
}
# Ошибки, которые форма находит не в одном поле, а в сочетании полей: какое поле показать.
FIELD_OF_ERROR = {
    "night_time": "settings_error_order",
    "night_action_ack": "settings_error_ack",
    "emergency_unlocks_per_night": "settings_error_no_exit",
    "usb_one_click": "settings_error_one_click",
}
KEPT_BY_DEFAULTS = ("allowed_programs", "night_action_ack", "lock_background")  # кнопка «По умолчанию» их не трогает


class SettingsWindow:
    """view() — всё для построения окна: тексты, значения полей и статус.
    on_save(изменения, язык, заменить_повреждённый_файл) → (сохранено, сообщение, файл_повреждён).
    on_key(диск) → (ключ_записан, сообщение).
    on_programs() → имена файлов запущенных программ с окном.
    on_find(имя) → имя программы на этом компьютере, пусто — её нет, None — не проверить.
    on_icons(имена, размер) → значки по именам; каких нет, те без значка.
    on_preview(фон, ширина, высота) → картинка фона или None."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        view: Callable[[], dict],
        on_save: Callable[[dict, str, bool], tuple[bool, str, bool]],
        on_key: Callable[[str], tuple[bool, str]],
        on_programs: Callable[[], list[str]] | None = None,
        on_find: Callable[[str], str | None] | None = None,
        on_icons: Callable[[list[str], int], dict[str, Image.Image]] | None = None,
        on_preview: Callable[[str, int, int], Image.Image | None] | None = None,
    ) -> None:
        self.root = root
        self.view = view
        self.on_save = on_save
        self.on_key = on_key
        self.on_programs = on_programs
        self.on_find = on_find
        self.on_icons = on_icons
        self.on_preview = on_preview
        self.win: tk.Toplevel | None = None
        self._built = False
        self._draft: dict | None = None  # несохранённое из окна, которое закрыла блокировка
        self._armed: tuple[tk.Button, str, str] | None = None  # ждём второго нажатия: кнопка, прежняя подпись, таймер

    def open(self) -> None:
        if self.win is None:
            win = tk.Toplevel(self.root)
            win.geometry(f"+{win.winfo_screenwidth() // 3}+0")  # до первой отрисовки: иначе Windows ставит окно в случайное место, и оно прыгает
            win.configure(bg=BG)
            win.protocol("WM_DELETE_WINDOW", self._dismiss)
            win.bind("<Escape>", lambda _event: self._dismiss())
            win.bind("<MouseWheel>", self._wheel)
            win.bind("<FocusIn>", lambda event: self._see(event.widget))
            self.win = win
            draft, self._draft = self._draft, None  # забираем сразу: из-за испорченного черновика окно не должно падать каждый раз
            self._fill(self.view(), draft["tab"] if draft else TABS[0][0])
            if draft:
                self._restore(draft)
            self._place()
            winapi.dark_title(win.winfo_id())
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        winapi.foreground(int(self.win.wm_frame(), 16))

    def close(self) -> None:
        """Закрывает блокировка: несохранённое вернётся при следующем открытии."""
        if self.win is not None:
            self._draft = self._take_draft()
            self._destroy()

    def _dismiss(self) -> None:
        """Закрывает человек: несохранённое отбрасываем."""
        if self.win is not None:
            self._destroy()

    def _destroy(self) -> None:
        self._disarm()
        self.win.destroy()
        self.win = None

    def _take_draft(self) -> dict | None:
        """None, если менять ещё ничего не начали или окно не достроилось из-за ошибки."""
        if not self._built:
            return None
        draft = {"tab": self._tab.get(), "edits": self._edits(), "language": self._language.get(), "typed": self._typed.get()}
        return draft if draft["edits"] or draft["typed"].strip() or draft["language"] != self._shown_language else None

    def _restore(self, draft: dict) -> None:
        edits = dict(draft["edits"])
        ack = edits.pop("night_action_ack", None)
        for name, value in edits.items():
            self._vars[name].set(value)
        if ack is not None:  # после night_action: смена действия снимает галочку
            self._ack.set(self._vars["night_action"].get() in ack.split())
            self._ack_changed()
        self._language.set(draft["language"])
        if draft["typed"].strip() and self._panel is None and self._add_button is not None:
            self._open_panel()
            self._typed.set(draft["typed"])

    def refresh(self, status: Callable[[], dict]) -> None:
        """Раз в секунду, пока окно открыто: часы, вставленные флешки, можно ли сейчас записать ключ."""
        if self.win is not None:
            self._show_status(status())

    # Построение

    def _fill(self, view: dict, tab: str) -> None:
        win = self.win
        self._built = False
        t = self._t = view["texts"]
        self._scale = float(win.tk.call("tk", "scaling")) * 72 / 96  # масштаб Windows
        self._button_room = round(BUTTON_ROOM + BUTTON_FRAME * self._scale)
        self._icon_px = round(ICON_SIZE * self._scale)
        self._icons: dict[str, ImageTk.PhotoImage | None] = {}  # Tk не держит ссылку на картинку; None — значка нет, второй раз не ищем
        # Что переносить по ширине окна, сколько ширины занято рядом и на сколько столбцов она делится.
        self._wrapped: list[tuple[tk.Widget, int, int]] = []
        self._width = 0
        self._vars: dict[str, tk.Variable] = {}
        self._inputs: dict[str, tk.Widget] = {}  # куда ставить фокус, если в поле ошибка
        self._tab_of: dict[str, str] = {}
        self._shown = view["values"]
        self._shown_language = view["language"]
        self._default_values = view["defaults"]
        win.title(f"{t['settings_title']} — {t['app_name']}")
        # Виджеты создаём сверху вниз: в этом порядке их обходит клавиша Tab.
        self._header = self._build_header(win, tab)
        canvas = self._canvas = tk.Canvas(win, bg=BG, highlightthickness=0)
        self._scroll_box = tk.Frame(win, bg=BG)
        self._scroll = dark_scrollbar(self._scroll_box, canvas.yview)
        beside = self._scroll.winfo_reqwidth()
        self._scroll_box.config(width=beside)
        self._scroll_box.pack_propagate(False)  # место под полосу занято всегда: на короткой вкладке строки не переносятся иначе
        canvas.configure(yscrollcommand=self._show_scroll)
        body = self._body = tk.Frame(canvas, bg=BG, padx=PAD_X, pady=18)
        body.columnconfigure(0, weight=1)
        item = canvas.create_window(0, 0, window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: self._fit_width(canvas, item, event.width))
        self._footer = self._build_footer(win)
        self._header.pack(side="top", fill="x", padx=(0, beside))  # правый край общий с полями
        self._footer.pack(side="bottom", fill="x", padx=(0, beside))
        self._scroll_box.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        if view["banner"]:
            self._text(body, view["banner"], SMALL_FONT, MUTED).grid(row=0, column=0, sticky="w", pady=(0, 12))
        if view["broken"]:
            self._text(body, view["broken"], SMALL_FONT, WARN).grid(row=1, column=0, sticky="w", pady=(0, 12))
        self._pages: dict[str, tk.Frame] = {}
        for key, sections in TABS:
            page = self._pages[key] = tk.Frame(body, bg=BG)
            page.grid(row=2, column=0, sticky="ew")
            if key == "settings_tab_general":
                self._build_language(page, view["language"])
            for title, fields in sections:
                self._heading(page, t[title])
                grid = tk.Frame(page, bg=BG)
                grid.pack(fill="x")
                grid.columnconfigure(0, weight=1)
                for row, field in enumerate(fields):
                    self._tab_of[field.name] = key
                    self._field(grid, row, field)
            if key == "settings_tab_night":
                self._power_note = self._text(page, t["settings_power_note"], HINT_FONT, MUTED)
            elif key == "settings_tab_unlock":
                self._heading(page, t["settings_section_key"])
                self._build_key(page)
            elif key == "settings_tab_general":
                self._build_clock(page)
        self._show_action()
        self._show_programs()
        self._show_status(view["status"])
        self._show_tab()
        self._built = True

    def _build_header(self, win: tk.Toplevel, tab: str) -> tk.Frame:
        """Название и вкладки видны всегда, даже когда поля прокручены."""
        t = self._t
        header = tk.Frame(win, bg=BG, padx=PAD_X)
        head = tk.Frame(header, bg=BG)
        head.pack(fill="x", pady=(18, 14))
        logo(head, BG, size=28).pack(side="left")
        tk.Label(head, text=t["settings_title"], font=TITLE_FONT, fg=FG, bg=BG).pack(side="left", padx=(12, 0))
        tk.Label(head, text=t["app_name"], font=BRAND_FONT, fg=MUTED, bg=BG).pack(side="right", padx=(24, 0))
        self._tab = tk.StringVar(master=win, value=tab)
        self._tabs = tk.Frame(header, bg=BG)
        self._tabs.pack(anchor="w", pady=(0, 14))
        for key, _sections in TABS:
            _choice(self._tabs, t[key], self._tab, key, self._show_tab).pack(side="left", padx=(0, GAP))
        _rule(header).pack(fill="x")
        return header

    def _show_tab(self) -> None:
        for key, page in self._pages.items():
            if key == self._tab.get():
                page.grid()
            else:
                page.grid_remove()
        self._canvas.yview_moveto(0)
        self._plan_preview()

    def _build_footer(self, win: tk.Toplevel) -> tk.Frame:
        """Сообщение и кнопки видны всегда, даже когда поля прокручены."""
        footer = tk.Frame(win, bg=BG, padx=PAD_X)
        footer.columnconfigure(0, weight=1)
        _rule(footer).grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._setup_note = self._text(footer, "", HINT_FONT, MUTED)
        self._setup_note.grid(row=1, column=0, sticky="w", pady=(0, 10))
        self._setup_note.grid_remove()
        self._message = self._text(footer, "", SMALL_FONT, WARN)
        self._message.grid(row=2, column=0, sticky="w", pady=(0, 10))
        self._message.grid_remove()
        self._replace_button = _button(footer, self._t["settings_replace_broken"], lambda: self._save(replace_broken=True))
        self._wrap_later(self._replace_button, self._button_room)
        self._replace_button.grid(row=3, column=0, sticky="w", pady=(0, 10))
        self._replace_button.grid_remove()
        buttons = tk.Frame(footer, bg=BG)
        buttons.grid(row=4, column=0, sticky="ew", pady=(0, 18))
        defaults = _button(buttons, self._t["settings_defaults"], self._defaults)
        close = _button(buttons, self._t["settings_close"], self._dismiss)
        self._save_button = _button(buttons, self._t["settings_save"], self._save, primary=True)
        self._save_button.pack(side="right")
        close.pack(side="right", padx=(0, 10))
        defaults.pack(side="left", padx=(0, 24))  # не слипается с «Закрыть»
        return footer

    def _build_language(self, page: tk.Frame, language: str) -> None:
        self._heading(page, self._t["settings_language"])
        self._language = tk.StringVar(master=self.win, value=language)
        self._languages = tk.Frame(page, bg=BG)
        self._languages.pack(anchor="w")
        for code, name in LANGUAGES.items():
            _choice(self._languages, name, self._language, code).pack(side="left", padx=(0, GAP))

    def _build_clock(self, page: tk.Frame) -> None:
        _rule(page).pack(fill="x", pady=(18, 12))
        frame = tk.Frame(page, bg=BG)
        frame.pack(fill="x")
        self._clock = self._text(frame, "", HINT_FONT, MUTED)
        self._clock.grid(row=0, column=0, sticky="w")
        self._note = self._text(frame, "", HINT_FONT, MUTED)
        self._note.grid(row=1, column=0, sticky="w", pady=(6, 0))

    def _field(self, grid: tk.Frame, row: int, field: Field) -> None:
        cell = tk.Frame(grid, bg=BG)
        if field.kind == "bool":
            var = tk.BooleanVar(master=self.win, value=self._shown[field.name])
        else:
            var = tk.StringVar(master=self.win, value=self._shown[field.name])
        self._vars[field.name] = var
        if field.kind in ("number", "int", "time"):
            self._build_entry(grid, cell, row, field, var)
            return
        cell.grid(row=row, column=0, columnspan=2, sticky="ew", pady=4)
        if field.kind == "bool":
            if field.name == "apply_changes_now":  # относится к расписанию, а не к виду экрана блокировки
                _rule(cell).pack(fill="x", pady=(14, 14))
            self._build_check(cell, field, var)
        elif field.kind == "programs":
            self._build_programs(cell, var)
        elif field.kind == "ack":
            self._build_ack(cell)
        elif field.name == "night_action":
            self._build_action(cell, field, var)
        else:
            self._build_background(cell, field, var)

    def _build_check(self, cell: tk.Frame, field: Field, var: tk.BooleanVar) -> None:
        t = self._t
        check = self._inputs[field.name] = self._check(cell, t[field.label], var)
        check.pack(anchor="w")
        default = t["settings_on" if self._default_values[field.name] else "settings_off"]
        indent = self._check_indent(cell)  # подсказка ровно под подписью галочки
        hint = self._text(cell, t["settings_default"].format(value=default), HINT_FONT, MUTED, indent)
        hint.pack(anchor="w", padx=(indent, 0))

    def _build_entry(self, grid: tk.Frame, cell: tk.Frame, row: int, field: Field, var: tk.StringVar) -> None:
        t = self._t
        cell.grid(row=row, column=0, sticky="w", pady=4)
        entry = self._inputs[field.name] = _entry(grid, var, ENTRY_CHARS, "center")
        entry.grid(row=row, column=1, sticky="ne", padx=(16, 0), pady=4, ipady=4)
        entry.bind("<Return>", lambda _event: self._save())
        room = entry.winfo_reqwidth() + 16
        label = self._text(cell, t[field.label], SMALL_FONT, FG, room)
        label.pack(anchor="w")
        default = self._default_values[field.name]
        self._text(cell, t["settings_default"].format(value=default), HINT_FONT, MUTED, room).pack(anchor="w")
        if field.name == "sleep_after_min":
            self._sleep_after = (label, entry)

    # Ночное действие

    def _build_action(self, cell: tk.Frame, field: Field, var: tk.StringVar) -> None:
        cell.columnconfigure(0, weight=1)
        self._actions: dict[str, tk.Radiobutton] = {}
        for row, (action, label) in enumerate(field.options):
            radio = self._actions[action] = self._radio(cell, self._t[label], var, action)
            radio.grid(row=2 * row, column=0, sticky="w", pady=2)
        self._inputs[field.name] = self._actions["sleep"]
        indent = self._check_indent(cell)
        self._hibernate_off = self._text(cell, self._t["power_hibernate_off"], HINT_FONT, MUTED, indent)
        self._hibernate_off.grid(row=2 * list(self._actions).index("hibernate") + 1, column=0, sticky="w", padx=(indent, 0))
        self._hibernate_off.grid_remove()
        self._infos: dict[str, tk.Frame] = {}
        for action, key in POWER_INFO.items():
            info = self._infos[action] = tk.Frame(cell, bg=CODE_BG, padx=INFO_PAD, pady=8)
            info.grid(row=2 * len(self._actions), column=0, sticky="ew", pady=(8, 6))
            for line in self._t[key].split("\n"):
                text = self._text(info, line, INFO_FONT, FG, 2 * INFO_PAD)
                text.config(bg=CODE_BG)
                text.pack(anchor="w", pady=2)
        self._action = var.get()
        var.trace_add("write", lambda *_: self._action_changed())

    def _build_ack(self, cell: tk.Frame) -> None:
        """Согласие показываем, только пока для выбранного действия его ещё нет."""
        self._ack = tk.BooleanVar(master=self.win, value=False)
        self._ack_check = self._inputs["night_action_ack"] = self._check(cell, self._t["power_ack"], self._ack)
        self._ack_check.config(command=self._ack_changed)
        self._ack_check.pack(anchor="w")
        self._ack_cell = cell

    def _action_changed(self) -> None:
        action = self._vars["night_action"].get()
        if action == self._action:  # нажали на уже выбранное
            return
        self._action = action
        self._ack.set(False)  # согласие относилось к прежнему действию
        self._ack_changed()
        self._show_action()

    def _ack_changed(self) -> None:
        """В форме хранится весь список: прежние согласия и новое."""
        shown = self._shown["night_action_ack"]
        agreed = shown.split()
        if self._ack.get():
            agreed.append(self._vars["night_action"].get())
        self._vars["night_action_ack"].set(" ".join(agreed))

    def _show_action(self) -> None:
        action = self._vars["night_action"].get()
        for name, info in self._infos.items():
            if name == action:
                info.grid()
            else:
                info.grid_remove()
        if action in ACK_ACTIONS and action not in self._shown["night_action_ack"].split():
            self._ack_cell.grid()
        else:
            self._ack_cell.grid_remove()
        label, entry = self._sleep_after
        awake = action == "awake"  # компьютер не засыпает: срок не действует
        entry.config(state="disabled" if awake else "normal")
        label.config(fg=MUTED if awake else FG)
        if awake:  # ждать и отменять нечего
            self._power_note.pack_forget()
        else:
            self._power_note.pack(anchor="w", pady=(8, 0))

    # Программы

    def _build_programs(self, cell: tk.Frame, var: tk.StringVar) -> None:
        t = self._t
        self._text(cell, t["settings_programs_hint"], INFO_FONT, MUTED).pack(anchor="w")
        self._text(cell, t["settings_programs_warn"], INFO_FONT, WARN).pack(anchor="w", pady=(8, 14))
        self._typed = tk.StringVar(master=self.win)
        self._programs = tk.Frame(cell, bg=BG)
        self._programs.pack(fill="x")
        var.trace_add("write", lambda *_: self._show_programs())

    def _names(self) -> list[str]:
        return self._vars["allowed_programs"].get().split("\n") if self._vars["allowed_programs"].get() else []

    def _load_icons(self, names: list[str]) -> None:
        """Читаем разом и один раз за открытие окна: список перерисовывается при каждом изменении."""
        missing = [name for name in names if name not in self._icons]
        if missing and self.on_icons:
            images = self.on_icons(missing, self._icon_px)
            self._icons |= {name: ImageTk.PhotoImage(images[name], master=self.win) if name in images else None for name in missing}

    def _show_programs(self) -> None:
        """Список рисуем заново при каждом изменении; открытая панель добавления при этом закрывается."""
        t, frame = self._t, self._programs
        for child in frame.winfo_children():
            child.destroy()
        self._typed.set("")
        self._panel: tk.Frame | None = None
        self._add_button: tk.Button | None = None
        self._removes: list[tk.Button] = []
        names = self._names()
        self._load_icons(names)
        icon_room = self._icon_px + ICON_GAP
        if not names:
            self._text(frame, t["settings_programs_empty"], SMALL_FONT, FG).pack(anchor="w", pady=(0, 6))
        for name in names:
            row = tk.Frame(frame, bg=BG)
            row.pack(fill="x")
            row.columnconfigure(0, minsize=icon_room)  # без значка имена всё равно стоят в один столбец
            row.columnconfigure(1, weight=1)
            remove = _button(row, t["settings_programs_remove"], lambda name=name: self._remove_program(name))
            self._removes.append(remove)
            remove.grid(row=0, column=2, padx=(16, 0), pady=6)
            if icon := self._icons.get(name):
                tk.Label(row, image=icon, bg=BG, borderwidth=0).grid(row=0, column=0, sticky="w")
            self._text(row, name, SMALL_FONT, FG, icon_room + remove.winfo_reqwidth() + 16).grid(row=0, column=1, sticky="w")
            _rule(row).grid(row=1, column=0, columnspan=3, sticky="ew")
        if len(names) < PROGRAMS_MAX:
            self._add_button = _button(frame, t["settings_programs_add"], self._open_panel)
            self._wrap_later(self._add_button, self._button_room)
            self._add_button.pack(anchor="w", pady=(12, 0))
        else:
            self._text(frame, t["settings_programs_full"].format(max=PROGRAMS_MAX), SMALL_FONT, MUTED).pack(anchor="w", pady=(12, 0))
        self._inputs["allowed_programs"] = self._add_button or self._removes[0]
        self._fit()

    def _remove_program(self, name: str) -> None:
        had_focus = self.win.focus_get() in self._removes
        typed = self._typed.get()
        self._vars["allowed_programs"].set("\n".join(n for n in self._names() if n != name))
        if self._keep_typed(typed):
            return
        if had_focus:  # кнопка с фокусом исчезла: клавиатура остаётся в списке
            self._add_button.focus_set()

    def _keep_typed(self, typed: str) -> bool:
        """Список перерисован, а недописанное имя остаётся в поле."""
        if not typed.strip() or self._add_button is None:
            return False
        self._open_panel()
        self._typed.set(typed)
        return True

    def _pick_program(self, name: str) -> None:
        typed = self._typed.get()
        if self._add_program(name):
            self._keep_typed(typed)

    def _open_panel(self) -> None:
        """Запущенные программы кнопками и поле для имени. Читаем их в момент открытия."""
        t = self._t
        self._add_button.pack_forget()
        panel = self._panel = tk.Frame(self._programs, bg=BG)
        panel.pack(fill="x", pady=(12, 0))
        running = tk.Frame(panel, bg=BG)
        running.pack(fill="x")
        self._text(panel, t["settings_programs_type"], SMALL_FONT, FG).pack(anchor="w", pady=(6, 6))
        line = tk.Frame(panel, bg=BG)
        line.pack(anchor="w")
        entry = self._inputs["allowed_programs"] = _entry(line, self._typed, NAME_CHARS, "left")
        entry.config(borderwidth=6)  # отступ текста от края поля
        entry.pack(side="left", fill="y", padx=(0, 10))
        entry.bind("<Return>", lambda _event: self._add_typed())
        _button(line, t["settings_programs_add"], self._add_typed).pack(side="left")
        entry.focus_set()
        taken = REFUSED_PROGRAMS | {name.lower() for name in self._names()}
        names = sorted({n for n in self.on_programs() if n.lower() not in taken}, key=str.lower) if self.on_programs else []
        self._load_icons(names)
        for column in (0, 1):
            running.columnconfigure(column, weight=1, uniform="running")
        for index, name in enumerate(names):
            button = _button(running, name, lambda name=name: self._pick_program(name))
            button.config(anchor="w", justify="left")
            icon = self._icons.get(name)
            if icon:
                button.config(image=icon, compound="left", padx=ICON_GAP)  # этот же отступ Tk ставит между значком и именем
            self._wrap_later(button, self._button_room + (self._icon_px + ICON_GAP if icon else 0), columns=2)
            button.grid(row=index // 2, column=index % 2, sticky="nsew", padx=(GAP // 2, 0) if index % 2 else (0, GAP // 2), pady=(0, GAP))
        self._fit()
        self.root.after_idle(lambda: panel.winfo_exists() and self._see(panel))

    def _add_typed(self) -> bool:
        """Пустое поле — передумали: панель просто закрывается."""
        if not self._typed.get().strip():
            self._show_programs()
            return True
        return self._add_program(self._typed.get(), typed=True)

    def _add_program(self, name: str, typed: bool = False) -> bool:
        """Проверяет имя та же форма, что и при сохранении: она дописывает .exe, убирает повторы и отказывает. Вписанную программу ещё ищем на компьютере."""
        try:
            names = apply_form({"allowed_programs": "\n".join([*self._names(), name])}, Settings()).allowed_programs
        except FormError as exc:
            self._say(self._t[exc.key].format(**exc.params), WARN)
            return False
        if typed and self.on_find and len(names) > len(self._names()):
            found = self.on_find(names[-1])
            if found == "":
                self._say(self._t["settings_error_program_missing"].format(name=names[-1]), WARN)
                return False
            names = (*names[:-1], found or names[-1])
        self._say("", FG)
        self._vars["allowed_programs"].set("\n".join(names))
        if self._add_button is not None:
            self._add_button.focus_set()
        return True

    # Фон

    def _build_background(self, cell: tk.Frame, field: Field, var: tk.StringVar) -> None:
        self._text(cell, self._t[field.label], SMALL_FONT, FG).pack(anchor="w", pady=(0, 6))
        self._backgrounds = tk.Frame(cell, bg=BG)
        self._backgrounds.pack(anchor="w")
        for name, label in field.options:
            choice = _choice(self._backgrounds, self._t[label], var, name)
            choice.pack(side="left", padx=(0, GAP))
            self._inputs.setdefault(field.name, choice)
        width = round(PREVIEW_WIDTH * self._scale)
        # Рамка заранее нужного размера: пока картинка рисуется, поля под ней не прыгают.
        self._preview_box = tk.Frame(
            cell, bg=BG, width=width, height=round(width * PREVIEW_FROM[1] / PREVIEW_FROM[0]), highlightthickness=1,
            highlightbackground=BUTTON,
        )
        self._preview_box.pack_propagate(False)
        self._preview = tk.Label(self._preview_box, bg=BG, borderwidth=0)
        self._preview.pack(fill="both", expand=True)
        self._preview_for = ""  # какой фон сейчас нарисован
        if self.on_preview is not None:
            self._preview_box.pack(anchor="w", pady=(12, 0))
        self._text(cell, self._t["settings_background_note"], HINT_FONT, MUTED).pack(anchor="w", pady=(8, 0))
        var.trace_add("write", lambda *_: self._plan_preview())

    def _plan_preview(self) -> None:
        """Рисуем, только когда образец виден, и после самой вкладки: окно открывается сразу, а ошибка рисунка его не закроет."""
        if self.on_preview is not None and self._tab.get() == "settings_tab_general":
            label = self._preview
            self.root.after_idle(lambda: label.winfo_exists() and self._draw_preview())

    def _draw_preview(self) -> None:
        name = self._vars["lock_background"].get()
        if name == self._preview_for:
            return
        self._preview_for = name
        picture = self.on_preview(name, *PREVIEW_FROM)
        if picture is None:
            self._preview.config(image="")
            self._preview.image = None
            return
        size = (self._preview_box.winfo_reqwidth() - 2, self._preview_box.winfo_reqheight() - 2)
        self._preview.image = ImageTk.PhotoImage(picture.resize(size, Image.Resampling.LANCZOS), master=self.win)  # ссылку держит подпись
        self._preview.config(image=self._preview.image)

    # Ключ на флешке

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
        self._wrap_later(self._key_button, self._button_room)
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
            self._text(self._drives, self._t["settings_no_drives"], SMALL_FONT, MUTED).pack(anchor="w")
        for root, name in drives:  # обычный список выбора: синяя в разделе только кнопка записи
            radio = self._radio(self._drives, name, self._drive, root)
            radio.config(command=self._disarm)
            radio.pack(anchor="w", pady=2)
        self._fit()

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
        setup = status["note"] == self._t["settings_apply_note_setup"]  # первая настройка: об этом говорим на каждой вкладке
        _optional(self._setup_note, status["note"] if setup else "")
        _optional(self._note, "" if setup else status["note"])
        hibernate = status.get("hibernate", True)
        self._actions["hibernate"].config(state="normal" if hibernate else "disabled")
        if hibernate:
            self._hibernate_off.grid_remove()
        else:
            self._hibernate_off.grid()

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
            if name not in KEPT_BY_DEFAULTS:
                var.set(self._default_values[name])

    def _save(self, replace_broken: bool = False) -> None:
        self._disarm()
        if self._typed.get().strip() and not self._add_typed():  # имя вписали, но не нажали «Добавить»
            self._open_tab("allowed_programs")
            return
        edits = self._edits()
        if self._vars["night_action"].get() == "awake" and "sleep_after_min" in edits:
            try:
                apply_form({"sleep_after_min": edits["sleep_after_min"]}, Settings())
            except FormError:
                del edits["sleep_after_min"]  # поле выключено: ошибку в нём не исправить
        saved, message, broken = self.on_save(edits, self._language.get(), replace_broken)
        if saved:
            self._rebuild()
        self._say(message, FG if saved else WARN)
        if broken:  # повреждённый файл заменяем только отдельной кнопкой, после этого сообщения
            self._replace_button.grid()
        else:
            self._replace_button.grid_remove()
            if not saved:
                self._open_tab(self._wrong_field(edits, message))

    def _wrong_field(self, edits: dict, message: str) -> str | None:
        """on_save отдаёт только текст. Поле с неверным значением форма находит и без действующих настроек,
        остальные её ошибки узнаём по тексту. None — ошибка не в поле: файл занят и тому подобное."""
        for name, key in FIELD_OF_ERROR.items():
            if message == self._t[key]:
                return name
        for name, value in edits.items():
            try:
                apply_form({name: value}, replace(Settings(), night_action_ack=ACK_ACTIONS))
            except FormError as exc:
                if "field" in exc.params:
                    return name
        return None

    def _open_tab(self, name: str | None) -> None:
        """Вкладка поля и фокус в нём."""
        if name is None:
            return
        if self._tab.get() != self._tab_of[name]:
            self._tab.set(self._tab_of[name])
            self._show_tab()
        self.win.update_idletasks()  # поле уже на своём месте: по нему считается прокрутка
        widget = self._inputs[name]
        widget.focus_set()
        if isinstance(widget, tk.Entry):
            widget.selection_range(0, "end")
        self._see(widget)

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
        """После сохранения: значения из файла и, если сменили, новый язык. Окно, вкладка и прокрутка остаются на месте."""
        tab, top = self._tab.get(), self._canvas.yview()[0]
        for child in self.win.winfo_children():
            child.destroy()
        self._fill(self.view(), tab)
        self.win.update_idletasks()
        width = max(self.win.winfo_width(), self._limit_width())
        self.win.geometry(f"{width}x{self.win.winfo_height()}")
        self.win.update_idletasks()
        self._canvas.yview_moveto(top)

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
        """Уже этого окно не сжать: вкладки, кнопки внизу и ряды выбора перестали бы помещаться."""
        rows = [row.winfo_reqwidth() + 2 * PAD_X for row in (self._languages, self._backgrounds)]
        width = max(self._header.winfo_reqwidth(), self._footer.winfo_reqwidth(), *rows) + self._scroll.winfo_reqwidth()
        width = max(MIN_SIZE[0], width)
        self.win.minsize(width, MIN_SIZE[1])
        return width

    def _place(self) -> None:
        """Окно по самой высокой вкладке, чтобы при переходах оно не прыгало, но не выше MAX_HEIGHT экрана, и по центру.
        Что не влезло, прокручивается."""
        win = self.win
        win.update_idletasks()
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        width = min(self._limit_width(), screen_w)
        self._width = width - self._scroll.winfo_reqwidth()
        self._fit()  # переносы строк меняют высоту
        win.update_idletasks()
        pages = [page.winfo_reqheight() for page in self._pages.values()]
        page = self._pages[self._tab.get()].winfo_reqheight()
        height = self._header.winfo_reqheight() + self._body.winfo_reqheight() - page + max(pages) + self._footer.winfo_reqheight()
        height = min(height, int(screen_h * MAX_HEIGHT))
        win.geometry(f"{width}x{height}+{max(0, (screen_w - width) // 2)}+{max(0, (screen_h - height) // 3)}")

    def _fit_width(self, canvas: tk.Canvas, item: int, width: int) -> None:
        """Содержимое занимает ширину окна, подписи переносятся внутри неё."""
        canvas.itemconfigure(item, width=width)
        self._width = width
        self._fit()

    def _fit(self) -> None:
        self._wrapped = [entry for entry in self._wrapped if entry[0].winfo_exists()]  # строки списков рисуются заново
        if self._width:  # окно уже показано
            for widget, room, columns in self._wrapped:
                widget.config(wraplength=max(120, (self._width - 2 * PAD_X - GAP * (columns - 1)) // columns - room))

    def _show_scroll(self, first: str, last: str) -> None:
        """Полоса видна, только когда есть что прокручивать."""
        self._scroll.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self._scroll.pack_forget()
        else:
            self._scroll.pack(fill="y", expand=True)

    def _wheel(self, event: tk.Event) -> None:
        if self._body.winfo_height() > self._canvas.winfo_height():  # короткую вкладку колесо не сдвигает
            self._canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _see(self, widget: tk.Widget) -> None:
        """Поле, на которое перешли клавишей Tab, прокручиваем в видимую часть."""
        if not str(widget).startswith(f"{self._body}."):  # вкладки и кнопки внизу видны всегда
            return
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

    def _check(self, frame: tk.Frame, text: str, variable: tk.BooleanVar) -> tk.Checkbutton:
        check = tk.Checkbutton(
            frame, text=text, variable=variable, font=SMALL_FONT, fg=FG, bg=BG, activeforeground=FG, activebackground=BG,
            selectcolor=CODE_BG, highlightthickness=0, justify="left", anchor="w", padx=0,
        )
        self._wrap_later(check, round(CHECK_ROOM * self._scale))
        return check

    def _radio(self, frame: tk.Frame, text: str, variable: tk.StringVar, value: str) -> tk.Radiobutton:
        radio = tk.Radiobutton(
            frame, text=text, variable=variable, value=value, font=SMALL_FONT, fg=FG, bg=BG, activeforeground=FG,
            activebackground=BG, disabledforeground=MUTED, selectcolor=CODE_BG, highlightthickness=0, justify="left",
            anchor="w", padx=0, pady=0,
        )
        self._wrap_later(radio, round(CHECK_ROOM * self._scale))
        return radio

    def _heading(self, body: tk.Frame, text: str) -> None:
        if body.winfo_children():  # над первым разделом черта уже есть: под вкладками
            _rule(body).pack(fill="x", pady=(18, 12))
        self._text(body, text, HEAD_FONT, FG).pack(anchor="w", pady=(0, 6))

    def _text(self, frame: tk.Frame, text: str, font: tuple, fg: str, room: int = 0) -> tk.Label:
        label = tk.Label(frame, text=text, font=font, fg=fg, bg=BG, justify="left", anchor="w")
        self._wrap_later(label, room + LABEL_ROOM)
        return label

    def _wrap_later(self, widget: tk.Widget, room: int, columns: int = 1) -> None:
        widget.config(wraplength=round(LABEL_WIDTH * self._scale) // columns)
        self._wrapped.append((widget, room, columns))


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


def _entry(frame: tk.Frame, variable: tk.StringVar, chars: int, justify: str) -> tk.Entry:
    return tk.Entry(
        frame, textvariable=variable, width=chars, font=SMALL_FONT, justify=justify, bg=CODE_BG, fg=FG, insertbackground=FG,
        disabledbackground=BG, disabledforeground=MUTED, relief="flat",
    )


def _choice(
    frame: tk.Frame, text: str, variable: tk.StringVar, value: str, command: Callable[[], None] | None = None
) -> tk.Radiobutton:
    """Выбор одного из нескольких в виде кнопок: выбранная синяя."""
    choice = tk.Radiobutton(
        frame, text=text, variable=variable, value=value, indicatoron=False, font=SMALL_FONT, bg=BUTTON, fg=FG,
        selectcolor=ACCENT, activebackground=BUTTON_ACTIVE, activeforeground=FG, relief="flat", offrelief="flat",
        overrelief="flat", borderwidth=0, padx=14, pady=6, command=command or "",
    )
    return round_corners(choice)
