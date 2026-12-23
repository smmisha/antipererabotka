"""Монитор, подключённый во время блокировки, получает своё окно при следующем show(). Старые окна, поле ввода
и введённый код не трогаются, а окно отключённого монитора остаётся до hide()."""

import gc
import tkinter as tk

import pytest
from PIL import Image, ImageTk

from app import backdrop, config, ui_lock, winapi
from app.texts import EN, RU, UK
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


# Дальше окна размером с настоящий монитор. Они стоят далеко за рабочим столом: на экране их не видно.

AWAY = -30000


def away(width, height, shift=0):
    return (AWAY + shift, 0, width, height)


@pytest.fixture
def scaling(root):
    """Масштаб Windows для теста. Tk один на весь прогон, поэтому прежнее значение возвращается."""
    before = root.tk.call("tk", "scaling")
    yield lambda percent: root.tk.call("tk", "scaling", percent / 100 * 96 / 72)
    root.tk.call("tk", "scaling", before)


CODE = "WQyxFzJN8tmYtzNYGQp49zNwYyAZ5TvMWjGHv8H2"


def full_night_view(texts=config.DEFAULT_TEXTS, **changes):
    """Самый высокий ночной экран: оба кода, кнопка флешки и длинный отказ в строке ночного действия."""
    t = texts
    view = {
        "title": t["night_title"].format(morning="08:00"),
        "now": t["night_now"].format(now="02:14:37"),
        "flash_label": t["flash_label"],
        "flash_code": CODE,
        "flash_timer": t["flash_timer"].format(left="01:12"),
        "key_button": t["night_key_button"],
        "code_label": t["night_code_label"],
        "code": CODE,
        "code_timer": t["night_code_timer"].format(left="09:59"),
        "hint": t["night_code_hint"],
        "button": t["night_code_button"],
        "wait": "",
        "banner": "",
        "power": t["power_failed_hibernate"].format(reason=t["power_reason_no_resume"]),
        "power_button": t["power_cancel_button"],
    }
    return view | changes


def shown(widgets):
    return {name for name, widget in widgets.items() if widget.winfo_manager()}


# Строка ночного действия


def test_power_row_shows_the_text_and_the_cancel_button(screen):
    screen.show("night", night_view() | {"power": "Компьютер уснёт через 09:12", "power_button": "Отменить"})
    w = screen._wins[0][1]
    assert {"power", "power_text", "power_button"} <= shown(w)
    assert (w["power_text"].cget("text"), w["power_button"].cget("text")) == ("Компьютер уснёт через 09:12", "Отменить")
    assert w["power_text"].grid_info()["column"] < w["power_button"].grid_info()["column"]
    assert w["now"].grid_info()["row"] < w["power"].grid_info()["row"] < w["flash_label"].grid_info().get("row", 99)
    assert w["power_button"].cget("bg") != w["button"].cget("bg")  # второстепенная: тёмная, а не синяя


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({}, set()),  # вид без новых ключей
        ({"power": "Отменено"}, {"power", "power_text"}),
        ({"power_button": "Отменить"}, {"power", "power_button"}),
        ({"power": "Сон", "power_button": "Отменить", "ai_view": True}, set()),  # в тёмном виде строки нет
    ],
)
def test_power_row_shows_only_what_it_has(screen, changes, expected):
    screen.show("night", night_view() | changes)
    assert {name for name in shown(screen._wins[0][1]) if name.startswith("power")} == expected


def test_power_row_disappears_when_there_is_nothing_to_say(screen):
    screen.show("night", night_view() | {"power": "Сон", "power_button": "Отменить"})
    screen.show("night", night_view())
    assert not {"power", "power_text", "power_button"} & shown(screen._wins[0][1])


