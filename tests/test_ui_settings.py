"""Окно настроек: помещается на экран на всех языках и масштабах Windows, сохраняет только изменённое,
замену старого ключа и повреждённого файла переспрашивает."""

import tkinter as tk
from tkinter import ttk

import pytest

from app import settings_form, winapi
from app.config import Settings
from app.texts import TEXTS
from app.ui_lock import BG
from app.ui_settings import SettingsWindow

SCALES = [96 / 72, 120 / 72, 144 / 72]  # масштаб Windows 100 %, 125 %, 150 %
DRIVES = [("E:\\", "E:  KINGSTON")]


class App:
    """Вместо Runtime: тексты выбранного языка, значения полей и запись вызовов."""

    def __init__(self, language="ru", **status):
        self.language = language
        self.settings = Settings()
        self.status = status
        self.broken = ""
        self.results = []  # что вернёт on_save: по очереди, пока не кончатся
        self.saved = []
        self.keys = []

    def state(self):
        t = TEXTS[self.language]
        return {
            "drives": list(DRIVES),
            "key_present": False,
            "key_blocked": "",
            "clock": t["settings_clock"].format(now="00:30", offset="UTC+2"),
            "note": t["settings_apply_note"].format(morning="08:00"),
            **self.status,
        }

    def view(self):
        return {
            "texts": TEXTS[self.language],
            "language": self.language,
            "values": settings_form.form_values(self.settings),
            "defaults": settings_form.form_values(Settings()),
            "broken": self.broken,
            "banner": "",
            "status": self.state(),
        }

    def save(self, edits, language, replace_broken):
        self.saved.append((edits, language, replace_broken))
        if self.results:
            return self.results.pop(0)
        self.language = language
        self.settings = settings_form.apply_form(edits, self.settings)
        return True, TEXTS[language]["settings_saved"], False

    def key(self, drive):
        self.keys.append(drive)
        return True, "ключ записан"


@pytest.fixture
def window(root, monkeypatch):
    monkeypatch.setattr(winapi, "foreground", lambda hwnd: None)  # тесты не забирают фокус у других окон
    monkeypatch.setattr(tk.Toplevel, "focus_force", lambda self: None, raising=False)
    opened = []

    def open_with(app=None, scale=SCALES[1]):
        root.tk.call("tk", "scaling", scale)
        app = app or App()
        sw = SettingsWindow(root, view=app.view, on_save=app.save, on_key=app.key)
        sw.open()
        root.update()
        opened.append(sw)
        return sw, app

    yield open_with
    for sw in opened:
        sw.close()


def descendants(widget, cls):
    for child in widget.winfo_children():
        if isinstance(child, cls):
            yield child
        yield from descendants(child, cls)


def entry(sw, name):
    var = str(sw._vars[name])
    return next(e for e in descendants(sw.win, tk.Entry) if str(e.cget("textvariable")) == var)


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
@pytest.mark.parametrize("scale", SCALES)
def test_window_fits_the_screen(root, window, language, scale):
    sw, _ = window(App(language), scale)
    screen_h = root.winfo_screenheight()
    assert sw.win.winfo_height() <= screen_h * 0.86
    assert sw.win.winfo_rooty() + sw.win.winfo_height() <= screen_h
    assert sw._save_button.winfo_ismapped()
    assert sw._save_button.winfo_rooty() + sw._save_button.winfo_height() <= screen_h


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
def test_narrowest_window_does_not_clip(root, window, language):
    sw, app = window(App(language, key_present=True), SCALES[2])
    sw._say(TEXTS[language]["settings_file_broken"].format(error="x" * 40), "red")
    sw._replace_button.grid()
    sw._key_button.invoke()  # длинная подпись «нажми ещё раз»
    sw.win.geometry("100x420+0+0")  # окно само не даст сжать себя уже минимума
    root.update()
    right = sw.win.winfo_rootx() + sw.win.winfo_width()
    row = sorted(sw._save_button.master.winfo_children(), key=lambda w: w.winfo_rootx())
    assert all(a.winfo_rootx() + a.winfo_width() < b.winfo_rootx() for a, b in zip(row, row[1:]))  # кнопки внизу не слипаются
    widgets = [w for w in descendants(sw.win, (tk.Label, tk.Checkbutton, tk.Button, tk.Radiobutton, tk.Entry)) if w.winfo_ismapped()]
    assert widgets
    for widget in widgets:
        assert widget.winfo_rootx() + widget.winfo_width() <= right, widget.cget("text") if "text" in widget.keys() else widget


