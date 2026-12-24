"""Дневной предел, «Перерыв сейчас» из трея, разминка, запись на завтра и ночь в отчёте."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import config, settings_form
from app.config import Config, Settings
from app.core import Core, Event
from app.failsafe import ErrorThrottle
from app.report import NightSummary, active_s, night, summary, week
from app.runtime import MOVES, NOTE_DAYS, Runtime
from app.storage import Storage
from app.texts import TEXTS
from app.ui_card import Card
from app.ui_report import NOTE_MAX, ReportWindow
from test_exceptions import DAY, day, payloads
from test_power import Night
from test_ui_report import view as report_view

S = timedelta(seconds=1)
H = 3600.0


class Working(Night):
    """Человек работает. day_s — активное время за день, как его считает runtime."""

    day_s = 0.0

    def tick(self) -> None:
        self.day_s += 1
        core, real = self.core, self.core.tick
        core.tick = lambda *args, **kw: real(*args, day_s=self.day_s, **kw)
        try:
            super().tick()
        finally:
            del core.tick


def working(hours: float, minutes: int = 30, **changes) -> Working:
    person = Working(Settings(break_interval_min=minutes, **changes), start=DAY)
    person.typing, person.day_s = True, hours * H
    return person


def runtime(tmp_path, core: Core, language: str = "ru") -> Runtime:
    rt = Runtime.__new__(Runtime)
    rt.core, rt.data = core, tmp_path
    rt.cfg = Config(texts=TEXTS[language], language=language)
    rt.storage = Storage(tmp_path / "journal.sqlite3")
    rt._unflushed = 0.0
    rt.test = False
    rt._ai_last = (False, ())
    rt._throttle = ErrorThrottle()
    rt._report_data = rt._report_day = None
    return rt


# Дневной предел


def test_limit_tells_once_and_then_every_hour():
    person = working(9.99)
    person.run(DAY + timedelta(seconds=30))
    assert person.core.card == "" and person.times("day_limit") == []
    person.run(DAY + timedelta(seconds=40))
    assert person.core.card == "limit" and [p["level"] for _, p in payloads(person, "day_limit")] == [1]
    person.events += person.core.remind_ok(person.now)
    person.run(DAY + timedelta(minutes=20))
    assert person.core.card == "" and len(person.times("day_limit")) == 1
    person.day_s = 11 * H
    person.run(person.now + 2 * S)
    assert person.core.card == "limit" and person.core.limit_level == 2


def test_zero_means_no_limit():
    person = working(20, day_limit_h=0)
    person.run(DAY + timedelta(minutes=5))
    assert person.core.card == "" and person.core.interval_min == 30


def test_after_the_limit_breaks_come_more_often():
    person = working(10.5)
    person.run(DAY + timedelta(minutes=19))
    assert person.core.interval_min == 20 and person.times("break_warning") == []
    person.run(DAY + timedelta(minutes=20, seconds=2))
    assert len(person.times("break_warning")) == 1 and person.core.break_visible


def test_limit_in_the_middle_of_a_stretch_does_not_lock_without_a_warning():
    """Предел пришёл на 25-й минуте из 30, а короткий интервал — 20: этот отрезок доходит до своих 30 минут."""
    person = working(10 - 25 / 60)
    person.run(DAY + timedelta(minutes=29, seconds=55))
    assert person.core.limit_level == 1 and not person.core.break_visible and len(person.times("break_warning")) == 1
    person.run(DAY + timedelta(minutes=30, seconds=2))
    assert person.core.break_visible
    person.run(person.now + timedelta(minutes=5))
    person.events += person.core.water_drunk(person.now)
    person.tick()
    assert person.core.interval_min == 20


@pytest.mark.parametrize("full, shorter", [(60, 40), (45, 30), (30, 20), (6, 5), (5, 5)])
def test_shorter_interval_is_two_thirds_but_not_less_than_five(full, shorter):
    assert Core(Settings(break_interval_min=full), DAY).shorter_interval_min == shorter


def test_new_day_starts_the_limit_again():
    person = working(12)
    person.run(DAY + 3 * S)
    person.events += person.core.remind_ok(person.now)
    person.day_s = 0
    person.run(person.now + 3 * S)
    assert person.core._limit_seen == 0


def test_break_card_goes_before_the_limit():
    """Программа держит перерыв: в углу «Встань», а о пределе скажем, когда место освободится."""
    person = working(9.95, minutes=2)
    person.program = "Zoom.exe"
    person.run(DAY + timedelta(minutes=4))
    assert person.core.card == "due" and person.times("day_limit") == []


def test_restart_does_not_repeat_the_limit(tmp_path):
    core = Core(Settings(), DAY)
    rt = runtime(tmp_path, core)
    rt.storage.add_active(DAY - timedelta(hours=1), 10.2 * H)
    rt.storage.log([Event("day_limit", DAY - timedelta(hours=30), {"level": 5}), Event("day_limit", DAY - timedelta(minutes=5), {"level": 1})])
    assert rt._day_active(DAY) == 10.2 * H
    assert core._limit_seen == 1
    core.tick(DAY, 0.0, 1000, 1e9, day_s=rt._day_active(DAY))
    core.tick(DAY + S, 0.0, 2000, 1e9 + 1, day_s=rt._day_active(DAY + S))
    assert core.card == ""


def test_unreadable_journal_does_not_stop_the_loop(tmp_path):
    rt = runtime(tmp_path, Core(Settings(), DAY))
    rt._unflushed = 7.0
    rt._day_mark, rt._day_saved = DAY.date(), 100.0  # прочитано раньше
    rt.storage.close()
    assert rt._day_active(DAY) == 107.0
    assert "Traceback" in (tmp_path / "error.log").read_text(encoding="utf-8")


def test_update_leaves_the_limit_off(tmp_path):
    """В файле 1.0.3.0 предела нет: после обновления он не включается сам."""
    old = {k: v for k, v in config.settings_payload(Settings()).items() if k not in ("day_limit_h", "break_move")}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"settings": old}), encoding="utf-8")
    s = config.load(path).settings
    assert (s.day_limit_h, s.break_move) == (0, True)
    assert config.settings_from_payload(json.loads(json.dumps(old)), has_key=False) == s


def test_first_save_keeps_the_limit_and_an_updated_user_can_switch_it_on(tmp_path):
    fresh = tmp_path / "config.json"
    config.load_for_start(fresh)  # первый запуск создаёт файл
    cfg = config.load(fresh)
    cfg.settings = settings_form.apply_form({}, cfg.settings, has_key=False)
    config.save(fresh, cfg)
    assert config.load(fresh).settings.day_limit_h == 10
    old = {k: v for k, v in config.settings_payload(Settings()).items() if k != "day_limit_h"}
    fresh.write_text(json.dumps({"settings": old}), encoding="utf-8")
    cfg = config.load(fresh)
    cfg.settings = settings_form.apply_form({"day_limit_h": "10"}, cfg.settings, has_key=False)
    config.save(fresh, cfg)
    assert json.loads(fresh.read_text(encoding="utf-8"))["settings"]["day_limit_h"] == 10


def test_cards_of_the_day_keep_quiet_during_a_call():
    person = working(9.99, minutes=60)
    person.call = True
    person.core.note = "Позвонить в банк"
    person.run(DAY + timedelta(minutes=2))
    assert person.core.card == "" and person.core.limit_level == 1
    person.call = False
    person.run(person.now + 2 * S)
    assert person.core.card == "note"
    person.events += person.core.remind_ok(person.now)
    person.run(person.now + 2 * S)
    assert person.core.card == "limit"


def test_unread_limit_card_does_not_come_back_for_the_hour_it_already_showed():
    person = working(10, minutes=60)
    person.run(DAY + 2 * S)
    person.day_s = 11 * H
    person.run(person.now + 2 * S)
    person.events += person.core.remind_ok(person.now)
    person.run(person.now + 2 * S)
    assert person.core.card == ""


def test_cards_left_open_do_not_live_through_the_night():
    evening = datetime(2026, 10, 27, 1, 44, 50)
    person = Working(Settings(), start=evening)
    person.typing, person.day_s = True, 11 * H
    person.run(evening + 5 * S)
    assert person.core.card == "limit"
    person.run(evening + 20 * S)
    assert person.core.card == ""
    person.pass_asleep(7 * 3600)
    person.day_s, person.core.note = 0, "Утро"
    person.run(person.now + 3 * S)
    assert person.core.card == "note" and person.core._limit_seen == 0


# Перерыв сейчас


def test_time_under_a_manual_break_does_not_bring_the_next_one_closer():
    person = working(1)
    person.run(DAY + timedelta(minutes=28, seconds=30))
    active = person.core.active_s
    person.events += person.core.break_now(person.now)
    person.run(person.now + timedelta(seconds=100))
    person.events += person.core.snooze(person.now)
    assert person.core.active_s == active
    person.run(person.now + timedelta(seconds=60))
    assert not person.core.break_visible and len(person.times("break_warning")) == 1


def test_break_from_the_tray_counts_and_does_not_shift_anything_when_cancelled():
    night_ = day(30)
    night_.run(DAY + timedelta(minutes=10))
    active = night_.core.active_s
    night_.events += night_.core.break_now(night_.now)
    assert night_.core.break_visible and night_.core.manual_break and payloads(night_, "break_shown") == [(night_.now, {"manual": True})]
    assert night_.core.heartbeat_state() == "break" and not night_.core.can_break_now(night_.now)
    night_.events += night_.core.snooze(night_.now)
    assert not night_.core.break_visible and night_.core.active_s == active and not night_.core.snoozed
    assert payloads(night_, "break_cancelled") == [(night_.now, {"reason": "user"})]
    night_.events += night_.core.break_now(night_.now)
    night_.typing = False
    night_.run(night_.now + timedelta(minutes=5))
    night_.events += night_.core.water_drunk(night_.now)
    assert not night_.core.break_visible and night_.core.active_s == 0 and not night_.core.manual_break
    assert len(night_.times("water_drunk")) == 1


def test_call_takes_the_manual_break_away_without_a_card():
    person = working(1)
    person.run(DAY + timedelta(minutes=5))
    person.events += person.core.break_now(person.now)
    person.call = True
    person.run(person.now + timedelta(minutes=2))
    assert not person.core.break_visible and person.core.card == "" and person.times("break_postponed") == []
    assert not person.core.can_break_now(person.now)
    person.call = False
    person.run(person.now + timedelta(minutes=2))
    assert not person.core.break_visible and person.core.can_break_now(person.now)


def test_from_the_tray_it_is_the_same_as_the_button_on_the_card():
    held = day()
    held.program = "Zoom.exe"
    held.run(DAY + timedelta(minutes=5, seconds=1))
    assert held.core.card == "due" and held.core.can_break_now(held.now)
    held.events += held.core.break_now(held.now)
    assert held.core.card == "walk" and not held.core.break_visible


def test_no_break_from_the_tray_at_night_or_before_the_setup():
    for core, when in ((Core(Settings(), DAY, setup_open=True), DAY), (Core(Settings(), DAY), datetime(2026, 10, 27, 1, 50))):
        assert not core.can_break_now(when) and core.break_now(when) == []


# Разминка


def test_movement_changes_every_break_and_can_be_switched_off(tmp_path, monkeypatch):
    core = Core(Settings(), DAY)
    rt = runtime(tmp_path, core)
    rt.presence = SimpleNamespace(present=None, start=lambda: None, stop=lambda: None)
    shown = []
    rt.lock = SimpleNamespace(show=lambda kind, view: shown.append(view["move"]), hide=lambda: None)
    rt.guard = SimpleNamespace(active=True, start=lambda: True, stop=lambda: None)
    rt.report = rt.warn = rt.settings_ui = SimpleNamespace(hide=lambda: None, close=lambda: None, refresh=lambda status: None)
    rt.tray = SimpleNamespace(set_title=lambda text: None, refresh_menu=lambda: None)
    rt._lock_kind, rt._paint, rt._pause_media, rt._tray_title = None, lambda: None, lambda now: None, lambda now: ""
    for _ in range(12):
        core.break_now(DAY)
        rt._sync_ui(DAY)
        rt._sync_ui(DAY)
        core.snooze(DAY)
        rt._sync_ui(DAY)
    assert shown[::2] == shown[1::2] and all(shown)  # посреди перерыва не меняется
    assert all(a != b for a, b in zip(shown[::2], shown[2::2]))
    rt.cfg.settings = replace(Settings(), break_move=False)
    assert rt._break_view(DAY)["move"] == ""


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_there_is_a_text_for_every_movement(language):
    assert {key for key in TEXTS[language] if key.startswith("move_")} == {f"move_{n}" for n in range(1, MOVES + 1)}


def test_look_of_the_screen_changes_right_away():
    core = Core(Settings(), DAY)
    core.request_settings(Settings(break_move=False), DAY)
    assert core.s.break_move is False and core.pending_settings is None


# Запись на завтра

EVENING = datetime(2026, 10, 27, 1, 50)  # ночь 26-го
MORNING = datetime(2026, 10, 27, 9, 0)


def test_note_is_shown_in_the_morning_until_it_is_read(tmp_path):
    rt = runtime(tmp_path, Core(Settings(), EVENING))
    rt._day_active(EVENING)
    rt.storage.log([Event("evening_note", EVENING, {"text": "черновик"}), Event("evening_note", EVENING + S, {"text": "Дописать отчёт"})])
    rt = runtime(tmp_path, Core(Settings(), EVENING))  # перезапуск ночью: поле не пустеет
    rt._day_active(EVENING + 2 * S)
    assert rt._note == "Дописать отчёт" and rt.core.note == ""
    rt._day_active(MORNING)
    assert rt.core.note == "Дописать отчёт" and rt._note == ""
    rt.core.tick(MORNING, 900.0, 1000, 1e9)
    assert rt.core.card == ""  # за компьютером никого
    rt.core.tick(MORNING + S, 0.0, 2000, 1e9 + 1)
    assert rt.core.card == "note" and rt._reminder_view(MORNING, "note")["lines"] == ["Дописать отчёт"]
    rt.storage.log(rt.core.remind_ok(MORNING + S))
    rt = runtime(tmp_path, Core(Settings(), MORNING))
    rt._day_active(MORNING + 2 * S)
    assert rt.core.note == ""


def test_note_waits_for_the_first_working_day_and_an_erased_one_is_gone(tmp_path):
    rt = runtime(tmp_path, Core(Settings(), EVENING))
    rt.storage.log([Event("evening_note", EVENING, {"text": "После выходных"})])
    rt._day_active(MORNING + timedelta(days=3))
    assert rt.core.note == "После выходных"
    rt._day_active(MORNING + timedelta(days=NOTE_DAYS + 1))
    assert rt.core.note == ""
    rt.storage.log([Event("evening_note", EVENING + S, {"text": ""}), Event("evening_note", EVENING - S, {"text": 5})])
    rt._day_active(MORNING)
    assert rt.core.note == ""


def test_break_does_not_lose_the_unread_note():
    person = working(1, minutes=2)
    person.core.note = "Позвонить в банк"
    person.run(DAY + timedelta(minutes=2, seconds=5))
    assert person.core.break_visible and person.core.card == ""
    person.typing = False
    person.run(person.now + timedelta(minutes=5))
    person.events += person.core.water_drunk(person.now)
    person.typing = True
    person.run(person.now + 2 * S)
    assert person.core.card == "note"


def note_view(text=""):
    t = TEXTS["ru"]
    return {**report_view(), "note": {"label": t["note_label"], "text": text}}


def test_typed_note_survives_the_window(root):
    saved = []
    win = ReportWindow(root, lambda: None, lambda on: None, saved.append)
    win.show(note_view("старое"))
    win._note_var.set("  новое ")
    win.show(note_view("старое"))
    assert win._note_var.get() == "  новое "  # показ раз в секунду набранное не затирает
    win.hide()  # блокировка наступила раньше, чем истекла пауза
    assert saved == ["новое"]
    win.show(note_view("новое"))
    win.hide()
    assert saved == ["новое"]
    win.show(note_view())
    win._note_var.set("я" * (NOTE_MAX + 50))
    win.hide()
    assert saved[-1] == "я" * NOTE_MAX


def test_window_opened_by_day_gets_the_field_when_the_report_time_comes(root):
    win = ReportWindow(root, lambda: None, lambda on: None)
    win.show({**report_view(), "note": None})
    first = win.win
    win.show(note_view())
    assert win.win is not first and win._note_var is not None
    win.hide()


def test_note_is_written_only_when_it_changed(tmp_path):
    rt = runtime(tmp_path, Core(Settings(), EVENING))
    for text in ("раз", "раз", "два", ""):
        rt.save_note(text)
    rows = rt.storage.events_since(("evening_note",), datetime(2000, 1, 1))
    assert [data["text"] for _, _, data in rows] == ["раз", "два", ""]


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_new_cards_fit(root, tmp_path, language):
    core = Core(Settings(), DAY)
    core.note = "Ж" * NOTE_MAX
    rt = runtime(tmp_path, core, language)
    card = Card(root, brand=rt._brand)
    for name in ("note", "limit"):
        card.show(rt._reminder_view(DAY, name))
        root.update()
        assert card.win.winfo_rooty() >= 0 and card.win.winfo_width() < 900
    card.hide()


# Ночь в отчёте


def night_journal(tmp_path) -> Storage:
    store = Storage(tmp_path / "night.sqlite3")
    store.log([
        Event("app_start", datetime(2026, 10, 25, 9, 0)),
        Event("unlock", datetime(2026, 10, 26, 3, 0), {"method": "usb_code"}),
        Event("bypass", datetime(2026, 10, 26, 4, 0), {"reason": "clock"}),
        Event("unlock", datetime(2026, 10, 27, 3, 0), {"method": "emergency"}),
    ])
    return store


def test_night_belongs_to_the_day_it_ends(tmp_path):
    store = night_journal(tmp_path)
    assert night(store, date(2026, 10, 25), Settings()) == NightSummary(date(2026, 10, 25), emergency=0, usb=1, bypass=1, restart=0, ai_min=0)
    assert night(store, date(2026, 10, 26), Settings()).emergency == 1
    assert night(store, date(2026, 10, 24), Settings()) is None  # журнала ещё не было


def test_work_after_a_night_unlock_counts_for_the_same_day(tmp_path):
    store = night_journal(tmp_path)
    store.add_active(datetime(2026, 10, 26, 3, 10), H)
    assert active_s(store, date(2026, 10, 25), Settings()) == H and active_s(store, date(2026, 10, 26), Settings()) == 0
    assert dict(week(store, date(2026, 10, 25), Settings(), days=1)) == {date(2026, 10, 25): 1.0}


def test_night_work_reaches_the_journal_only_while_the_screen_is_open():
    person = Working(Settings(night_action="awake", night_action_ack="awake"), start=datetime(2026, 10, 26, 1, 59, 50))
    person.typing = True
    person.run(datetime(2026, 10, 26, 2, 5))
    assert person.core.lock_visible
    assert person.core.take_active_s() < 12  # только до блокировки: ввод кода — не работа
    person.accept_code()
    person.run(person.now + timedelta(minutes=2))
    assert not person.core.lock_visible
    person.core.take_active_s()
    before = person.core.active_s
    person.run(person.now + timedelta(minutes=10))
    assert person.core.take_active_s() == 600 and person.core.active_s == before


def test_bypass_noticed_in_the_morning_belongs_to_the_night(tmp_path):
    """Программу сняли в 03:00, а запустили в 09:00: ночь не должна выглядеть чистой."""
    store = Storage(tmp_path / "late.sqlite3")
    store.log([
        Event("app_start", datetime(2026, 10, 25, 9, 0)),
        Event("bypass", datetime(2026, 10, 26, 9, 0), {"reason": "restart", "was": "night"}),
        Event("restart_during_lock", datetime(2026, 10, 26, 9, 1), {"was": "night"}),
        Event("bypass", datetime(2026, 10, 26, 15, 0), {"reason": "restart", "was": "break"}),
    ])
    past = night(store, date(2026, 10, 25), Settings())
    assert (past.bypass, past.restart) == (1, 1)
    today = summary(store, date(2026, 10, 26), Settings())
    assert (today.bypass, today.restart) == (1, 0)


@pytest.mark.parametrize("at, delta, owner", [(datetime(2026, 10, 27, 1, 30), -3600, 26), (datetime(2026, 10, 26, 9, 0), 21600, 25)])
def test_clock_moved_under_the_lock_belongs_to_that_night(tmp_path, at, delta, owner):
    store = Storage(tmp_path / "clock.sqlite3")
    store.log([Event("app_start", datetime(2026, 10, 24, 9, 0)), Event("clock_change", at, {"delta_s": delta}), Event("bypass", at, {"reason": "clock"})])
    assert [d for d in (25, 26) if night(store, date(2026, 10, d), Settings()).bypass] == [owner]
    assert summary(store, date(2026, 10, 26), Settings()).bypass == 0


def test_mode_that_ends_in_the_morning_is_counted(tmp_path):
    store = night_journal(tmp_path)
    store.log([
        Event("ai_mode_start", datetime(2026, 10, 26, 2, 0), {}),
        Event("ai_mode_end", datetime(2026, 10, 26, 8, 0, 1), {"reason": "morning"}),
    ])
    assert night(store, date(2026, 10, 25), Settings()).ai_min == 360


def test_report_shows_the_last_night_by_day_and_the_current_one_at_night(tmp_path):
    store = night_journal(tmp_path)
    core = Core(Settings(), DAY)
    rt = runtime(tmp_path, core)
    rt.storage = store
    by_day = rt._report_view(datetime(2026, 10, 26, 14, 0))
    assert by_day["night_title"] == "Ночь с 25.10 на 26.10" and by_day["note"] is None
    assert by_day["night"] == ["Разблокировок флешкой: 1", "Обходов: 1"]
    evening = rt._report_view(datetime(2026, 10, 27, 1, 50))
    assert evening["night_title"] == "Ночь с 25.10 на 26.10" and evening["note"]["text"] == ""
    unlocked = rt._report_view(datetime(2026, 10, 27, 3, 5))
    assert unlocked["night_title"] == "Ночь с 26.10 на 27.10" and unlocked["night"] == ["Экстренных разблокировок: 1"]
    quiet = rt._report_view(datetime(2026, 10, 28, 14, 0))
    assert quiet["night"] == ["Без разблокировок и обходов"]