def test_cancel_button_calls_back(root, monitors):
    calls = []
    lock = LockScreen(root, on_water=lambda: None, on_snooze=lambda: None, on_code=lambda text: "", on_cancel=lambda: calls.append(1))
    try:
        lock.show("night", night_view() | {"power_button": "Отменить"})
        lock._wins[0][1]["power_button"].invoke()
    finally:
        lock.hide()
    assert calls == [1]


def test_cancel_button_without_a_callback_does_nothing(screen):
    screen.show("night", night_view() | {"power_button": "Отменить"})
    screen._wins[0][1]["power_button"].invoke()


@pytest.mark.parametrize("texts", [RU, UK, EN], ids=["ru", "uk", "en"])
@pytest.mark.parametrize("percent", [100, 125, 150, 200])
def test_longest_power_text_is_not_wider_than_the_code_field(screen, monitors, scaling, texts, percent):
    scaling(percent)
    monitors[:] = [away(3840, 2160)]
    reasons = [texts["power_reason_error"].format(code=1300), *(texts[f"power_reason_{name}"] for name in ("blocked", "same_boot", "no_resume", "journal"))]
    lines = [texts[f"power_failed_{name}"].format(reason=reason) for name in ("sleep", "hibernate", "shutdown", "awake") for reason in reasons]
    for line in (*lines, texts["power_wait_call"], texts["power_wait_unknown"]):
        screen.show("night", full_night_view(texts, power=line))
        w = screen._wins[0][1]
        row = w["power_text"].winfo_reqwidth() + w["power_button"].winfo_reqwidth() + 32
        assert row <= w["entry"].winfo_reqwidth(), line


# Сжатый вид


@pytest.mark.parametrize("texts", [RU, UK, EN], ids=["ru", "uk", "en"])
@pytest.mark.parametrize("width, height, percent, compact", [(1366, 768, 100, True), (1920, 1080, 150, True), (1920, 1200, 125, False), (1080, 1920, 125, False)])
def test_night_content_fits_the_monitor(screen, monitors, scaling, texts, width, height, percent, compact):
    scaling(percent)
    monitors[:] = [away(width, height)]
    screen.show("night", full_night_view(texts))
    win, w = screen._wins[0]
    win.update_idletasks()
    frame = w["title"].master
    assert (win in screen._compact) is compact
    assert frame.winfo_reqwidth() <= width and frame.winfo_reqheight() <= height
    # Своя мера совпадает с тем, что посчитал Tk: по ней выбирается вид и место под рисунок.
    assert ui_lock._content_size(w, 2 if compact else 10) == (frame.winfo_reqwidth(), frame.winfo_reqheight())


def test_compact_view_keeps_hidden_rows_hidden(screen, monitors, scaling):
    scaling(100)
    monitors[:] = [away(1366, 768)]
    screen.show("night", full_night_view())
    w = screen._wins[0][1]
    assert not {"wait", "banner"} & shown(w)
    assert {int(str(w[name].grid_info()["pady"])) for name in ("title", "code", "actions")} == {2}


def test_compact_view_stays_until_hide(screen, monitors, scaling):
    scaling(100)
    monitors[:] = [away(1366, 768)]
    screen.show("night", full_night_view())
    short = full_night_view(flash_code="", flash_timer="", code="", code_timer="", power="", power_button="")
    screen.show("night", short)
    win, w = screen._wins[0]
    assert win in screen._compact and int(str(w["title"].grid_info()["pady"])) == 2
    screen.hide()
    screen.show("night", short)
    assert not screen._compact


def test_view_becomes_compact_when_the_content_grows(screen, monitors, scaling):
    scaling(100)
    monitors[:] = [away(1366, 768)]
    screen.show("night", full_night_view(flash_code="", flash_timer="", key_button="", power="", power_button=""))
    assert not screen._compact
    screen._entry.insert(0, "abc")
    screen.show("night", full_night_view())
    assert screen._compact and screen._entry.get() == "abc"


