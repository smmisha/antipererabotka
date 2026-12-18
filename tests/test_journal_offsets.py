"""Строки журнала с часовым поясом (правка журнала вручную) переводятся в местное время, как время ядра.

Пояс строк в тестах трёх видов.
Сдвинутый от пояса машины на 5 часов в одну или другую сторону (shifted): чтение events, events_since и last_beat, сердцебиение при запуске (свежее и устаревшее), обход в start(), первая настройка. Текст такой строки не совпадает с местным временем, поэтому чтение без перевода даёт другой момент.
Пояс машины (with_machine_offset): одна строка в тесте чтения events, читаемая строка в тесте пропуска, разблокировка, экстренный код и режим «ИИ». Местное время такой строки совпадает с текстом, поэтому тест проверяет принятие строки, а не перевод. Сценарные тесты берут этот пояс, потому что окна SQL сравнивают текст, и строка должна попасть в своё окно по тексту: они проверяют, что вызывающий код принимает переведённое время.
Фиксированный: буква Z (UTC) в тесте чтения events, порядок строк (-12:00 и +00:00) и строки года 0001 (+05:00). Буква Z проверяет перевод на любой машине, кроме машины с поясом UTC: там она совпадает с местным временем. Порядок ловит отсутствие перевода, но не выбор пояса: перевод в UTC даёт тот же порядок.
Ограничения, которые тестами не закреплены (сравнение по тексту в окнах и в ended_since, повторный час перехода на зимнее время, время вне диапазона системы в heartbeat), записаны в RELEASE_CHECKLIST.md.
"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app import config
from app.config import Settings
from app.core import Core
from app.report import summary
from app.runtime import Runtime
from app.storage import Storage

SETTINGS = Settings()
LOCAL = datetime(2026, 12, 17, 2, 30)  # местное время строки с поясом
WIDE = (datetime(2026, 12, 14), datetime(2026, 12, 20))  # окно с запасом: строка со сдвигом пояса попадает в него на любом поясе машины


def with_machine_offset(local):
    """Тот же момент с поясом машины: текст совпадает с местным временем, поэтому окна SQL его находят."""
    return local.astimezone().isoformat(timespec="seconds")


def shifted(local, hours):
    """Тот же момент с поясом, сдвинутым от пояса машины на hours часов: текст заведомо не совпадает с местным временем."""
    offset = local.astimezone().utcoffset() + timedelta(hours=hours)
    return local.astimezone(timezone(offset)).isoformat(timespec="seconds")


def in_utc_z(local):
    """Пояс UTC с буквой Z: проверяет разбор этой записи."""
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def insert(db, rows):
    """Строки пишутся напрямую: текст времени остаётся таким, как задан в тесте."""
    db.db.executemany("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", rows)
    db.db.commit()


def store(tmp_path, name, rows=()):
    db = Storage(tmp_path / name)
    insert(db, rows)
    return db


def runtime_with(tmp_path, rows=()):
    """Runtime в том виде, в каком его поднимает start()."""
    rt = Runtime.__new__(Runtime)
    rt.storage = store(tmp_path, "journal.sqlite3", rows)
    rt.test = False
    rt.settings = SETTINGS
    rt.cfg = config.Config()
    rt._config_error = None
    rt._first_run = False
    rt.data = tmp_path
    rt.cfg_path = tmp_path / config.CONFIG_NAME
    config.save(rt.cfg_path, rt.cfg)
    rt.tray = rt.root = MagicMock()
    return rt


def write_heartbeat(rt, local, state="ok", active_s=5.0):
    """heartbeat с поясом, сдвинутым на -5 часов от пояса машины: чтение без перевода даёт другой момент."""
    rt.storage.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, ?, ?)", (shifted(local, -5), state, active_s))
    rt.storage.db.commit()


@pytest.fixture
def no_windows(monkeypatch):
    """start() без окон, без ночного восстановления и без чтения времени загрузки Windows: проверяем только чтение журнала."""
    monkeypatch.setattr(Runtime, "_roots", lambda self: [])
    monkeypatch.setattr(Runtime, "_restore_night", lambda self, now: None)
    monkeypatch.setattr(Runtime, "_rebooted_since", lambda self, beat_at: False)


@pytest.mark.parametrize("text", [with_machine_offset(LOCAL), shifted(LOCAL, 5), shifted(LOCAL, -5), in_utc_z(LOCAL)])
def test_events_read_a_zoned_time_as_local(tmp_path, text):
    db = store(tmp_path, "journal.sqlite3", [(text, "water_drunk", '{"stretch_s": 60}')])
    assert db.events(*WIDE) == [(LOCAL, "water_drunk", {"stretch_s": 60})]


def test_events_keep_local_time_order_for_zoned_rows(tmp_path):
    """Порядок по времени, а не по тексту: 02:00 при -12:00 это 14:00 по UTC, то есть позже 03:00 по UTC, хотя текст раньше.
    Порядок двух строк с поясом не зависит от пояса машины; на HEAD текст ставит строки в обратном порядке."""
    db = store(
        tmp_path,
        "journal.sqlite3",
        [("2026-12-17T02:00:00-12:00", "later_by_clock", "{}"), ("2026-12-17T03:00:00+00:00", "earlier_by_clock", "{}")],
    )
    assert [kind for _, kind, _ in db.events(*WIDE)] == ["earlier_by_clock", "later_by_clock"]


def test_events_order_naive_rows_by_time_not_by_the_text_separator(tmp_path):
    """Наивная строка с пробелом вместо T (ручная правка) стоит по времени: текст поставил бы её раньше."""
    db = store(
        tmp_path,
        "journal.sqlite3",
        [("2026-12-17 03:00:00", "later_by_clock", "{}"), ("2026-12-17T02:30:00", "earlier_by_clock", "{}")],
    )
    assert [kind for _, kind, _ in db.events(*WIDE)] == ["earlier_by_clock", "later_by_clock"]


def test_events_skip_a_zoned_time_the_system_cannot_convert(tmp_path):
    db = store(
        tmp_path,
        "journal.sqlite3",
        [("0001-01-02T00:00:00+05:00", "water_drunk", "{}"), (with_machine_offset(LOCAL), "water_drunk", '{"stretch_s": 60}')],
    )  # дата вне диапазона системы: строка пропускается, как нечитаемая
    assert db.events(datetime(1, 1, 1), datetime(9999, 12, 31)) == [(LOCAL, "water_drunk", {"stretch_s": 60})]


def test_events_since_reads_a_zoned_time_as_local(tmp_path):
    db = store(tmp_path, "journal.sqlite3", [(shifted(LOCAL, -5), "unlock", '{"method": "usb_code"}')])
    assert db.events_since(("unlock",), WIDE[0]) == [(LOCAL, "unlock", {"method": "usb_code"})]


def test_events_since_skips_a_zoned_time_the_system_cannot_convert(tmp_path):
    db = store(
        tmp_path,
        "journal.sqlite3",
        [("0001-01-02T00:00:00+05:00", "unlock", "{}"), (shifted(LOCAL, 5), "unlock", '{"method": "usb_code"}')],
    )
    assert db.events_since(("unlock",), datetime(1, 1, 1)) == [(LOCAL, "unlock", {"method": "usb_code"})]


def test_last_beat_reads_a_zoned_time_as_local(tmp_path):
    db = store(tmp_path, "journal.sqlite3")
    db.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, 'night', 120.0)", (shifted(LOCAL, 5),))
    db.db.commit()
    assert db.last_beat() == (LOCAL, "night", 120.0)


def test_zoned_fresh_heartbeat_keeps_the_active_time_on_start(tmp_path, no_windows):
    """Пара с тестом устаревшего heartbeat: этот проверяет, что свежее сердцебиение прочитано и переносит активное время.
    Без перевода строка с поясом выглядела бы старой, и время обнулилось бы."""
    rt = runtime_with(tmp_path)
    write_heartbeat(rt, datetime.now() - timedelta(minutes=SETTINGS.idle_reset_min / 2))
    rt.start()  # раньше здесь падало вычитание наивного времени из времени с поясом
    assert rt.core.active_s == 5.0


def test_zoned_stale_heartbeat_is_not_restored_on_start(tmp_path, no_windows):
    """Пара с тестом свежего heartbeat: этот проверяет, что устаревшее сердцебиение активное время не переносит."""
    rt = runtime_with(tmp_path)
    write_heartbeat(rt, datetime.now() - timedelta(minutes=SETTINGS.idle_reset_min + 5))
    rt.start()
    assert rt.core.active_s == 0.0


@pytest.mark.parametrize(
    "end_at, bypassed",
    [
        (None, True),  # штатного конца не было: блокировка прервана, это обход
        (datetime(2026, 12, 17, 2, 20), True),  # конец до heartbeat в расчёт не идёт
        (datetime(2026, 12, 17, 2, 35), False),  # конец после heartbeat: блокировка закрыта штатно, обхода нет
    ],
)
def test_zoned_lock_heartbeat_is_bypassed_only_without_a_later_end(tmp_path, no_windows, end_at, bypassed):
    """Обход в start() решается по концу после heartbeat (ended_since). Heartbeat с поясом, конец записан наивно, как пишет программа."""
    rows = [] if end_at is None else [(end_at.isoformat(timespec="seconds"), "unlock", '{"method": "usb_code"}')]
    rt = runtime_with(tmp_path, rows)
    write_heartbeat(rt, LOCAL, state="night", active_s=120.0)
    rt.start()
    kinds = [kind for _, kind, _ in rt.storage.events_since(("bypass",), datetime(2000, 1, 1))]
    assert kinds == (["bypass"] if bypassed else [])


@pytest.mark.parametrize(
    "first, saved, setup_open",
    [
        (shifted(LOCAL, 5), "2026-12-17T02:35:00", False),  # сохранено после первого запуска
        ("2026-12-17T02:30:00", shifted(LOCAL + timedelta(minutes=5), -5), False),  # то же, но сохранение записано с поясом
        (shifted(LOCAL, -5), "2026-12-17T02:25:00", True),  # сохранено раньше первого запуска: настройка не сохранена, программа ждёт её
    ],
)
def test_zoned_first_save_time_is_compared_as_local(tmp_path, no_windows, first, saved, setup_open):
    rt = runtime_with(tmp_path, [(first, "first_run", "{}"), (saved, "settings_saved", "{}")])
    rt.start()  # раньше здесь падало сравнение времени
    assert rt._setup_state() is setup_open
    assert rt.core.setup_open is setup_open


def test_zoned_unlock_restores_the_open_unlock_screen(tmp_path):
    """Строка разблокировки с поясом машины (см. докстринг модуля). Длина окна проверяется для флешки: usb_unlock_min задан
    не по умолчанию, чтобы не совпасть с unlock_min."""
    rt = runtime_with(tmp_path, [(with_machine_offset(datetime(2026, 12, 17, 2, 0)), "unlock", '{"method": "usb_code"}')])
    now = datetime(2026, 12, 17, 2, 5)
    rt.core = Core(Settings(usb_unlock_min=15), now)
    rt._restore_night(now)  # раньше здесь падало сравнение окна разблокировки с наивным временем
    assert rt.core.unlock_from == datetime(2026, 12, 17, 2, 0)
    assert rt.core.unlock_until == datetime(2026, 12, 17, 2, 15)
    assert rt.core.unlock_from <= now < rt.core.unlock_until


def test_zoned_emergency_acceptance_keeps_the_lock_during_the_wait(tmp_path):
    """Строка с поясом машины (см. докстринг модуля): окно ожидания экстренного кода считается по местному времени."""
    rt = runtime_with(tmp_path, [(with_machine_offset(LOCAL), "emergency_accepted", "{}")])
    now = datetime(2026, 12, 17, 2, 40)
    rt.core = Core(Settings(emergency_wait_min=60), now)
    rt._restore_night(now)
    rt.core.tick(now, 0.0, 0, now.timestamp())  # раньше здесь на каждом тике падало сравнение ожидания
    assert rt.core.wait_until == datetime(2026, 12, 17, 3, 30)
    assert rt.core.lock_visible


def test_zoned_ai_mode_start_pairs_with_a_plain_end(tmp_path):
    """Режим «ИИ» ночью (строка с поясом машины): начало с поясом и конец без него дают те же минуты, что два наивных времени."""
    plain = store(
        tmp_path,
        "plain.sqlite3",
        [("2026-12-17T02:30:00", "ai_mode_start", "{}"), ("2026-12-17T02:55:00", "ai_mode_end", "{}")],
    )
    zoned = store(
        tmp_path,
        "zoned.sqlite3",
        [(with_machine_offset(LOCAL), "ai_mode_start", "{}"), ("2026-12-17T02:55:00", "ai_mode_end", "{}")],
    )
    assert summary(plain, date(2026, 12, 17), SETTINGS).ai_min == 25
    assert summary(zoned, date(2026, 12, 17), SETTINGS).ai_min == 25
