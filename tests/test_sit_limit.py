"""Полная блокировка: перерыва не было sit_limit_h, а экран держит программа из списка или звонок."""

import json
from datetime import timedelta

import pytest

from app import config
from app.config import Settings
from app.core import SIT_BACK_S, SIT_CALL_S, Core, Event
from app.report import summary
from app.runtime import Runtime
from app.texts import TEXTS
from app.ui_lock import LockScreen
from test_day_features import runtime
from test_exceptions import DAY, payloads
from test_power import Night
from test_power_runtime import make_world  # noqa: F401 — фикстура

M = timedelta(minutes=1)
S = timedelta(seconds=1)
LIMIT = DAY + 60 * M


def gamer(call: bool = False, **changes) -> Night:
    """Работает в программе из списка: перерыв раз в 30 минут, полная блокировка через час."""
    person = Night(Settings(**{"break_interval_min": 30, "break_min_lock_s": 180, "sit_limit_h": 1, "day_limit_h": 0, **changes}), start=DAY)
    person.typing = True
    if call:
        person.call = True
    else:
        person.program = "Game.exe"
    return person


def locked(person: Night) -> Night:
    person.run(LIMIT + 5 * S)
    assert person.core.sit_lock and person.core.break_visible
    return person


def test_warns_ten_minutes_and_a_minute_before_and_then_locks():
    person = gamer()
    person.run(LIMIT - 10 * M - 5 * S)
    assert person.times("sit_warning") == []
    person.run(LIMIT - 10 * M + 5 * S)
    assert person.core.card == "sit" and 590 <= person.core.sit_card_left <= 600
    person.run(LIMIT - 7 * M)
    assert person.core.card == "strip" and person.core.sit_card_left > 400
    person.run(LIMIT - 55 * S)
    assert person.core.card == "sit" and not person.core.break_visible
    person.run(LIMIT - 5 * S)
    assert not person.core.break_visible
    person.run(LIMIT + 5 * S)
    assert person.core.sit_lock and person.core.card == "" and person.core.heartbeat_state() == "break"
    assert [p["left_s"] for _, p in payloads(person, "sit_warning")] == [600, 60]
    assert payloads(person, "break_shown")[-1][1]["sit"] is True


def test_zero_keeps_the_old_behaviour():
    person = gamer(sit_limit_h=0)
    person.run(DAY + 300 * M)
    assert not person.core.break_visible and person.times("sit_warning") == []


def test_program_and_call_do_not_remove_the_lock():
    person = locked(gamer())
    person.call = True
    person.run(person.now + M)
    assert person.core.sit_lock and person.core.break_visible


def test_break_resets_the_count():
    person = locked(gamer())
    person.typing = False
    person.run(person.now + 3 * M)
    assert not person.core.sit_skip_available(person.now) and not person.core.sit_code_available(person.now)
    assert not person.core.break_visible and person.core.card in ("done", "water")
    assert payloads(person, "break_done")[-1][1]["stretch_s"] >= 3590 and person.times("water_drunk") == []
    person.typing = True
    start = person.now
    person.run(start + 58 * M)
    assert not person.core.break_visible and person.times("sit_skip") == []
    person.run(start + 60 * M + 5 * S)
    assert person.core.sit_lock


def test_first_early_unlock_is_free_and_the_lock_comes_back():
    person = locked(gamer())
    assert person.core.sit_skip_available(person.now) and not person.core.sit_code_available(person.now)
    assert person.core.submit(person.now, person.wall, person.core.emergency_code, None) == "wrong"
    person.events += person.core.snooze(person.now)
    opened = person.now
    assert not person.core.break_visible
    person.run(opened + timedelta(seconds=SIT_BACK_S) - 2 * M)
    assert not person.core.break_visible and person.core.sit_card_left is not None
    person.run(opened + timedelta(seconds=SIT_BACK_S) + 5 * S)
    assert person.core.sit_lock


def second(person: Night) -> Night:
    locked(person)
    person.events += person.core.snooze(person.now)
    person.run(person.now + timedelta(seconds=SIT_BACK_S) + 5 * S)
    assert person.core.sit_lock
    return person


def test_second_time_only_the_code_opens():
    person = second(gamer())
    assert not person.core.sit_skip_available(person.now) and person.core.snooze(person.now) == []
    assert person.core.break_visible
    assert person.core.submit(person.now, person.wall, "нет", None) == "wrong"
    used = person.core.emergency_used
    assert person.core.submit(person.now, person.wall, person.core.emergency_code, None) == ""
    person.tick()
    assert not person.core.break_visible and person.core.emergency_used == used  # ночные попытки не тратятся
    assert [p["method"] for _, p in payloads(person, "sit_skip")] == ["button", "code"]


