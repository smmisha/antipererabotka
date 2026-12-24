"""Экран ночной блокировки: код, попытки по которому на эту ночь кончились, не показывается."""

import tkinter as tk
from dataclasses import replace
from datetime import datetime, timedelta

from app import config
from app.config import Config, Settings
from app.core import Core, flash_code, flash_window
from app.runtime import Runtime
from app.ui_lock import LockScreen, _update_night

T = config.DEFAULT_TEXTS
NIGHT = datetime(2026, 10, 26, 3, 0)
SECRET = "ab" * 32
LIMITS = replace(Settings(), emergency_unlocks_per_night=1, flash_unlocks_per_night=2, emergency_wait_min=60)


def locked_core(flash_used=0, emergency_used=0, accepted_at=None):
    core = Core(LIMITS, NIGHT)
    core.restore_night(datetime(2026, 10, 26, 1, 45), flash_used, emergency_used, accepted_at)
    core.tick(NIGHT, 0.0, 0, 1000.0)
    return core


def night_view(core, secret=None, now=NIGHT):
    """Только то, что нужно текстам ночной блокировки: Runtime без окон."""
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.cfg = Config()
    rt.test = False
    rt.flash_secret = secret
    return rt._night_view(now)


def test_limits_become_spent_after_the_last_allowed_unlock():
    core = Core(LIMITS, NIGHT)
    core.tick(NIGHT, 0.0, 0, 1000.0)
    assert not core.flash_spent and not core.emergency_spent
    assert core.submit(NIGHT, 1000.0, core.emergency_code, None) == ""
    assert core.emergency_spent and not core.flash_spent
    core = Core(LIMITS, NIGHT)
    core.tick(NIGHT, 0.0, 0, 1000.0)
    now, ticks, wall = NIGHT, 0, 1000.0
    for used in (1, 2):
        code = flash_code(SECRET, flash_window(wall, 120), 40)
        assert core.submit(now, wall, code, SECRET) == ""
        assert core.flash_spent is (used == 2)
        for _ in range(31 * 60):  # разблокировка кончилась, экран снова закрыт
            now, ticks, wall = now + timedelta(seconds=1), ticks + 1000, wall + 1
            core.tick(now, 0.0, ticks, wall)
        assert core.lock_visible
    assert not core.emergency_spent


def test_spent_state_survives_a_restart():
    core = locked_core(flash_used=2, emergency_used=1)
    assert core.flash_spent and core.emergency_spent


def test_both_codes_are_shown_while_attempts_remain():
    view = night_view(locked_core(), SECRET)
    assert view["flash_label"] == T["flash_label"] and len(view["flash_code"]) == 40 and view["flash_timer"]
    assert view["code_label"] == T["night_code_label"] and len(view["code"]) == 40 and view["code_timer"]


def test_spent_emergency_hides_only_its_code():
    view = night_view(locked_core(emergency_used=1), SECRET)
    assert view["code_label"] == T["night_limit_emergency"]
    assert view["code"] == "" and view["code_timer"] == ""
    assert len(view["flash_code"]) == 40


def test_spent_flash_hides_its_code_even_with_the_flash_inserted():
    view = night_view(locked_core(flash_used=2), SECRET)
    assert view["flash_label"] == T["night_limit_usb"]
    assert view["flash_code"] == "" and view["flash_timer"] == ""
    assert len(view["code"]) == 40
    assert night_view(locked_core(flash_used=2))["flash_label"] == T["night_limit_usb"]  # и «Вставь флешку» не предлагаем


def test_both_spent_leave_one_line_and_no_codes():
    view = night_view(locked_core(flash_used=2, emergency_used=1), SECRET)
    assert view["code_label"] == T["night_no_unlocks"]
    assert view["flash_label"] == view["flash_code"] == view["flash_timer"] == view["code"] == view["code_timer"] == ""


def off_core(**limits):
    core = Core(replace(LIMITS, **limits), NIGHT)
    core.restore_night(datetime(2026, 10, 26, 1, 45), 0, 0, None)
    core.tick(NIGHT, 0.0, 0, 1000.0)
    return core


def test_flash_switched_off_in_settings_is_not_called_spent():
    view = night_view(off_core(flash_unlocks_per_night=0), SECRET)
    assert view["flash_label"] == T["night_usb_off"]
    assert view["flash_code"] == "" and view["flash_timer"] == ""
    assert len(view["code"]) == 40  # экстренный код остаётся выходом


def test_emergency_switched_off_in_settings_shows_no_code():
    view = night_view(off_core(emergency_unlocks_per_night=0), SECRET)
    assert view["code_label"] == T["night_emergency_off"]
    assert view["code"] == "" and view["code_timer"] == ""
    assert len(view["flash_code"]) == 40  # ключ на флешке остаётся выходом


