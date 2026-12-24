"""Поля окна настроек: из настроек в строки и обратно."""

from dataclasses import replace

import pytest

from app.config import ACK_ACTIONS, BACKGROUNDS, NIGHT_ACTIONS, ConfigError, Settings, settings_from_payload
from app.settings_form import FIELDS, SECTIONS, TABS, Field, FormError, _parse, apply_form, form_values
from app.texts import RU


def test_every_field_and_error_has_a_text():
    keys = [title for title, _ in TABS] + [title for title, _ in SECTIONS] + [field.label for field in FIELDS.values()]
    keys += [key for field in FIELDS.values() for _, key in field.options] + ["settings_error_ack", "settings_error_program", "settings_programs_full"]
    keys += ["settings_error_time", "settings_error_number", "settings_error_integer", "settings_error_order", "settings_error_no_exit", "settings_error_one_click"]
    assert [key for key in keys if key not in RU] == []


def test_defaults_shown_in_the_window():
    assert form_values(Settings()) == {
        "break_interval_min": "30",
        "break_length_min": "5",
        "snooze_min": "10",
        "day_limit_h": "10",
        "sit_limit_h": "4",
        "break_presence": True,
        "break_move": True,
        "night_time": "02:00",
        "morning_time": "08:00",
        "report_before_min": "15",
        "ai_mode_enabled": True,
        "night_action": "sleep",
        "night_action_ack": "",
        "sleep_after_min": "10",
        "apply_changes_now": False,
        "emergency_unlocks_per_night": "3",
        "emergency_wait_min": "1",
        "unlock_min": "30",
        "flash_unlocks_per_night": "7",
        "usb_unlock_min": "30",
        "usb_one_click": False,
        "allowed_programs": "",
        "lock_background": "plain",
    }


def test_tabs_hold_every_field_once():
    assert [title for title, _ in TABS] == [f"settings_tab_{name}" for name in ("break", "night", "unlock", "programs", "general")]
    names = {title: [field.name for _, fields in sections for field in fields] for title, sections in TABS}
    assert sorted(name for tab in names.values() for name in tab) == sorted(FIELDS)
    assert {"night_action", "night_action_ack", "sleep_after_min"} <= set(names["settings_tab_night"])
    assert names["settings_tab_programs"] == ["allowed_programs"]
    assert set(names["settings_tab_general"]) == {"lock_background", "apply_changes_now"}


def test_choices_offer_exactly_the_allowed_values():
    assert tuple(value for value, _ in FIELDS["night_action"].options) == NIGHT_ACTIONS
    assert tuple(value for value, _ in FIELDS["lock_background"].options) == BACKGROUNDS


def test_new_fields_go_to_the_window_and_back():
    s = replace(Settings(), allowed_programs=("Zoom.exe", "Teams.exe"), night_action="awake", night_action_ack=("shutdown", "awake"), lock_background="yard")
    names = ("allowed_programs", "night_action", "night_action_ack", "lock_background")
    shown = {name: form_values(s)[name] for name in names}
    assert shown == {"allowed_programs": "Zoom.exe\nTeams.exe", "night_action": "awake", "night_action_ack": "shutdown awake", "lock_background": "yard"}
    assert apply_form(shown, Settings()) == s


def test_programs_are_completed_and_merged():
    new = apply_form({"allowed_programs": " Zoom \n\nzoom.EXE\nTeams.exe\n"}, Settings())
    assert new.allowed_programs == ("Zoom.exe", "Teams.exe")
    assert apply_form({"allowed_programs": ""}, new).allowed_programs == ()


def test_five_programs_fit_and_the_sixth_does_not():
    five = [f"p{n}.exe" for n in range(5)]
    assert apply_form({"allowed_programs": "\n".join(five + ["P0.exe"])}, Settings()).allowed_programs == tuple(five)
    with pytest.raises(FormError) as caught:
        apply_form({"allowed_programs": "\n".join(five + ["p5.exe"])}, Settings())
    assert (caught.value.key, caught.value.params["max"]) == ("settings_programs_full", 5)