def test_compact_view_does_not_enlarge_the_dark_title(screen, monitors):
    monitors[:] = [away(1366, 300)]
    screen.show("night", full_night_view(ai_view=True))
    assert screen._compact
    assert str(screen._wins[0][1]["title"].cget("font")) == "{Segoe UI} 18"


def test_text_wraps_on_a_narrow_monitor(screen, monitors, scaling):
    scaling(200)
    monitors[:] = [away(1080, 1920)]
    screen.show("night", full_night_view())
    assert screen._wins[0][1]["title"].winfo_reqwidth() <= 1080


# Сбой при построении окон


@pytest.mark.parametrize("broken", [1, 2])
def test_failed_build_leaves_no_window_and_the_next_show_works(root, screen, monitors, monkeypatch, broken):
    monitors.append(SECOND)
    before = set(root.winfo_children())
    focused, built = [], []
    monkeypatch.setattr(tk.Entry, "focus_force", lambda self: focused.append(self), raising=False)
    build = LockScreen._night_widgets

    def failing(self, frame):
        built.append(frame)
        if len(built) == broken:
            raise tk.TclError("нет памяти")
        return build(self, frame)

    monkeypatch.setattr(LockScreen, "_night_widgets", failing)
    with pytest.raises(tk.TclError):
        screen.show("night", night_view())
    assert set(root.winfo_children()) == before
    assert screen.mode is None and screen._wins == [] and screen._rects == [] and screen._after is None
    screen.show("night", night_view())
    assert len(screen._wins) == 2
    assert focused == [screen._entry] and screen._entry is screen._wins[0][1]["entry"]