def test_every_night_message_has_a_text():
    from app.runtime import NIGHT_MESSAGES

    assert set(NIGHT_MESSAGES.values()) <= set(T)


def test_the_last_accepted_emergency_code_still_shows_its_wait():
    view = night_view(locked_core(flash_used=2, emergency_used=1, accepted_at=NIGHT - timedelta(minutes=10)))
    assert view["wait"] == T["night_wait"].format(left="50:00")


# Виджеты: настоящий Tk без показа окон. LockScreen.show не вызываем: он закрыл бы экраны.


def widgets_for(root, view, on_key=None):
    screen = LockScreen(root, on_water=lambda: None, on_snooze=lambda: None, on_code=lambda text: "", on_key=on_key)
    screen._dark = bool(view["ai_view"])
    frame = tk.Frame(root)
    w = screen._night_widgets(frame)
    _update_night(w, view)
    return w


def shown(w):
    return {name for name, widget in w.items() if widget.winfo_manager()}


INPUT = {"entry", "button", "hint", "message"}
POWER = {"power", "power_text", "power_button"}  # когда компьютер уснёт и «Отменить на эту ночь»


def test_widgets_with_attempts_left(root):
    visible = shown(widgets_for(root, night_view(locked_core(), SECRET)))
    assert INPUT | {"flash_code", "code", "flash_label", "code_label"} <= visible


def test_widgets_after_both_limits_are_spent(root):
    visible = shown(widgets_for(root, night_view(locked_core(flash_used=2, emergency_used=1), SECRET)))
    assert visible == {"logo", "title", "now", "code_label"} | POWER


def test_no_input_while_the_only_code_left_needs_the_flash(root):
    core = locked_core(emergency_used=1)
    visible = shown(widgets_for(root, night_view(core)))
    assert visible == {"logo", "title", "now", "flash_label", "code_label"} | POWER
    visible = shown(widgets_for(root, night_view(core, SECRET)))  # флешку вставили: поле возвращается
    assert INPUT | {"flash_code"} <= visible
    assert "code" not in visible


def test_dark_view_after_both_limits_has_no_field(root):
    view = dict(night_view(locked_core(flash_used=2, emergency_used=1), SECRET), ai_view=True)
    assert shown(widgets_for(root, view)) == {"title", "code_label"}


def test_waiting_after_the_last_accepted_code_shows_only_the_wait(root):
    core = locked_core(flash_used=2, emergency_used=1, accepted_at=NIGHT)
    assert shown(widgets_for(root, night_view(core))) == {"logo", "title", "now", "wait"}  # кнопка отмены ночного действия рядом с отсчётом читалась бы как отмена разблокировки


# Разблокировка флешкой одной кнопкой (usb_one_click)


def one_click_core(flash_used=0):
    core = Core(replace(LIMITS, usb_one_click=True), NIGHT)
    core.restore_night(datetime(2026, 10, 26, 1, 45), flash_used, 0, None)
    core.tick(NIGHT, 0.0, 0, 1000.0)
    return core


def test_key_button_only_with_the_drive_and_the_switch_on():
    assert night_view(one_click_core(), SECRET)["key_button"] == T["night_key_button"]
    assert night_view(one_click_core())["key_button"] == ""  # флешки нет
    assert night_view(locked_core(), SECRET)["key_button"] == ""  # переключатель выключен
    assert night_view(one_click_core(flash_used=2), SECRET)["key_button"] == ""  # попытки за ночь кончились


def test_key_button_is_shown_and_its_click_sets_the_message(root):
    answers = iter(["Флешка не найдена"])
    w = widgets_for(root, night_view(one_click_core(), SECRET), on_key=lambda: next(answers))
    assert "key_button" in shown(w)
    w["key_button"].invoke()
    assert w["message"].cget("text") == "Флешка не найдена"


def test_key_button_shares_the_row_with_the_code_button(root):
    w = widgets_for(root, night_view(one_click_core(), SECRET))
    assert w["key_button"].master is w["button"].master is w["actions"]  # одна строка: высота окна не растёт
    assert {"actions", "key_button", "button"} <= shown(w)


def test_key_button_alone_in_the_dark_view(root):
    view = dict(night_view(one_click_core(), SECRET), ai_view=True)
    visible = shown(widgets_for(root, view))
    assert "key_button" in visible and "button" not in visible


def test_key_button_hides_while_waiting_for_the_emergency_code(root):
    core = one_click_core()
    core.submit(NIGHT, 1000.0, core.emergency_code, None)
    assert "key_button" not in shown(widgets_for(root, night_view(core, SECRET)))