def test_fields_show_values_and_only_changes_are_saved(root, window):
    sw, app = window()
    assert entry(sw, "break_interval_min").get() == "30"  # умолчание App — Settings()
    sw._vars["break_interval_min"].set("45")
    sw._vars["break_presence"].set(False)
    sw._vars["night_time"].set("02:00 ")  # пробел не считается изменением
    sw._save_button.invoke()
    assert app.saved == [({"break_interval_min": "45", "break_presence": False}, "ru", False)]
    root.update()
    assert entry(sw, "break_interval_min").get() == "45"  # окно перестроено из сохранённого
    assert sw._message.cget("text") == TEXTS["ru"]["settings_saved"]


def test_language_changes_the_window_after_saving(root, window):
    sw, app = window()
    sw._language.set("en")
    sw._save_button.invoke()
    root.update()
    assert app.saved == [({}, "en", False)]
    assert sw.win.title().startswith(TEXTS["en"]["settings_title"])
    assert sw._save_button.cget("text") == TEXTS["en"]["settings_save"]


def test_defaults_button_fills_defaults_without_saving(window):
    sw, app = window()
    sw._vars["snooze_min"].set("3")
    sw._vars["ai_mode_enabled"].set(False)
    sw._defaults()
    assert (sw._vars["snooze_min"].get(), sw._vars["ai_mode_enabled"].get()) == ("10", True)
    assert app.saved == []


def test_broken_file_is_replaced_only_by_the_second_button(root, window):
    sw, app = window()
    app.results = [(False, "файл повреждён", True)]
    sw._save_button.invoke()
    root.update()
    assert sw._replace_button.winfo_ismapped()
    assert sw._message.cget("text") == "файл повреждён"
    sw._replace_button.invoke()
    root.update()
    assert [replace for _, _, replace in app.saved] == [False, True]
    assert not sw._replace_button.winfo_ismapped()


def test_error_keeps_the_typed_values(root, window):
    sw, app = window()
    app.results = [(False, "ошибка в поле", False)]
    sw._vars["unlock_min"].set("999")
    sw._save_button.invoke()
    assert sw._vars["unlock_min"].get() == "999"
    assert sw._message.cget("text") == "ошибка в поле"


def test_first_key_is_written_at_once(window):
    sw, app = window()
    sw._key_button.invoke()
    assert app.keys == ["E:\\"]
    assert sw._key_result.cget("text") == "ключ записан"


def test_replacing_a_key_needs_a_second_click(window):
    sw, app = window(App(key_present=True))
    sw._key_button.invoke()
    assert app.keys == []
    assert sw._key_button.cget("text") == TEXTS["ru"]["settings_key_confirm"]
    sw._key_button.invoke()
    assert app.keys == ["E:\\"]
    assert sw._key_button.cget("text") == TEXTS["ru"]["settings_make_key"]


def test_drives_and_night_are_followed_while_open(root, window):
    sw, app = window(App(drives=[]))
    assert str(sw._key_button.cget("state")) == "disabled"
    app.status = {}
    sw.refresh(app.state)
    assert str(sw._key_button.cget("state")) == "normal"
    assert sw._drive.get() == "E:\\"
    app.status = {"key_blocked": "ночью нельзя"}
    sw.refresh(app.state)
    root.update()
    assert str(sw._key_button.cget("state")) == "disabled"
    assert sw._key_note.winfo_ismapped()


def test_scrollbar_uses_the_window_colours(window):
    sw, _ = window()
    scroll = next(descendants(sw.win, ttk.Scrollbar))
    assert ttk.Style(sw.win).lookup(str(scroll.cget("style")), "troughcolor") == BG


def test_escape_closes_the_window(root, window):
    sw, _ = window()
    sw.win.event_generate("<Escape>")
    root.update()
    assert sw.win is None
    sw.refresh(lambda: pytest.fail("закрытое окно статус не запрашивает"))
