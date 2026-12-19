"""Строки журнала с часовым поясом (правка журнала вручную) переводятся в местное время, как время ядра.

Пояс строк в тестах трёх видов.
Сдвинутый от пояса машины на 5 часов в одну или другую сторону (shifted): чтение events, events_since и last_beat, сердцебиение при запуске (свежее и устаревшее), обход в start(), первая настройка. Текст такой строки не совпадает с местным временем, поэтому чтение без перевода даёт другой момент.
Пояс машины (with_machine_offset): одна строка в тесте чтения events, читаемая строка в тесте пропуска, разблокировка, экстренный код и режим «ИИ». Местное время такой строки совпадает с текстом, поэтому тест проверяет принятие строки, а не перевод. Сценарные тесты берут этот пояс, потому что окна SQL сравнивают текст, и строка должна попасть в своё окно по тексту: они проверяют, что вызывающий код принимает переведённое время.
Фиксированный: буква Z (UTC) в тесте чтения events, порядок строк (-12:00 и +00:00) и строки года 0001 (+05:00). Буква Z проверяет перевод на любой машине, кроме машины с поясом UTC: там она совпадает с местным временем. Порядок ловит отсутствие перевода, но не выбор пояса: перевод в UTC даёт тот же порядок.
Ограничения, которые тестами не закреплены (сравнение по тексту в окнах и в ended_since, повторный час перехода на зимнее время), записаны в RELEASE_CHECKLIST.md. Испорченный heartbeat и строки с временем не текстом проверяются в конце файла.
"""

import sys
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


# Испорченный heartbeat и строки, у которых время записано не текстом (BLOB): запуск не падает, причина попадает в error.log.


@pytest.fixture
def no_roots(monkeypatch):
    """start() без съёмных дисков и ночного восстановления. Время загрузки Windows не подменяем: испорченный heartbeat должен отсеяться до него."""
    monkeypatch.setattr(Runtime, "_roots", lambda self: [])
    monkeypatch.setattr(Runtime, "_restore_night", lambda self, now: None)


def heartbeat_row(rt, ts, state="night", active_s=5.0):
    rt.storage.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, ?, ?)", (ts, state, active_s))
    rt.storage.db.commit()


def error_log_text(tmp_path):
    path = tmp_path / "error.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows не переводит даты до 1970 года в секунды; на других системах такое время читается")
def test_start_survives_a_naive_heartbeat_windows_cannot_convert(tmp_path, no_roots):
    """Раньше падало в _rebooted_since: beat_at.timestamp() для 1900 года на Windows даёт OSError."""
    rt = runtime_with(tmp_path)
    heartbeat_row(rt, "1900-01-01T00:00:00")
    rt.start()
    assert rt.core.active_s == 0.0
    assert "heartbeat пропущен при запуске" in error_log_text(tmp_path)


def test_start_survives_a_heartbeat_whose_time_is_not_text(tmp_path, no_roots):
    rt = runtime_with(tmp_path)
    heartbeat_row(rt, b"\x00\x01")
    rt.start()  # раньше падало в Storage.last_beat: TypeError на байтах
    assert rt.core.active_s == 0.0
    assert "heartbeat пропущен при запуске" in error_log_text(tmp_path)
    rt.storage.beat(datetime.now(), "ok", 1.0)  # следующий heartbeat заменяет испорченный: запуски перестают его читать
    assert rt.storage.last_beat()[1] == "ok"


def test_start_survives_a_fresh_heartbeat_with_a_text_active_time(tmp_path, no_windows):
    """Раньше падало в restored_active: max(0.0, 'abc') для свежего heartbeat."""
    rt = runtime_with(tmp_path)
    fresh = datetime.now() - timedelta(minutes=SETTINGS.idle_reset_min / 2)
    heartbeat_row(rt, fresh.isoformat(timespec="seconds"), state="ok", active_s="abc")
    rt.start()
    assert rt.core.active_s == 0.0
    assert "heartbeat пропущен при запуске" in error_log_text(tmp_path)


def test_start_counts_rows_whose_time_is_not_text(tmp_path, no_roots):
    """Строка первой настройки с BLOB-временем: _setup_state её не читает (раньше падало), а число строк пишется в error.log."""
    rt = runtime_with(tmp_path, [(b"\x00\x01", "first_run", "{}")])
    rt.start()
    assert "пропущено: 1" in error_log_text(tmp_path)


def test_a_time_that_is_not_text_does_not_hide_a_bypass(tmp_path, no_windows):
    """Разблокировка с BLOB-временем после heartbeat раньше считалась штатным концом блокировки и прятала обход."""
    rt = runtime_with(tmp_path, [(b"\x00", "unlock", '{"method": "usb_code"}')])
    write_heartbeat(rt, LOCAL, state="night", active_s=120.0)
    rt.start()
    kinds = [kind for _, kind, _ in rt.storage.events_since(("bypass",), datetime(2000, 1, 1))]
    assert kinds == ["bypass"]


@pytest.mark.parametrize("kind, payload", [("unlock", '{"method": "usb_code"}'), ("emergency_accepted", "{}")])
def test_a_time_at_the_end_of_the_range_does_not_stop_the_night_restore(tmp_path, kind, payload):
    """31 декабря 9999 года: restore_unlock и restore_night прибавляют минуты и падали с OverflowError. Строка пропускается, как испорченная."""
    rt = runtime_with(tmp_path, [("9999-12-31T23:59:00", kind, payload)])
    now = datetime(2026, 12, 17, 2, 5)
    rt.core = Core(SETTINGS, now)
    rt._restore_night(now)
    assert rt.core.unlock_from is None
    assert rt.core.wait_until is None