@pytest.mark.parametrize(
    "typed, name",
    [
        ("Explorer.exe", "Explorer.exe"),
        ("explorer", "explorer.exe"),
        ("ApplicationFrameHost.exe", "ApplicationFrameHost.exe"),
        ("msedgewebview2.exe", "msedgewebview2.exe"),
        ("Antipererabotka.exe", "Antipererabotka.exe"),
        ("python.exe", "python.exe"),
        ("pythonw", "pythonw.exe"),
        ("C:\\Zoom\\Zoom.exe", "C:\\Zoom\\Zoom.exe"),
        (".exe", ".exe"),
        ("x" * 61, "x" * 61 + ".exe"),
    ],
)
def test_programs_that_cannot_be_listed_are_named(typed, name):
    with pytest.raises(FormError) as caught:
        apply_form({"allowed_programs": f"Zoom.exe\n{typed}"}, Settings())
    assert (caught.value.key, caught.value.params["name"]) == ("settings_error_program", name)


@pytest.mark.parametrize("action", ACK_ACTIONS)
def test_risky_action_needs_its_own_acknowledgement(action):
    others = " ".join(a for a in ACK_ACTIONS if a != action)
    for edits in ({"night_action": action}, {"night_action": action, "night_action_ack": others}):
        with pytest.raises(FormError) as caught:
            apply_form(edits, Settings())
        assert caught.value.key == "settings_error_ack"
    new = apply_form({"night_action": action, "night_action_ack": action}, Settings())
    assert (new.night_action, new.night_action_ack) == (action, (action,))
    again = apply_form({"night_action": "sleep"}, new)
    assert apply_form({"night_action": action}, again) == new  # один раз согласился: больше не спрашиваем


def test_other_edits_do_not_ask_for_the_acknowledgement():
    """Действие вписали в файл руками: ядро берёт обычный сон, а остальные настройки сохраняются."""
    s = replace(Settings(), night_action="shutdown")
    assert apply_form({"snooze_min": "12"}, s).snooze_min == 12


def test_unknown_choice_or_kind_is_a_programming_error_and_not_a_number():
    for field, value in ((FIELDS["night_action"], "5"), (Field("x", "settings_background", "colour", 0, 10), "5")):
        with pytest.raises(ValueError) as caught:
            _parse(field, value)
        assert not isinstance(caught.value, FormError)


def test_untouched_values_stay_exact():
    s = replace(Settings(), break_min_lock_s=100, snooze_min=7.25)
    assert form_values(s)["break_length_min"] == "1.67"
    assert apply_form({}, s) == s
    assert apply_form({"sleep_after_min": "12"}, s) == replace(s, sleep_after_min=12)


def test_edited_fields_are_converted():
    new = apply_form(
        {"break_interval_min": " 45 ", "break_length_min": "1,5", "flash_unlocks_per_night": "1", "break_presence": False},
        Settings(),
    )
    assert (new.break_interval_min, new.break_min_lock_s, new.flash_unlocks_per_night, new.break_presence) == (45, 90, 1, False)
    assert type(new.flash_unlocks_per_night) is int


@pytest.mark.parametrize(
    "edits, report, reminder, night, morning, cap",
    [
        ({"night_time": "23:00", "morning_time": "7:00"}, "22:45", "22:55", "23:00", "07:00", "07:00"),
        ({"night_time": "00:10", "report_before_min": "30"}, "23:40", "00:05", "00:10", "08:00", "08:00"),
        ({"night_time": "07.00", "report_before_min": "2"}, "06:58", "06:58", "07:00", "08:00", "08:00"),
        ({"report_before_min": "120"}, "00:00", "01:55", "02:00", "08:00", "08:00"),
    ],
)
def test_schedule_follows_bedtime(edits, report, reminder, night, morning, cap):
    new = apply_form(edits, Settings())
    assert (new.report_time, new.reminder_time, new.night_time, new.morning_time, new.ai_cap_time) == (report, reminder, night, morning, cap)


def test_cap_before_morning_keeps_its_distance_from_bedtime():
    new = apply_form({"night_time": "23:00", "morning_time": "07:00"}, Settings(ai_cap_time="04:00"))
    assert new.ai_cap_time == "01:00"  # 04:00 было через 2 часа после отбоя в 02:00


