"""Блокирующие окна: перерыв на воду и ночная блокировка. По одному окну на каждый монитор."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import TYPE_CHECKING

from . import winapi
from .ui_button import round_corners

if TYPE_CHECKING:
    from PIL import Image, ImageTk

BG = "#15171c"
FG = "#e9e9ec"
MUTED = "#9aa1ac"
WARN = "#f0b060"
BUTTON = "#2d3440"
BUTTON_ACTIVE = "#3b4555"
ACCENT = "#3a7bd5"  # главное действие и знак: спокойный синий
LOGO_OVERSAMPLE = 8  # во столько раз крупнее рисуем часы перед уменьшением
ACCENT_ACTIVE = "#4d8ae0"
ON_ACCENT = "#ffffff"  # текст на синей кнопке
LINE = "#262b35"  # тонкие разделители между блоками
CODE_BG = "#1e2229"
DARK_BG = "#07080a"  # тёмный вид режима «ИИ»: спокойный экран без яркого света
DARK_CODE_BG = "#101216"
TITLE_FONT = ("Segoe UI", 36, "bold")
TEXT_FONT = ("Segoe UI", 18)
SMALL_FONT = ("Segoe UI", 13)
BRAND_FONT = ("Segoe UI", 12, "bold")  # название программы рядом со знаком: в отчёте и настройках одинаковое
CODE_FONT = ("Consolas", 24, "bold")
COMPACT_TITLE_FONT = ("Segoe UI", 24, "bold")
ROW_PAD = {"break": 12, "night": 10}  # отступ сверху и снизу каждой строки
COMPACT_PAD = 2
SCREEN_MARGIN = 40  # содержимое выше монитора минус этот запас — сжатый вид
WRAP = 1100
POWER_WRAP = 520  # в пикселях при 96 DPI: длинный отказ с кнопкой рядом остаётся не шире поля кода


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
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.on_water = on_water
        self.on_snooze = on_snooze
        self.on_code = on_code
        self.on_key = on_key  # «Разблокировать флешкой»: возвращает текст для строки сообщения, '' — открыто
        self.on_cancel = on_cancel  # «Отменить на эту ночь»: ночное действие с компьютером
        self.mode: str | None = None
        self._wins: list[tuple[tk.Toplevel, dict]] = []
        self._rects: list[tuple[int, int, int, int]] = []  # прямоугольник монитора для каждого окна из _wins
        self._compact: set[tk.Toplevel] = set()  # окна в сжатом виде: обратно не возвращаются до hide(), чтобы экран не прыгал
        self._painted: dict[tk.Toplevel, tuple[str, tuple[int, int]]] = {}  # имя фона и место под виджеты, для которых он нарисован
        self._backs: dict[tk.Toplevel, tk.Label] = {}
        self._photos: dict[tuple, ImageTk.PhotoImage] = {}  # Tk не держит ссылку на картинку; у одинаковых мониторов она одна
        self._view: dict = {}
        self._after: str | None = None
        self._entry: tk.Entry | None = None
        self._dark = False
        self._coded = False  # на экране перерыва есть поле кода: полная блокировка, которую сегодня уже открывали
        if on_test_exit is not None:
            root.bind_all("<Control-Shift-F12>", lambda _event: on_test_exit())

    def show(self, mode: str, view: dict) -> None:
        dark = mode == "night" and bool(view.get("ai_view"))  # режим «ИИ» — та же ночная блокировка, другой вид
        coded = mode == "break" and bool(view.get("code"))
        rects = winapi.monitor_rects()
        fresh = self.mode != mode or self._dark != dark or (coded and not self._coded)
        building = fresh or any(rect not in self._rects for rect in rects)
        try:
            if fresh:
                self.hide()
                self.mode = mode
                self._dark = dark
                self._coded = coded
                self._build(mode, rects)
            else:
                for rect in rects:  # монитор подключили при показанной блокировке: окно только для него
                    if rect not in self._rects:
                        self._add_window(mode, rect)
            self._view = view
            update = _update_break if mode == "break" else _update_night
            for (win, w), rect in zip(self._wins, self._rects):
                update(w, view)
                if win not in self._compact and _content_size(w, ROW_PAD[mode])[1] > rect[3] - SCREEN_MARGIN:
                    self._compact.add(win)
                    _make_compact(w, title=not dark)
                    update(w, view)  # новый отступ вернул на экран и скрытые строки
        except Exception:
            if building:  # недостроенных окон не оставляем: следующий show() построит всё заново, вместе с фокусом
                self.hide()
            raise

    def paint(self, name: str) -> None:
        """Рисует фон под виджетами. Вызывается каждую секунду, но рисует только новое: другой фон, новый монитор
        или содержимое, которое переросло своё место. Ошибка рисования уходит наружу один раз, экран остаётся ровным."""
        if self._dark:
            name = "plain"  # спокойный вид режима «ИИ» всегда без рисунка
        jobs = []
        for (win, w), rect in zip(self._wins, self._rects):
            pad = COMPACT_PAD if win in self._compact else ROW_PAD[self.mode]
            zone = _content_size(w, pad, reserve=True)
            done, had = self._painted.get(win, ("plain", (0, 0)))
            if done == name and (name == "plain" or (zone[0] <= had[0] and zone[1] <= had[1])):
                continue
            if done == name:
                zone = max(zone[0], had[0]), max(zone[1], had[1])  # место только растёт: рисунок не дёргается туда и обратно
            self._painted[win] = (name, zone)  # до рисования: сбой не повторяется каждую секунду
            jobs.append((win, rect[2:], zone))
        if not jobs:
            return
        try:
            for win, size, zone in jobs:
                self._set_back(win, None if name == "plain" else self._photo(name, size, zone))
        except Exception:
            for win, _size, _zone in jobs:
                self._set_back(win, None)
            raise
        finally:
            used = {(done, rect[2:], zone) for (win, _), rect in zip(self._wins, self._rects) if win in self._painted for done, zone in [self._painted[win]]}
            self._photos = {key: photo for key, photo in self._photos.items() if key in used}

    def _photo(self, name: str, size: tuple[int, int], zone: tuple[int, int]) -> ImageTk.PhotoImage:
        # Импорт здесь, а не вверху: backdrop берёт цвета из этого модуля, а сбой Pillow не должен мешать блокировке.
        from PIL import ImageTk

        from . import backdrop

        key = (name, size, zone)
        if key not in self._photos:
            image = backdrop.render(name, self.mode, *size, _scale(self.root), zone)
            self._photos[key] = ImageTk.PhotoImage(image, master=self.root)
        return self._photos[key]

    def _set_back(self, win: tk.Toplevel, photo: ImageTk.PhotoImage | None) -> None:
        back = self._backs.get(win)
        if photo is None:
            if back is not None:
                self._backs.pop(win).destroy()
        elif back is not None:
            back.config(image=photo)
        else:
            back = self._backs[win] = tk.Label(win, image=photo, bg=BG, bd=0, highlightthickness=0, padx=0, pady=0)
            back.place(relwidth=1, relheight=1)
            back.lower()  # под содержимое

    def hide(self) -> None:
        if self._after is not None:
            self.root.after_cancel(self._after)
            self._after = None
        for win, _ in self._wins:
            win.destroy()
        self._wins = []
        self._rects = []
        self._compact = set()
        self._painted = {}
        self._backs = {}
        self._photos = {}  # после окон: Label до конца держит имя картинки
        self._entry = None
        self.mode = None

    def _build(self, mode: str, rects: list[tuple[int, int, int, int]]) -> None:
        rects = rects or [(0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())]
        for rect in rects:
            self._add_window(mode, rect)
        self._after = self.root.after(1000, self._keep_front)
        if self._wins and "entry" in self._wins[0][1]:
            self._entry = self._wins[0][1]["entry"]
            self._entry.focus_force()

    def _add_window(self, mode: str, rect: tuple[int, int, int, int]) -> None:
        """Окно на один монитор. Таймер и фокус здесь не трогаем: их ведут _build и _keep_front."""
        x, y, width, height = rect
        bg = DARK_BG if self._dark else BG
        win = tk.Toplevel(self.root)
        widgets: dict = {}
        self._wins.append((win, widgets))  # сразу: если дальше случится ошибка, hide() уберёт и это окно
        self._rects.append(rect)
        win.overrideredirect(True)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.configure(bg=bg)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, bg=bg)
        frame.pack(expand=True)
        widgets.update(self._break_widgets(frame) if mode == "break" else self._night_widgets(frame))
        if width - SCREEN_MARGIN < WRAP:  # узкий или повёрнутый монитор: строки переносятся, а не обрезаются
            for widget in widgets.values():
                if isinstance(widget, tk.Label):
                    widget.config(wraplength=min(int(str(widget.cget("wraplength"))), max(1, width - SCREEN_MARGIN)))

    def _keep_front(self) -> None:
        self._after = self.root.after(1000, self._keep_front)
        for win, _ in self._wins:
            win.attributes("-topmost", True)
            win.lift()
        if self._wins:
            win = self._wins[0][0]
            winapi.foreground(int(win.wm_frame(), 16))
            if self._entry is not None and self._entry.winfo_manager():  # поле на экране
                focused = self.root.focus_get()
                on_button = isinstance(focused, tk.Button) and focused.winfo_toplevel() is win and focused.winfo_ismapped()
                if focused is not self._entry and not on_button:  # до кнопки дошли клавишей Tab: не отбираем
                    self._entry.focus_force()
            else:
                win.focus_force()

    def _break_widgets(self, frame: tk.Frame) -> dict:
        w = {
            "logo": logo(frame, BG, size=56),
            "title": _label(frame, TITLE_FONT, FG),
            "move": _label(frame, TEXT_FONT, FG),  # одно движение для разминки
            "countdown": _label(frame, TEXT_FONT, MUTED),
            "water": _button(frame, self.on_water, primary=True),
            "snooze": _button(frame, self.on_snooze),
            "note": _label(frame, SMALL_FONT, MUTED),  # полная блокировка: как открыть её раньше срока
        }
        if self._coded:
            w |= {
                "code": _label(frame, CODE_FONT, FG),
                "code_timer": _label(frame, SMALL_FONT, WARN),
                "hint": _label(frame, SMALL_FONT, MUTED),
                "entry": _entry(frame),
                "actions": tk.Frame(frame, bg=BG),
                "message": _label(frame, SMALL_FONT, WARN),
            }
            w["entry"].bind("<FocusIn>", lambda _event: setattr(self, "_entry", w["entry"]))
            w["entry"].bind("<Return>", lambda _event: self._submit(w["entry"], w["message"]))
        w["banner"] = _label(frame, SMALL_FONT, MUTED)
        for row, name in enumerate(w):
            w[name].grid(row=row, column=0, pady=ROW_PAD["break"])
        if self._coded:  # как ночью: «Проверить код» справа, «Разблокировать флешкой» слева
            w["key"] = _button(w["actions"], lambda: self._key_click(w["message"]))
            w["check"] = _button(w["actions"], lambda: self._submit(w["entry"], w["message"]))
            w["key"].grid(row=0, column=0, padx=8)
            w["check"].grid(row=0, column=1, padx=8)
        return w

    def _night_widgets(self, frame: tk.Frame) -> dict:
        bg = DARK_BG if self._dark else BG
        w = {
            "logo": logo(frame, bg, size=56),
            "title": _label(frame, TEXT_FONT if self._dark else TITLE_FONT, FG, bg),
            "now": _label(frame, TEXT_FONT, MUTED, bg),
            "power": tk.Frame(frame, bg=bg),  # что будет с компьютером и «Отменить на эту ночь»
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
            w[name].grid(row=row, column=0, pady=ROW_PAD["night"])
        button.grid(row=0, column=1, padx=8)  # в строке кнопок «Проверить код» справа, «Разблокировать флешкой» слева
        key_button.grid(row=0, column=0, padx=8)
        w["button"], w["key_button"] = button, key_button
        power_text = _label(w["power"], SMALL_FONT, FG, bg)
        power_text.config(wraplength=round(POWER_WRAP * _scale(frame)))
        power_button = _button(w["power"], self._cancel_click)
        power_button.config(font=SMALL_FONT, padx=16, pady=4)  # меньше кнопок кода: отмена не главное действие экрана
        power_text.grid(row=0, column=0, padx=8)
        power_button.grid(row=0, column=1, padx=8)
        w["power_text"], w["power_button"] = power_text, power_button
        return w

    def _submit(self, entry: tk.Entry, message: tk.Label) -> None:
        text = entry.get()
        entry.delete(0, "end")
        message.config(text=self.on_code(text))

    def _key_click(self, message: tk.Label) -> None:
        if self.on_key is not None:
            message.config(text=self.on_key())

    def _cancel_click(self) -> None:
        if self.on_cancel is not None:
            self.on_cancel()


def _label(frame: tk.Frame, font: tuple, fg: str, bg: str = BG) -> tk.Label:
    return tk.Label(frame, font=font, fg=fg, bg=bg, wraplength=WRAP, justify="center")


def _scale(widget: tk.Misc) -> float:
    """Масштаб Windows, как у шрифтов: 1.0 — 96 DPI."""
    return float(widget.tk.call("tk", "scaling")) * 72 / 96


def logo(frame: tk.Frame, bg: str, size: int = 40) -> tk.Canvas:
    """Знак: часы со стрелками, без символа паузы. Файл-картинка не нужен. size — в пикселях при 96 DPI."""
    px = round(size * _scale(frame))
    canvas = tk.Canvas(frame, width=px, height=px, bg=bg, highlightthickness=0)
    inset = px * 0.06
    hand = max(2, round(px / 12))
    mid = px / 2
    try:
        from PIL import ImageTk

        canvas.image = ImageTk.PhotoImage(_smooth_logo(px, inset, hand), master=frame)  # ссылку держит холст
        canvas.create_image(0, 0, image=canvas.image, anchor="nw")
        return canvas
    except Exception:  # знак — украшение: без Pillow блокировка всё равно появляется, а часы рисуем линиями без сглаживания
        canvas.delete("all")
    canvas.create_oval(inset, inset, px - inset, px - inset, outline=ACCENT, width=hand)
    canvas.create_line(mid, mid, mid, px * 0.24, fill=ACCENT, width=hand, capstyle="round")
    canvas.create_line(mid, mid, px * 0.70, mid + px * 0.08, fill=ACCENT, width=hand, capstyle="round")
    canvas.create_oval(mid - hand, mid - hand, mid + hand, mid + hand, fill=ACCENT, outline="")
    return canvas


def _smooth_logo(px: int, inset: float, hand: int) -> Image.Image:
    """Те же часы крупнее, потом уменьшаем: у линий Tk сглаживания нет."""
    from PIL import Image, ImageDraw

    k = LOGO_OVERSAMPLE
    image = Image.new("RGBA", (px * k, px * k), ACCENT + "00")  # прозрачный того же цвета: по краю не темнеет
    draw = ImageDraw.Draw(image)
    mid, width = px * k / 2, hand * k

    def dot(x: float, y: float, radius: float) -> None:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=ACCENT)

    edge = inset * k - width / 2  # у Tk обводка идёт по обе стороны линии, у Pillow — внутрь
    draw.ellipse((edge, edge, px * k - edge, px * k - edge), outline=ACCENT, width=width)
    for x, y in ((mid, px * k * 0.24), (px * k * 0.70, mid + px * k * 0.08)):
        draw.line((mid, mid, x, y), fill=ACCENT, width=width)
        dot(x, y, width / 2)
    dot(mid, mid, width)
    return image.resize((px, px), Image.Resampling.LANCZOS)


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


def _content_size(w: dict, pad: int, reserve: bool = False) -> tuple[int, int]:
    """Ширина и высота столбца строк. Считаем сами: размер рамки Tk узнаёт только после показа окна, и экран мелькнул бы
    в обычном виде. reserve — вместе со строками, которые могут появиться позже: код с флешки, кнопки. Строку «wait»
    с ними не складываем: она видна вместо кодов. Баннер — редкость, на него место вырастет само."""

    def cell(widget: tk.Widget) -> tuple[int, int]:
        if not isinstance(widget, tk.Frame):
            return widget.winfo_reqwidth(), widget.winfo_reqheight()
        inner = widget.winfo_children() if reserve else widget.grid_slaves()
        gaps = sum(2 * int(str(x.grid_info().get("padx", 0))) for x in inner)
        return sum(x.winfo_reqwidth() for x in inner) + gaps, max((x.winfo_reqheight() for x in inner), default=0)

    def column(names: list[str]) -> tuple[int, int]:
        cells = [cell(w[name]) for name in names]
        return max(width for width, _ in cells), sum(height + 2 * pad for _, height in cells)

    rows = [name for name, widget in w.items() if widget.master is w["title"].master]
    visible = [name for name in rows if w[name].winfo_manager()]
    now = column(visible)
    if not reserve:
        return now
    later = column([name for name in rows if name != "wait" and (name != "banner" or name in visible)])
    return max(now[0], later[0]), max(now[1], later[1])


def _make_compact(w: dict, title: bool) -> None:
    """Сжатый вид для низкого экрана. title — уменьшить и заголовок: в тёмном виде он и так мелкий."""
    for widget in w.values():
        if widget.master is w["title"].master:
            widget.grid_configure(pady=COMPACT_PAD)
    if title:
        w["title"].config(font=COMPACT_TITLE_FONT)


def _update_break(w: dict, view: dict) -> None:
    w["title"].config(text=view["title"])
    w["move"].config(text=view.get("move", ""))
    _toggle(w["move"], bool(view.get("move")))
    w["countdown"].config(text=view["countdown"])
    enabled = bool(view["water_enabled"])  # пока кнопка заблокирована, она серая, а не синяя с плохим текстом
    w["water"].config(text=view["water_text"], state="normal" if enabled else "disabled", bg=ACCENT if enabled else BUTTON)
    _toggle(w["water"], bool(view["water_text"]))  # полная блокировка открывается сама: о воде спросит карточка
    w["snooze"].config(text=view["snooze"] or "")
    _toggle(w["snooze"], bool(view["snooze"]))
    w["note"].config(text=view.get("note", ""))
    _toggle(w["note"], bool(view.get("note")))
    if "code" in w:
        for name in ("code", "code_timer", "hint", "check", "key"):
            w[name].config(text=view.get(name, ""))
        for name in ("code", "code_timer", "hint", "entry", "actions", "message"):
            _toggle(w[name], bool(view.get("code")))
        _toggle(w["key"], bool(view.get("key")))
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
    power = "" if dark else view.get("power", "")
    cancel = "" if dark else view.get("power_button", "")
    w["power_text"].config(text=power)
    w["power_button"].config(text=cancel)
    _toggle(w["power_text"], bool(power))
    _toggle(w["power_button"], bool(cancel))
    _toggle(w["power"], bool(power or cancel))
    _toggle(w["hint"], typing and not dark)
    _toggle(w["button"], typing and not dark)
    key_shown = not waiting and bool(view["key_button"])  # флешка в порту и разблокировки на эту ночь есть
    _toggle(w["key_button"], key_shown)
    _toggle(w["actions"], (typing and not dark) or key_shown)
    _toggle(w["message"], typing)
    _toggle(w["wait"], waiting)
    _toggle(w["banner"], bool(view["banner"]))
    w["entry"].config(state="normal")