def test_a_time_at_the_end_of_the_range_does_not_hide_a_bypass(tmp_path, no_windows):
    """Разблокировка на краю диапазона после heartbeat раньше считалась штатным концом и прятала обход."""
    rt = runtime_with(tmp_path, [("9999-12-31T23:59:00", "unlock", '{"method": "usb_code"}')])
    write_heartbeat(rt, LOCAL, state="night", active_s=120.0)
    rt.start()
    kinds = [kind for _, kind, _ in rt.storage.events_since(("bypass",), datetime(2000, 1, 1))]
    assert kinds == ["bypass"]


# Текст, который не читается (байты не UTF-8, суррогаты в JSON, слишком глубокий JSON), не роняет запуск. Строка пропускается.


def raw_insert(rt, sql):
    """Строка записывается SQL-выражением: текст не UTF-8 через CAST(X'80' AS TEXT) и подобные значения, которые параметром не передать."""
    rt.storage.db.execute(sql)
    rt.storage.db.commit()


def test_an_ending_whose_time_is_not_utf8_does_not_end_the_lock(tmp_path, no_windows):
    """Раньше выборка конца падала на декодировании (OperationalError). Теперь такая строка не читается и концом блокировки не считается."""
    rt = runtime_with(tmp_path)
    raw_insert(rt, "INSERT INTO events (ts, kind, payload) VALUES (CAST(X'80' AS TEXT), 'unlock', '{\"method\": \"usb_code\"}')")
    write_heartbeat(rt, LOCAL, state="night", active_s=120.0)
    rt.start()
    kinds = [kind for _, kind, _ in rt.storage.events_since(("bypass",), datetime(2000, 1, 1))]
    assert kinds == ["bypass"]


def test_an_unreadable_text_time_after_the_heartbeat_does_not_end_the_lock(tmp_path, no_windows):
    """Изменено относительно HEAD: там время сравнивалось текстом, и строка '09:59:0x' считалась концом блокировки, обход не записывался.
    Теперь непрочитанная строка пропускается, как испорченная, и обход записывается. Это решение, а не случайность."""
    rt = runtime_with(tmp_path, [("2026-12-17T09:59:0x", "unlock", '{"method": "usb_code"}')])
    write_heartbeat(rt, LOCAL, state="night", active_s=120.0)
    rt.start()
    kinds = [kind for _, kind, _ in rt.storage.events_since(("bypass",), datetime(2000, 1, 1))]
    assert kinds == ["bypass"]


def test_a_heartbeat_state_that_is_not_utf8_is_skipped_and_logged(tmp_path, no_windows):
    """Состояние с байтами не UTF-8 раньше падало на выборке. Теперь heartbeat пропускается, причина пишется в error.log."""
    rt = runtime_with(tmp_path)
    raw_insert(rt, "INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, '2026-12-17T02:30:00', CAST(X'80' AS TEXT), 5.0)")
    rt.start()
    assert rt.core.active_s == 0.0
    assert "heartbeat пропущен при запуске" in error_log_text(tmp_path)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, CAST(X'80' AS TEXT), 'night', 5.0)",
        "INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, '2026-12-17T02:30:00', 'night', CAST(X'80' AS TEXT))",
        "INSERT INTO events (ts, kind, payload) VALUES (CAST(X'80' AS TEXT), 'first_run', '{}')",
        "INSERT INTO events (ts, kind, payload) VALUES ('2026-12-17T02:00:00', 'settings_changed', CAST(X'80' AS TEXT))",
        "INSERT INTO events (ts, kind, payload) VALUES ('2026-12-17T02:00:00', 'settings_loaded', '{\"time_zone\": \"' || CAST(X'80' AS TEXT) || '\"}')",
        "INSERT INTO events (ts, kind, payload) VALUES ('2026-12-17T02:00:00', 'night_skip', '{\"until\": \"' || CAST(X'80' AS TEXT) || '\"}')",
    ],
)
def test_start_survives_damaged_text_that_is_not_utf8(tmp_path, no_windows, sql):
    rt = runtime_with(tmp_path)
    raw_insert(rt, sql)
    rt.start()  # раньше падало на выборке (OperationalError), которая не относится ни к одному обработчику ValueError
    assert rt.core is not None


@pytest.mark.parametrize("test_mode", [False, True])
def test_start_survives_a_zone_name_that_cannot_be_written_back(tmp_path, no_windows, test_mode):
    """Пояс с суррогатом \\ud800 в JSON, пояс Windows другой. Раньше запись смены пояса падала на UnicodeEncodeError, в том числе в тестовом режиме."""
    rt = runtime_with(tmp_path, [("2026-12-17T02:00:00", "settings_loaded", '{"time_zone": "\\ud800"}')])
    rt.test = test_mode
    rt.start()
    assert rt.storage.events_since(("timezone_changed",), datetime(2000, 1, 1)) == []


def test_start_ignores_a_zone_in_a_settings_row_whose_time_is_not_text(tmp_path, no_windows):
    """Строка с BLOB-временем не читается, поэтому её пояс не считается прежним. Раньше из неё получалась запись timezone_changed."""
    rt = runtime_with(tmp_path)
    rt.storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, 'settings_loaded', ?)", (b"\x00\x01", '{"time_zone": "Pacific/Chatham"}'))
    rt.storage.db.commit()
    rt.test = True  # тестовый режим: смена пояса записывается сразу, без ночного удержания
    rt.start()
    assert rt.storage.events_since(("timezone_changed",), datetime(2000, 1, 1)) == []