@pytest.mark.parametrize("one_click", [True, False])
def test_usb_key_opens_the_second_lock_with_one_click_only(tmp_path, one_click):
    person = locked(gamer(usb_one_click=one_click))
    assert person.core.key_unlock(person.now, "ключ") == "wrong"  # пока есть бесплатная кнопка, ключ не нужен
    person.events += person.core.snooze(person.now)
    person.run(person.now + timedelta(seconds=SIT_BACK_S) + 5 * S)
    rt = runtime(tmp_path, person.core)
    rt.presence, rt.flash_secret = type("P", (), {"present": None})(), "ключ"
    assert bool(rt._break_view(person.now)["key"]) is one_click
    assert person.core.key_unlock(person.now, "ключ") == ("" if one_click else "wrong")
    person.tick()
    assert person.core.break_visible is not one_click and person.core.flash_used == 0


def test_second_lock_still_ends_by_itself():
    person = second(gamer())
    person.typing = False
    person.run(person.now + 3 * M)
    assert len(person.times("break_done")) == 1 and not person.core.break_visible


def test_program_closed_after_the_early_unlock_does_not_drop_the_lock():
    person = locked(gamer())
    person.events += person.core.snooze(person.now)
    opened, person.program = person.now, ""
    person.run(opened + timedelta(seconds=SIT_BACK_S) - 5 * S)
    assert not person.core.break_visible
    person.run(opened + timedelta(seconds=SIT_BACK_S) + 5 * S)
    assert person.core.sit_lock


def test_walk_before_the_lock_counts_as_the_break():
    person = gamer()
    person.run(LIMIT - 2 * M)
    person.events += person.core.remind_go(person.now)
    person.typing = False
    person.run(LIMIT + 2 * M)
    assert len(person.times("break_done")) == 1 and not person.core.break_visible


def test_walk_after_the_early_unlock_counts_too():
    person = locked(gamer())
    person.events += person.core.snooze(person.now)
    person.run(person.now + 25 * M)
    assert person.core.card in ("sit", "strip")
    person.events += person.core.remind_go(person.now)
    person.typing = False
    person.run(person.now + 10 * M)
    assert len(person.times("break_done")) == 1 and not person.core.break_visible


def test_interrupted_walk_does_not_stop_the_lock():
    person = gamer()
    person.run(LIMIT - 2 * M)
    person.events += person.core.remind_go(person.now)
    person.run(LIMIT + 5 * S)
    assert len(person.times("break_interrupted")) == 1 and person.core.sit_lock


def test_call_postpones_for_half_an_hour_at_most():
    person = gamer(call=True)
    person.run(LIMIT + timedelta(seconds=SIT_CALL_S) - 5 * S)
    assert not person.core.break_visible and len(person.times("sit_warning")) == 2
    person.run(LIMIT + timedelta(seconds=SIT_CALL_S) + 5 * S)
    assert person.core.sit_lock


def test_end_of_a_long_call_still_gives_a_minute():
    person = gamer(call=True)
    person.program = "Zoom.exe"
    person.run(LIMIT + 10 * M)
    person.call = False
    ended = person.now
    person.run(ended + 50 * S)
    assert person.core.card == "sit" and not person.core.break_visible
    person.run(ended + 65 * S)
    assert person.core.sit_lock


def test_call_started_in_the_last_minute_moves_the_lock():
    person = gamer()
    person.run(LIMIT - 30 * S)
    person.call = True
    person.run(LIMIT + M)
    assert not person.core.break_visible and person.core.sit_card_left is None and person.core.card == "strip"


def test_new_day_gives_the_button_back():
    person = gamer()
    person.core.restore_sit_skip(DAY - timedelta(days=1))
    assert locked(person).core.sit_skip_available(person.now)


def test_restart_does_not_give_the_button_back(tmp_path):
    core = Core(Settings(), DAY)
    rt = runtime(tmp_path, core)
    rt.storage.log([Event("sit_skip", DAY - M, {"method": "button", "left_s": 100})])
    rt._day_active(DAY)
    core.sit_lock, core.break_since = True, DAY
    assert not core.sit_skip_available(DAY) and core.sit_code_available(DAY)
    assert summary(rt.storage, DAY.date(), core.s).sit == 1


def test_restart_during_the_lock_does_not_give_another_hour():
    person = locked(gamer())
    again = gamer()
    again.core.restore_active(person.core.active_s)
    again.run(DAY + 65 * S)
    assert again.core.sit_lock


def test_film_without_input_still_locks_once_the_break_is_due():
    person = gamer()
    person.run(DAY + 35 * M)
    person.typing = False
    person.run(LIMIT + 5 * S)
    assert person.core.sit_lock and person.times("idle_break") == []


def test_hands_off_after_the_early_unlock_does_not_cancel_the_return():
    person = locked(gamer())
    person.events += person.core.snooze(person.now)
    person.typing = False
    person.run(person.now + timedelta(seconds=SIT_BACK_S) + 5 * S)
    assert person.core.sit_lock and person.times("idle_break") == []