def test_zero_is_accepted_where_it_switches_a_way_off():
    new = apply_form({"flash_unlocks_per_night": "0", "emergency_wait_min": "0"}, Settings())
    assert (new.flash_unlocks_per_night, new.emergency_wait_min) == (0, 0)
    assert type(new.flash_unlocks_per_night) is int
    assert form_values(new)["flash_unlocks_per_night"] == "0"  # в окне показываем 0, а не пустое поле


def test_emergency_codes_can_be_zero_only_with_a_usb_key_and_a_flash_unlock():
    with pytest.raises(FormError) as caught:  # без ключа ночью не будет выхода
        apply_form({"emergency_unlocks_per_night": "0"}, Settings())
    assert caught.value.key == "settings_error_no_exit"
    assert apply_form({"emergency_unlocks_per_night": "0"}, Settings(), has_key=True).emergency_unlocks_per_night == 0
    with pytest.raises(FormError) as caught:  # ключ есть, но и флешке 0 раз
        apply_form({"emergency_unlocks_per_night": "0", "flash_unlocks_per_night": "0"}, Settings(), has_key=True)
    assert caught.value.key == "settings_error_no_exit"


def test_key_button_needs_a_key_and_a_flash_unlock_per_night():
    with pytest.raises(FormError) as caught:  # ключа ещё нет: кнопка ничего не откроет
        apply_form({"usb_one_click": True}, Settings())
    assert caught.value.key == "settings_error_one_click"
    with pytest.raises(FormError) as caught:  # ключ есть, но флешке ноль раз за ночь
        apply_form({"usb_one_click": True, "flash_unlocks_per_night": "0"}, Settings(), has_key=True)
    assert caught.value.key == "settings_error_one_click"
    with pytest.raises(FormError) as caught:  # кнопка уже включена, а счётчик флешки обнулили
        apply_form({"flash_unlocks_per_night": "0"}, replace(Settings(), usb_one_click=True), has_key=True)
    assert caught.value.key == "settings_error_one_click"
    assert apply_form({"usb_one_click": True}, Settings(), has_key=True).usb_one_click is True
    assert apply_form({"usb_one_click": False}, replace(Settings(), usb_one_click=True)).usb_one_click is False  # выключить можно и без ключа


def test_key_button_switch_is_true_or_false_in_the_file():
    assert settings_from_payload({}, has_key=True).usb_one_click is False
    assert settings_from_payload({"usb_one_click": True}, has_key=True).usb_one_click is True
    with pytest.raises(ConfigError):
        settings_from_payload({"usb_one_click": 1}, has_key=True)


@pytest.mark.parametrize("edits", [{"unlock_min": "0"}, {"usb_unlock_min": "0"}])
def test_unlock_minutes_still_start_at_one(edits):
    with pytest.raises(FormError) as caught:
        apply_form(edits, Settings())
    assert caught.value.key == "settings_error_number"


@pytest.mark.parametrize(
    "edits, key",
    [
        ({"night_time": "25:00"}, "settings_error_time"),
        ({"night_time": "два"}, "settings_error_time"),
        ({"break_interval_min": "abc"}, "settings_error_number"),
        ({"break_interval_min": "4"}, "settings_error_number"),
        ({"break_interval_min": "nan"}, "settings_error_number"),
        ({"break_length_min": "11"}, "settings_error_number"),
        ({"flash_unlocks_per_night": "1.5"}, "settings_error_integer"),
        ({"report_before_min": "0"}, "settings_error_integer"),
        ({"night_time": "08:00"}, "settings_error_order"),
        ({"night_time": "07:59"}, "settings_error_order"),
        ({"night_time": "09:00", "report_before_min": "60"}, "settings_error_order"),
    ],
)
def test_wrong_values_are_refused(edits, key):
    with pytest.raises(FormError) as caught:
        apply_form(edits, Settings())
    assert caught.value.key == key
    if "field" in caught.value.params:
        assert caught.value.params["field"] in RU