def test_failed_window_for_a_new_monitor_removes_the_lock_completely(root, screen, monitors, monkeypatch):
    before = set(root.winfo_children())
    screen.show("break", break_view())
    monitors.append(SECOND)
    with monkeypatch.context() as patch:
        patch.setattr(LockScreen, "_break_widgets", lambda self, frame: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            screen.show("break", break_view())
    assert set(root.winfo_children()) == before and screen.mode is None
    screen.show("break", break_view())
    assert len(screen._wins) == 2


def test_bad_view_does_not_take_down_a_ready_lock(screen):
    """Окна уже построены: ошибка в тексте не должна открывать рабочий стол и стирать набранный код."""
    screen.show("night", night_view())
    screen._entry.insert(0, "abc")
    with pytest.raises(KeyError):
        screen.show("night", {})
    assert screen.mode == "night" and len(screen._wins) == 1 and screen._entry.get() == "abc"


def test_bad_view_on_the_first_show_leaves_nothing(root, screen):
    before = set(root.winfo_children())
    with pytest.raises(KeyError):
        screen.show("night", {})
    assert set(root.winfo_children()) == before and screen.mode is None


# Фон


@pytest.fixture
def renders(monkeypatch):
    """Вместо рисования — ровная картинка; список вызовов."""
    calls = []

    def render(name, mode, w, h, scale, zone):
        calls.append((name, mode, w, h, scale, zone))
        return Image.new("RGB", (w, h), "#123456")

    monkeypatch.setattr(backdrop, "render", render)
    return calls


def test_picture_lies_under_the_content_and_covers_the_window(root, screen, monitors, scaling, renders):
    scaling(125)
    monitors[:] = [away(1920, 1200)]
    screen.show("break", break_view())
    screen.paint("lake")
    win, w = screen._wins[0]
    win.update()  # размер окна Windows сообщает событием
    back = screen._backs[win]
    assert [str(x) for x in win.tk.splitlist(win.tk.call("winfo", "children", win))] == [str(back), str(w["title"].master)]  # снизу вверх
    assert (back.winfo_x(), back.winfo_y(), back.winfo_width(), back.winfo_height()) == (0, 0, 1920, 1200)
    name, mode, width, height, scale, zone = renders[0]
    assert (name, mode, width, height) == ("lake", "break", 1920, 1200) and scale == pytest.approx(1.25, abs=0.01)
    frame = w["title"].master
    assert zone[0] >= frame.winfo_reqwidth() and zone[1] >= frame.winfo_reqheight()


@pytest.mark.parametrize("name", ["ridge", "lake", "yard", "herbs"])
def test_real_picture_is_flat_behind_the_content(screen, monitors, scaling, name):
    scaling(100)
    monitors[:] = [away(1366, 768)]
    screen.show("night", full_night_view())
    screen.paint(name)
    win, w = screen._wins[0]
    win.update()
    frame = w["title"].master
    assert (win.winfo_width(), win.winfo_height()) == (1366, 768)
    picture = ImageTk.getimage(next(iter(screen._photos.values()))).convert("RGB")
    x, y = frame.winfo_x(), frame.winfo_y()
    box = picture.crop((x, y, x + frame.winfo_width(), y + frame.winfo_height()))
    assert box.getcolors() == [(box.width * box.height, backdrop.BG)]
    assert len(picture.getcolors(1366 * 768)) > 10  # фон нарисован, а не ровный


def test_repeated_paint_draws_nothing_new(screen, renders):
    screen.show("break", break_view())
    for _ in range(3):
        screen.paint("lake")
    assert len(renders) == 1


def test_changed_name_is_drawn_and_plain_removes_the_picture(screen, renders):
    screen.show("break", break_view())
    screen.paint("lake")
    screen.paint("yard")
    assert [call[0] for call in renders] == ["lake", "yard"]
    assert len(screen._photos) == len(screen._backs) == 1
    screen.paint("plain")
    assert not screen._photos and not screen._backs
    assert len(screen._wins[0][0].winfo_children()) == 1
    assert len(renders) == 2


def test_dark_view_has_no_picture(screen, renders):
    screen.show("night", night_view() | {"ai_view": True})
    screen.paint("lake")
    assert not renders and not screen._backs


def test_paint_without_a_lock_does_nothing(screen, renders):
    screen.paint("lake")
    assert not renders


def test_new_monitor_gets_its_picture_and_equal_monitors_share_one(screen, monitors, renders):
    screen.show("break", break_view())
    screen.paint("lake")
    monitors.append(SECOND)  # тот же размер
    screen.show("break", break_view())
    screen.paint("lake")
    assert len(renders) == 1 and len(screen._backs) == 2 and len(screen._photos) == 1
    monitors.append((400, 0, 300, 150))
    screen.show("break", break_view())
    screen.paint("lake")
    assert [call[2:4] for call in renders] == [(200, 150), (300, 150)]


def test_code_from_the_flash_drive_does_not_move_the_picture(screen, monitors, scaling, renders):
    """Флешку вставили после рисования: место под её строки оставлено заранее."""
    scaling(100)
    monitors[:] = [away(1920, 1200)]
    screen.show("night", full_night_view(flash_code="", flash_timer="", key_button=""))
    screen.paint("lake")
    screen.show("night", full_night_view())
    screen.paint("lake")
    assert len(renders) == 1
    assert renders[0][5][1] >= ui_lock._content_size(screen._wins[0][1], 10)[1]


def test_picture_is_redrawn_when_the_content_outgrows_its_place(screen, monitors, scaling, renders):
    scaling(100)
    monitors[:] = [away(1920, 1200)]
    screen.show("night", full_night_view())
    screen.paint("lake")
    screen.show("night", full_night_view(banner="Режим проверки"))
    screen.paint("lake")
    assert len(renders) == 2 and renders[1][5][1] > renders[0][5][1]
    screen.show("night", full_night_view())  # баннер пропал: рисунок остаётся на месте
    screen.paint("lake")
    assert len(renders) == 2 and len(screen._photos) == 1


def test_accepted_code_does_not_move_the_picture(screen, monitors, scaling, renders):
    """Ожидание после экстренного кода показывается вместо кодов, а не вместе с ними: место не растёт."""
    scaling(100)
    monitors[:] = [away(1366, 768)]
    screen.show("night", full_night_view())
    screen.paint("lake")
    screen.show("night", full_night_view(wait="Код принят. Разблокировка через 50:00"))
    screen.paint("lake")
    assert "wait" in shown(screen._wins[0][1])
    assert len(renders) == 1


def test_plain_with_a_monitor_that_was_never_painted(screen, monitors, renders):
    screen.show("break", break_view())
    screen.paint("lake")
    monitors.append(SECOND)
    screen.show("break", break_view())
    screen.paint("plain")
    assert not screen._backs and not screen._photos


def test_paint_error_is_raised_once_and_the_lock_stays(screen, monitors, monkeypatch):
    calls = []

    def broken(*args):
        calls.append(args)
        raise MemoryError

    monkeypatch.setattr(backdrop, "render", broken)
    monitors.append((200, 0, 300, 150))
    screen.show("night", night_view())
    with pytest.raises(MemoryError):
        screen.paint("lake")
    for _ in range(3):
        screen.show("night", night_view())
        screen.paint("lake")  # без исключения и без новой попытки, и для второго монитора тоже
    assert len(calls) == 1
    assert screen.mode == "night" and len(screen._wins) == 2 and not screen._backs


def test_error_after_a_picture_leaves_the_plain_colour(screen, renders, monkeypatch):
    screen.show("break", break_view())
    screen.paint("lake")
    monkeypatch.setattr(backdrop, "render", lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        screen.paint("yard")
    assert not screen._backs and not screen._photos


def test_hide_releases_the_pictures(root, screen, renders):
    before = set(root.tk.splitlist(root.tk.call("image", "names")))
    screen.show("break", break_view())
    screen.paint("lake")
    assert set(root.tk.splitlist(root.tk.call("image", "names"))) - before
    screen.hide()
    gc.collect()
    assert set(root.tk.splitlist(root.tk.call("image", "names"))) <= before
    screen.show("break", break_view())
    screen.paint("lake")
    assert len(renders) == 2  # новая блокировка рисует фон заново


def test_focus_stays_on_a_button_reached_by_the_tab_key(root, screen, monitors, monkeypatch):
    """Возврат фокуса в поле раз в секунду не давал нажать кнопку с клавиатуры. Скрытая кнопка фокус не держит."""
    returned, focused = [], []
    monkeypatch.setattr(tk.Entry, "focus_force", lambda self: returned.append(self), raising=False)
    monkeypatch.setattr(root, "focus_get", lambda: focused[-1])
    screen.show("night", {**night_view(), "power": "Сон через 05:00", "power_button": "Отменить на эту ночь"})
    root.update()
    widgets = screen._wins[0][1]
    for name, kept in (("power_button", True), ("title", False)):
        focused.append(widgets[name])
        returned.clear()
        root.after_cancel(screen._after)
        screen._keep_front()
        assert (returned == []) is kept, name
    screen.show("night", {**night_view(), "power": "", "power_button": ""})
    root.update()
    focused.append(widgets["power_button"])
    returned.clear()
    root.after_cancel(screen._after)
    screen._keep_front()
    assert returned == [screen._entry]


def test_logo_is_smooth(root):
    canvas = ui_lock.logo(root, ui_lock.BG, size=28)
    assert [canvas.type(item) for item in canvas.find_all()] == ["image"]
    px = canvas.image.width()
    alphas = {a for _, a in ui_lock._smooth_logo(px, px * 0.06, 3).getchannel("A").getcolors()}
    assert {0, 255} < alphas  # есть полупрозрачные точки по краям
    canvas.destroy()


def test_logo_without_pillow_is_drawn_with_lines(root, monkeypatch):
    monkeypatch.setattr(ui_lock, "_smooth_logo", lambda *args: 1 / 0)
    canvas = ui_lock.logo(root, ui_lock.BG)
    assert [canvas.type(item) for item in canvas.find_all()] == ["oval", "line", "line", "oval"]
    canvas.destroy()