def test_rule_is_for_the_day_only():
    person = Night(Settings(break_interval_min=30, sit_limit_h=1), start=DAY.replace(hour=1, minute=20) + timedelta(days=1))
    person.typing, person.program = True, "Game.exe"
    person.run(person.now + 150 * M)
    assert person.core.card == "night" and person.times("sit_warning") == [] and not person.core.break_visible


def test_night_removes_the_lock():
    person = Night(Settings(break_interval_min=30, sit_limit_h=1), start=DAY.replace(hour=1, minute=44) + timedelta(days=1))
    person.typing, person.program = True, "Game.exe"
    person.core.restore_active(3700)
    person.core._sit_wait_s = 1.0
    person.run(person.now + 5 * S)
    assert person.core.sit_lock
    person.run(person.now + 2 * M)
    assert not person.core.sit_lock and not person.core.break_visible


def test_update_leaves_it_off_and_new_installs_get_four_hours(tmp_path):
    old = {k: v for k, v in config.settings_payload(Settings()).items() if k != "sit_limit_h"}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"settings": old}), encoding="utf-8")
    assert config.load(path).settings.sit_limit_h == 0
    assert config.settings_from_payload(json.loads(json.dumps(old)), has_key=False).sit_limit_h == 0
    assert Settings().sit_limit_h == 4


@pytest.mark.parametrize("language", list(TEXTS))
def test_views_of_both_locks_and_cards(tmp_path, language):
    person = locked(gamer())
    rt = runtime(tmp_path, person.core, language)
    rt.presence, rt.flash_secret = type("P", (), {"present": None})(), None
    first = rt._break_view(person.now)
    assert first["snooze"] and first["note"] and "code" not in first
    person.events += person.core.snooze(person.now)
    person.run(person.now + timedelta(seconds=SIT_BACK_S) - 5 * M)
    for card in ("sit", "strip"):
        assert "{" not in str(rt._reminder_view(person.now, card)["title"])
    person.run(person.now + 5 * M + 5 * S)
    view = rt._break_view(person.now)
    assert view["code"] == person.core.emergency_code and not view["snooze"]


def test_code_field_appears_and_leaves_with_the_lock(root):
    typed = []
    screen = LockScreen(root, on_water=lambda: None, on_snooze=lambda: None, on_code=lambda text: typed.append(text) or "Код не совпал")
    plain = {"title": "Т", "countdown": "3", "water_enabled": False, "water_text": "В", "snooze": "", "banner": ""}
    coded = {**plain, "note": "Н", "code": "AbCd", "code_timer": "1", "hint": "П", "check": "Проверить"}
    try:
        screen.show("break", plain)
        assert "entry" not in screen._wins[0][1]
        screen.show("break", coded)
        w = screen._wins[0][1]
        assert screen._entry is w["entry"] and w["entry"].winfo_manager()
        w["entry"].insert(0, "xyz")
        w["check"].invoke()
        assert typed == ["xyz"] and w["message"].cget("text") == "Код не совпал"
        screen.show("break", plain)
        assert not w["entry"].winfo_manager() and not w["code"].winfo_manager()
    finally:
        screen.hide()


def test_whole_program_locks_over_a_listed_program_and_a_call(make_world):
    """Настоящий цикл программы: список программ, звонок, экран, перехват клавиш, журнал и перезапуск."""
    start = DAY.replace(hour=12)
    w = make_world(Settings(break_interval_min=5, break_min_lock_s=60, sit_limit_h=0.25, day_limit_h=0, allowed_programs=("Game.exe",)), start=start)
    w.front = "Game.exe"
    w.start()

    def work(minutes: float) -> None:
        until = w.now + timedelta(minutes=minutes)
        while w.now < until:
            w.last_input = w.now
            w.step()

    work(14.5)
    assert w.rt.lock.mode is None and w.rt.core.card == "sit"
    work(0.7)
    assert w.rt.lock.mode == "break" and w.rt.guard.active and w.rt.lock.view["snooze"] == TEXTS["ru"]["sit_skip"]
    w.registry_call = True
    work(0.2)
    assert w.rt.lock.mode == "break"
    w.registry_call = False
    w.rt.snooze()
    work(0.1)
    assert w.rt.lock.mode is None and not w.rt.guard.active
    w.restart()
    work(1.5)  # после перезапуска экран возвращается через минуту, а бесплатной кнопки сегодня уже нет
    assert w.rt.lock.mode == "break" and w.rt.lock.view["code"] and not w.rt.lock.view["snooze"]
    assert w.rt.emergency("нет") == TEXTS["ru"]["night_code_wrong"]
    w.run(w.now + timedelta(seconds=60))
    assert w.rt.lock.mode is None and not w.rt.guard.active
    kinds = [kind for _, kind, _ in w.rows("sit_skip", "break_done", "bypass", "water_drunk")]
    assert kinds == ["sit_skip", "break_done"] and w.errors() == ""
