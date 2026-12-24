"""Окно настроек: помещается на экран на всех языках и масштабах Windows, сохраняет только изменённое,
замену старого ключа и повреждённого файла переспрашивает. Несохранённое переживает блокировку."""

import ast
import re
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk

import pytest
from PIL import Image

from app import settings_form, winapi
from app.config import Settings
from app.texts import TEXTS
from app.ui_lock import BG
from app.ui_settings import PREVIEW_FROM, SettingsWindow

SCALES = [96 / 72, 120 / 72, 144 / 72, 192 / 72]  # масштаб Windows 100 %, 125 %, 150 %, 200 %
TABS = [key for key, _ in settings_form.TABS]
RU = TEXTS["ru"]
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
        self.running = ["Zoom.exe", "explorer.exe", "chrome.exe"]
        self.previews = []
        self.icons = {}
        self.icon_calls = []
        self.found = {}  # что ответит поиск программы; о других именах он не знает ничего

    def state(self):
        t = TEXTS[self.language]
        return {
            "drives": list(DRIVES),
            "key_present": False,
            "key_blocked": "",
            "clock": t["settings_clock"].format(now="00:30", offset="UTC+2"),
            "note": t["settings_apply_note"].format(report="01:45", morning="08:00"),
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

    def find(self, name):
        return self.found.get(name)

    def load_icons(self, names, px):
        self.icon_calls.append(list(names))
        return {name: Image.new("RGBA", (px, px), self.icons[name]) for name in names if name in self.icons}

    def preview(self, name, width, height):
        self.previews.append((name, width, height))
        return Image.new("RGB", (width, height), "#224466")


class FormApp(App):
    """Сохраняет через настоящую форму и отвечает её ошибками, как Runtime.save_settings."""

    def save(self, edits, language, replace_broken):
        t = TEXTS[self.language]
        try:
            return super().save(edits, language, replace_broken)
        except settings_form.FormError as exc:
            params = {name: t[value] if name == "field" else value for name, value in exc.params.items()}
            return False, t[exc.key].format(**params), False


@pytest.fixture
def window(root, unfocused):
    opened = []

    def open_with(app=None, scale=SCALES[1]):
        root.tk.call("tk", "scaling", scale)
        app = app or App()
        sw = SettingsWindow(root, view=app.view, on_save=app.save, on_key=app.key, on_programs=lambda: app.running, on_find=app.find, on_icons=app.load_icons, on_preview=app.preview)
        sw.open()
        root.update()
        opened.append(sw)
        return sw, app

    yield open_with
    for sw in opened:
        sw.close()


def show(root, sw, tab):
    sw._tab.set(tab)
    sw._show_tab()
    root.update()


def press_escape(win):
    """То, что окно привязало к Esc. Не event_generate: клавиши Tk отдаёт только окну с настоящим фокусом, а его тест не забирает."""
    win.tk.eval(re.sub(r"%\S", "0", win.bind("<Escape>")))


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


def visible(sw):
    kinds = (tk.Label, tk.Checkbutton, tk.Button, tk.Radiobutton, tk.Entry)
    return [w for w in descendants(sw.win, kinds) if w.winfo_ismapped()]


@pytest.mark.parametrize("language", ["ru", "uk", "en"])
@pytest.mark.parametrize("scale", SCALES)
def test_narrowest_window_does_not_clip(root, window, language, scale):
    app = App(language, key_present=True, hibernate=False)
    app.settings = replace(app.settings, allowed_programs=("LongProgramName" * 4 + ".exe", "Zoom.exe"))
    app.running = ["OtherLongWindow" * 4 + ".exe", "chrome.exe", "Code.exe"]
    app.icons = dict.fromkeys([*app.settings.allowed_programs, *app.running], "red")
    sw, app = window(app, scale)
    sw._say(TEXTS[language]["settings_file_broken"].format(error="x" * 40), "red")
    sw._replace_button.grid()
    sw._key_button.invoke()  # длинная подпись «нажми ещё раз»
    sw._add_button.invoke()
    sw.win.geometry("100x420+0+0")  # окно само не даст сжать себя уже минимума
    root.update()
    for tab in TABS:
        show(root, sw, tab)
        for action in settings_form.NIGHT_ACTION_TEXTS if tab == "settings_tab_night" else ("shutdown",):
            sw._vars["night_action"].set(action)
            root.update()
            right = sw.win.winfo_rootx() + sw.win.winfo_width()
            widgets = visible(sw)
            assert widgets
            for widget in widgets:
                name = widget.cget("text") if "text" in widget.keys() else widget
                assert widget.winfo_rootx() + widget.winfo_width() <= right, name
                assert widget.winfo_width() >= widget.winfo_reqwidth(), name  # не обрезан соседом
                assert widget.winfo_height() >= widget.winfo_reqheight(), name
        for line in (sw._save_button.master, sw._tabs):  # кнопки внизу и вкладки не слипаются
            row = sorted(line.winfo_children(), key=lambda w: w.winfo_rootx())
            assert all(a.winfo_rootx() + a.winfo_width() < b.winfo_rootx() for a, b in zip(row, row[1:]))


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
    show(root, sw, "settings_tab_unlock")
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
    press_escape(sw.win)
    root.update()
    assert sw.win is None
    sw.refresh(lambda: pytest.fail("закрытое окно статус не запрашивает"))


# Вкладки


def test_one_tab_is_shown_and_it_survives_saving(root, window):
    sw, app = window()
    for tab in TABS:
        choice = next(w for w in sw._tabs.winfo_children() if w.cget("text") == RU[tab])
        choice.invoke()
        root.update()
        assert [key for key, page in sw._pages.items() if page.winfo_ismapped()] == [tab]
        assert sw._save_button.winfo_ismapped()
    sw._vars["night_time"].set("01:30")
    show(root, sw, "settings_tab_night")
    sw._save_button.invoke()
    root.update()
    assert sw._pages["settings_tab_night"].winfo_ismapped()
    assert sw._vars["night_time"].get() == "01:30"


def test_every_field_of_the_form_is_in_the_window(window):
    sw, _ = window()
    assert set(sw._vars) == set(sw._inputs) == set(sw._tab_of) == set(settings_form.FIELDS)


def test_tab_key_goes_from_the_tabs_through_the_fields_to_save(root, window):
    sw, _ = window()
    order, widget = [], sw._tabs.winfo_children()[0]
    while widget not in order:
        order.append(widget)
        widget = widget.tk_focusNext()
    assert order[:5] == sw._tabs.winfo_children()
    names = ("break_interval_min", "break_length_min", "snooze_min", "day_limit_h", "sit_limit_h", "break_presence", "break_move")
    assert order[5:12] == [sw._inputs[name] for name in names]
    assert len(order) == 15 and order[-1] is sw._save_button  # поля скрытых вкладок пропущены


def test_scrollbar_appears_only_when_needed(root, window):
    sw, _ = window()
    assert not sw._scroll.winfo_ismapped()
    sw.win.geometry(f"{sw.win.winfo_width()}x420")
    show(root, sw, "settings_tab_unlock")
    assert sw._scroll.winfo_ismapped()
    sw._key_button.focus_set()
    sw._see(sw._key_button)
    root.update()
    bottom = sw._canvas.winfo_rooty() + sw._canvas.winfo_height()
    assert sw._key_button.winfo_rooty() + sw._key_button.winfo_height() <= bottom


@pytest.mark.parametrize(("name", "value", "tab", "key"), [
    ("snooze_min", "много", "settings_tab_break", "settings_error_number"),
    ("night_time", "25:00", "settings_tab_night", "settings_error_time"),
    ("night_time", "08:00", "settings_tab_night", "settings_error_order"),
    ("usb_one_click", True, "settings_tab_unlock", "settings_error_one_click"),
    ("emergency_unlocks_per_night", "0", "settings_tab_unlock", "settings_error_no_exit"),
    ("night_action", "shutdown", "settings_tab_night", "settings_error_ack"),
    ("allowed_programs", "explorer.exe", "settings_tab_programs", "settings_error_program"),
])
def test_form_error_opens_the_tab_of_its_field(root, window, name, value, tab, key):
    sw, app = window(FormApp())
    show(root, sw, "settings_tab_general")
    sw._vars["break_interval_min"].set("45")  # верное изменение на другой вкладке не путает
    sw._vars[name].set(value)
    sw._save_button.invoke()
    root.update()
    with pytest.raises(settings_form.FormError) as error:
        settings_form.apply_form({name: value}, Settings())
    assert error.value.key == key
    assert sw._pages[tab].winfo_ismapped()
    assert sw._message.winfo_ismapped()
    assert sw._vars["break_interval_min"].get() == "45"


def test_other_errors_do_not_switch_the_tab(root, window):
    sw, app = window()
    show(root, sw, "settings_tab_general")
    app.results = [(False, "файл занят", False)]
    sw._vars["night_action"].set("awake")
    sw._save_button.invoke()
    root.update()
    assert sw._pages["settings_tab_general"].winfo_ismapped()


def test_first_setup_note_is_in_the_footer_on_every_tab(root, window):
    sw, app = window(App(note=RU["settings_apply_note_setup"]))
    for tab in TABS:
        show(root, sw, tab)
        assert sw._setup_note.winfo_ismapped() and sw._setup_note.cget("text") == RU["settings_apply_note_setup"]
        assert not sw._note.winfo_ismapped()
    app.status = {}
    sw.refresh(app.state)
    root.update()
    assert not sw._setup_note.winfo_ismapped()
    assert sw._note.winfo_ismapped()


# Ночное действие


def test_acknowledgement_is_asked_once_for_each_risky_action(root, window):
    sw, app = window(FormApp())
    show(root, sw, "settings_tab_night")
    assert not sw._ack_check.winfo_ismapped()
    sw._actions["shutdown"].invoke()
    root.update()
    assert [mode for mode, info in sw._infos.items() if info.winfo_ismapped()] == ["shutdown"]
    assert sw._ack_check.winfo_ismapped()
    sw._ack_check.invoke()
    sw._save_button.invoke()
    root.update()
    assert app.saved[-1][0] == {"night_action": "shutdown", "night_action_ack": "shutdown"}
    assert not sw._ack_check.winfo_ismapped()
    sw._actions["hibernate"].invoke()
    sw._ack_check.invoke()
    sw._save_button.invoke()
    root.update()
    assert set(app.settings.night_action_ack) == {"shutdown", "hibernate"}  # прежнее согласие не потерялось
    sw._actions["shutdown"].invoke()
    root.update()
    assert not sw._ack_check.winfo_ismapped()
    sw._save_button.invoke()
    assert app.saved[-1][0] == {"night_action": "shutdown"}
    assert app.settings.night_action == "shutdown"


def test_acknowledgement_is_cleared_when_the_action_changes(window):
    sw, app = window(FormApp())
    sw._actions["hibernate"].invoke()
    sw._ack_check.invoke()
    sw._actions["awake"].invoke()
    assert not sw._ack.get()
    sw._save_button.invoke()
    assert app.settings.night_action == "sleep"
    assert sw._message.cget("text") == RU["settings_error_ack"]


def test_choosing_the_same_action_again_keeps_the_acknowledgement(window):
    sw, app = window(FormApp())
    sw._actions["shutdown"].invoke()
    sw._ack_check.invoke()
    sw._actions["shutdown"].invoke()
    assert sw._ack.get()
    sw._save_button.invoke()
    assert app.settings.night_action == "shutdown"


def test_cancel_note_is_hidden_for_awake(root, window):
    """«Не выключать» отменять нечего."""
    sw, _ = window()
    show(root, sw, "settings_tab_night")
    assert sw._power_note.winfo_ismapped()
    sw._actions["awake"].invoke()
    root.update()
    assert not sw._power_note.winfo_ismapped()
    sw._actions["sleep"].invoke()
    root.update()
    assert sw._power_note.winfo_ismapped()


def test_correct_delay_is_saved_together_with_awake(window):
    sw, app = window(FormApp())
    sw._vars["sleep_after_min"].set("25")
    sw._actions["awake"].invoke()
    sw._ack_check.invoke()
    sw._save_button.invoke()
    assert (app.settings.night_action, app.settings.sleep_after_min) == ("awake", 25)


def test_delay_is_disabled_for_awake_and_not_saved(window):
    sw, app = window()
    app.settings = replace(app.settings, night_action_ack=("awake",))
    sw._rebuild()
    sw._vars["sleep_after_min"].set("ерунда")
    sw._actions["awake"].invoke()
    assert str(sw._inputs["sleep_after_min"].cget("state")) == "disabled"
    sw._save_button.invoke()
    assert app.saved[-1][0] == {"night_action": "awake"}
    sw._actions["sleep"].invoke()
    assert str(sw._inputs["sleep_after_min"].cget("state")) == "normal"


def test_hibernation_off_in_windows_disables_the_choice(root, window):
    sw, app = window(App(hibernate=False))
    show(root, sw, "settings_tab_night")
    assert str(sw._actions["hibernate"].cget("state")) == "disabled"
    assert sw._hibernate_off.winfo_ismapped()
    app.status = {}  # старый статус без ключа hibernate: считаем, что можно
    sw.refresh(app.state)
    root.update()
    assert str(sw._actions["hibernate"].cget("state")) == "normal"
    assert not sw._hibernate_off.winfo_ismapped()


def test_defaults_button_keeps_programs_acknowledgements_and_background(window):
    app = App()
    app.settings = replace(
        app.settings, allowed_programs=("Zoom.exe",), night_action="shutdown", night_action_ack=("shutdown",),
        lock_background="lake", snooze_min=3,
    )
    sw, app = window(app)
    sw._language.set("en")
    sw._defaults()
    assert sw._edits() == {"night_action": "sleep", "snooze_min": "10"}
    assert sw._language.get() == "en"


# Программы


def button(sw, text):
    return next(b for b in descendants(sw._programs, tk.Button) if b.winfo_manager() and b.cget("text") == text)


def test_running_program_is_added_and_removed(root, window):
    sw, app = window(FormApp())
    show(root, sw, "settings_tab_programs")
    app.running = ["zoom.exe", "Zoom.exe", "explorer.exe", "chrome.exe"]  # читаем в момент открытия панели
    sw._add_button.invoke()
    texts = [b.cget("text") for b in descendants(sw._panel, tk.Button)]
    assert "explorer.exe" not in texts and "chrome.exe" in texts
    button(sw, "Zoom.exe").invoke()
    root.update()
    assert sw._panel is None
    sw._add_button.invoke()
    assert not [b for b in descendants(sw._panel, tk.Button) if b.cget("text").lower() == "zoom.exe"]  # уже в списке
    button(sw, "chrome.exe").invoke()
    sw._save_button.invoke()
    assert app.settings.allowed_programs == ("Zoom.exe", "chrome.exe")
    button(sw, RU["settings_programs_remove"]).invoke()
    assert sw._vars["allowed_programs"].get() == "chrome.exe"
    button(sw, RU["settings_programs_remove"]).invoke()
    sw._save_button.invoke()
    assert app.settings.allowed_programs == ()


def test_programs_show_their_icons(root, window):
    app = App()
    app.settings = replace(app.settings, allowed_programs=("Zoom.exe", "gone.exe"))
    app.running = ["chrome.exe", "plain.exe"]
    app.icons = {"Zoom.exe": "blue", "chrome.exe": "green"}
    sw, _ = window(app)
    show(root, sw, "settings_tab_programs")
    labels = {w.cget("text"): w for w in descendants(sw._programs, tk.Label) if w.cget("text")}
    assert len([w for w in descendants(sw._programs, tk.Label) if w.cget("image")]) == 1
    assert labels["Zoom.exe"].winfo_rootx() == labels["gone.exe"].winfo_rootx()  # без значка имя не съезжает
    sw._add_button.invoke()
    assert button(sw, "chrome.exe").cget("image") and not button(sw, "plain.exe").cget("image")
    button(sw, "chrome.exe").invoke()
    assert len([w for w in descendants(sw._programs, tk.Label) if w.cget("image")]) == 2
    assert app.icon_calls == [["Zoom.exe", "gone.exe"], ["chrome.exe", "plain.exe"]]  # каждое имя ищем один раз


def test_typed_name_gets_exe_and_refused_names_are_explained(window):
    sw, app = window()
    sw._add_button.invoke()
    sw._typed.set("python")
    button(sw, RU["settings_programs_add"]).invoke()
    assert sw._message.cget("text") == RU["settings_error_program"].format(name="python.exe")
    assert sw._typed.get() == "python"  # имя можно исправить
    sw._typed.set(" Zoom ")
    button(sw, RU["settings_programs_add"]).invoke()
    assert sw._vars["allowed_programs"].get() == "Zoom.exe"
    assert not sw._message.cget("text") or not sw._message.winfo_manager()


def test_typed_program_must_exist_on_this_computer(root, window):
    sw, app = window(FormApp())
    app.found = {"gbgbgr55.exe": "", "zoom.exe": "Zoom.exe"}
    sw._add_button.invoke()
    sw._typed.set("gbgbgr55")
    button(sw, RU["settings_programs_add"]).invoke()
    assert sw._message.cget("text") == RU["settings_error_program_missing"].format(name="gbgbgr55.exe")
    assert sw._vars["allowed_programs"].get() == "" and sw._typed.get() == "gbgbgr55"  # имя можно исправить
    sw._save_button.invoke()
    assert app.saved == []
    sw._typed.set("zoom")
    button(sw, RU["settings_programs_add"]).invoke()
    assert sw._vars["allowed_programs"].get() == "Zoom.exe"  # имя как на диске


def test_program_that_was_saved_earlier_and_is_gone_does_not_block_saving(window):
    app = FormApp()
    app.settings = replace(app.settings, allowed_programs=("gone.exe",))
    app.found = {"gone.exe": ""}
    app.running = ["chrome.exe"]
    sw, _ = window(app)
    sw._add_button.invoke()
    button(sw, "chrome.exe").invoke()
    sw._save_button.invoke()
    assert app.settings.allowed_programs == ("gone.exe", "chrome.exe")


def test_typed_name_is_not_lost_on_save(root, window):
    sw, app = window(FormApp())
    sw._add_button.invoke()
    sw._typed.set("explorer.exe")
    sw._save_button.invoke()
    root.update()
    assert app.saved == []
    assert sw._pages["settings_tab_programs"].winfo_ismapped()
    sw._typed.set("Teams")
    sw._save_button.invoke()
    assert app.settings.allowed_programs == ("Teams.exe",)


def test_typed_name_stays_when_another_program_is_added_or_removed(window):
    app = FormApp()
    app.running = ["chrome.exe"]
    sw, _ = window(app)
    sw._add_button.invoke()
    sw._typed.set("Teams")
    button(sw, "chrome.exe").invoke()
    assert sw._vars["allowed_programs"].get() == "chrome.exe" and sw._typed.get() == "Teams"
    sw._removes[0].invoke()
    assert sw._vars["allowed_programs"].get() == "" and sw._typed.get() == "Teams"
    sw._save_button.invoke()
    assert app.settings.allowed_programs == ("Teams.exe",)


def test_full_list_offers_only_removal(window):
    app = App()
    app.settings = replace(app.settings, allowed_programs=tuple(f"p{i}.exe" for i in range(5)))
    sw, _ = window(app)
    assert sw._add_button is None
    assert RU["settings_programs_full"].format(max=5) in [w.cget("text") for w in descendants(sw._programs, tk.Label)]
    sw._removes[0].invoke()
    assert sw._add_button is not None


def test_window_works_without_the_optional_callbacks(root, unfocused):
    app = App()
    sw = SettingsWindow(root, view=app.view, on_save=app.save, on_key=app.key)
    sw.open()
    try:
        show(root, sw, "settings_tab_general")
        assert not sw._preview_box.winfo_ismapped()
        sw._add_button.invoke()
        sw._typed.set("Zoom")
        assert sw._add_typed()
    finally:
        sw.close()


# Фон


def test_background_is_drawn_only_on_its_tab(root, window):
    sw, app = window()
    assert app.previews == []  # окно открывается, не дожидаясь рисунка
    show(root, sw, "settings_tab_general")
    assert app.previews == [("plain", *PREVIEW_FROM)]
    sw._vars["lock_background"].set("lake")
    root.update()
    show(root, sw, "settings_tab_general")
    assert [name for name, _, _ in app.previews] == ["plain", "lake"]
    assert sw._preview.image.width() == sw._preview_box.winfo_width() - 2
    sw._save_button.invoke()
    assert app.saved[-1][0] == {"lock_background": "lake"}


def test_missing_preview_leaves_an_empty_frame(root, window):
    app = App()
    app.preview = lambda name, width, height: None
    sw, _ = window(app)
    show(root, sw, "settings_tab_general")
    assert sw._preview.cget("image") == ""


# Черновик


def test_lock_keeps_unsaved_edits_until_the_next_open(root, window):
    sw, app = window(FormApp())
    show(root, sw, "settings_tab_programs")
    sw._vars["break_interval_min"].set("45")
    sw._actions["shutdown"].invoke()
    sw._ack_check.invoke()
    sw._language.set("uk")
    sw._add_button.invoke()
    sw._typed.set("Zoo")
    sw.close()
    sw.close()  # под блокировкой Runtime закрывает окно каждую секунду
    sw.open()
    root.update()
    assert sw._pages["settings_tab_programs"].winfo_ismapped()
    assert sw._typed.get() == "Zoo"
    assert sw._language.get() == "uk"
    assert sw._ack.get()
    assert sw._edits() == {"break_interval_min": "45", "night_action": "shutdown", "night_action_ack": "shutdown"}
    sw._save_button.invoke()
    assert app.settings.break_interval_min == 45
    sw.close()
    sw.open()
    assert sw._edits() == {}  # сохранённое больше не черновик


@pytest.mark.parametrize("way", ["escape", "button", "cross"])
def test_closing_by_hand_discards_edits(root, window, way):
    sw, _ = window()
    sw._vars["break_interval_min"].set("45")
    if way == "escape":
        press_escape(sw.win)
    elif way == "button":
        next(b for b in descendants(sw._footer, tk.Button) if b.cget("text") == RU["settings_close"]).invoke()
    else:
        sw.win.tk.call(sw.win.protocol("WM_DELETE_WINDOW"))
    root.update()
    assert sw.win is None
    sw.close()
    sw.open()
    assert sw._vars["break_interval_min"].get() == "30"


def test_failed_open_leaves_no_window_and_the_next_one_works(root, window):
    sw, app = window()
    sw.close()
    good, app.view = app.view, lambda: {**App().view(), "values": {}}
    sw.view = app.view
    with pytest.raises(KeyError):
        sw.open()
    sw.close()  # так делает Runtime
    assert sw.win is None
    sw.view = good
    sw.open()
    assert sw._edits() == {}


def test_window_does_not_depend_on_windows_modules():
    """Программы и фон приходят через on_programs и on_preview."""
    tree = ast.parse((Path(winapi.__file__).parent / "ui_settings.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not names & {"programs", "backdrop", "icons"}
