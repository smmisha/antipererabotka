"""Поля окна настроек: из настроек в строки и обратно."""

from dataclasses import replace

import pytest

from app.config import ConfigError, Settings, settings_from_payload
from app.settings_form import FIELDS, SECTIONS, FormError, apply_form, form_values
from app.texts import RU


def test_every_field_and_error_has_a_text():
    keys = [title for title, _ in SECTIONS] + [field.label for field in FIELDS.values()]
    keys += ["settings_error_time", "settings_error_number", "settings_error_integer", "settings_error_order", "settings_error_no_exit", "settings_error_one_click"]
    assert [key for key in keys if key not in RU] == []


def test_defaults_shown_in_the_window():
    assert form_values(Settings()) == {
        "break_interval_min": "30",
        "break_length_min": "5",
        "snooze_min": "10",
        "break_presence": True,
        "night_time": "02:00",
        "morning_time": "08:00",
        "report_before_min": "15",
        "sleep_after_min": "10",
        "ai_mode_enabled": True,
        "apply_changes_now": False,
        "emergency_unlocks_per_night": "3",
        "emergency_wait_min": "1",
        "unlock_min": "30",
        "flash_unlocks_per_night": "7",
        "usb_unlock_min": "30",
        "usb_one_click": False,
    }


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
