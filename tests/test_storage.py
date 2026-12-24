import sqlite3
import sys
from datetime import date, datetime

import pytest

from app.config import Settings
from app.core import Event
from app.report import summary, week
from app.storage import Storage


def make_store(tmp_path):
    return Storage(tmp_path / "test.sqlite3")


def test_events_round_trip(tmp_path):
    db = make_store(tmp_path)
    db.log([Event("water_drunk", datetime(2026, 10, 25, 11, 0), {"stretch_s": 3600})])
    rows = db.events(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 26, 2, 0))
    assert rows == [(datetime(2026, 10, 25, 11, 0), "water_drunk", {"stretch_s": 3600})]
    db.close()


def test_heartbeat_and_ending_after_it(tmp_path):
    db = make_store(tmp_path)
    assert db.last_beat() is None
    db.beat(datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    assert db.last_beat() == (datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    assert not db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.log([Event("unlock", datetime(2026, 10, 26, 2, 5), {"method": "usb_code"})])
    assert db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.close()


def test_night_lock_end_after_a_heartbeat_is_an_ending(tmp_path):
    db = make_store(tmp_path)
    db.beat(datetime(2026, 10, 26, 0, 42, 19), "night", 50.0)
    db.log([Event("night_lock_end", datetime(2026, 10, 26, 0, 42, 25))])
    assert db.ended_since(datetime(2026, 10, 26, 0, 42, 19))
    db.close()


def test_summary_counts_the_day_from_0800_to_0200(tmp_path):
    db = make_store(tmp_path)
    db.add_active(datetime(2026, 10, 25, 9, 30), 1800)
    db.add_active(datetime(2026, 10, 26, 1, 30), 600)
    db.add_active(datetime(2026, 10, 26, 2, 30), 999)
    db.log([
        Event("water_drunk", datetime(2026, 10, 25, 10, 0), {"stretch_s": 3600}),
        Event("idle_break", datetime(2026, 10, 25, 12, 0), {"stretch_s": 5400}),
        Event("unlock", datetime(2026, 10, 26, 1, 0), {"method": "emergency"}),
        Event("bypass", datetime(2026, 10, 26, 1, 10), {"reason": "restart"}),
    ])
    result = summary(db, date(2026, 10, 25), Settings())
    assert result.active_h == 0.9  # работа в 02:30, после разблокировки, — это всё ещё 25-е
    assert result.water == 1
    assert result.longest_min == 90
    assert result.emergency == 1
    assert result.bypass == 1
    db.close()


def test_summary_counts_flash_unlocks_under_both_names(tmp_path):
    db = make_store(tmp_path)
    db.log([
        Event("unlock", datetime(2026, 10, 25, 22, 0), {"method": "usb"}),
        Event("unlock", datetime(2026, 10, 25, 23, 0), {"method": "usb_code"}),
    ])
    assert summary(db, date(2026, 10, 25), Settings()).usb == 2
    db.close()


def test_week_splits_activity_by_logical_day(tmp_path):
    db = make_store(tmp_path)
    db.add_active(datetime(2026, 10, 25, 9, 30), 3600)
    db.add_active(datetime(2026, 10, 26, 1, 30), 1800)
    days = dict(week(db, date(2026, 10, 25), Settings(), days=2))
    assert days == {date(2026, 10, 24): 0.0, date(2026, 10, 25): 1.5}
    db.close()


def test_events_drop_only_rows_without_a_readable_time(tmp_path):
    db = make_store(tmp_path)
    db.log([Event("water_drunk", datetime(2026, 10, 25, 11, 0), {"stretch_s": 3600})])
    db.db.executemany(
        "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)",
        [
            ("2026-10-25T12:0x:00", "water_drunk", "{}"),  # дата не читается: день неизвестен, строка пропускается
            ("2026-10-25T13:00:00", "unlock", "{не json"),  # JSON не читается: событие учитывается с пустыми данными
            ("2026-10-25T14:00:00", "idle_break", "[]"),  # JSON читается, но данные не объект: то же самое
            ("2026-10-25T15:00:00", "unlock", "null"),  # null тоже не объект
        ],
    )
    db.db.commit()
    rows = db.events(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 26, 2, 0))
    assert rows == [
        (datetime(2026, 10, 25, 11, 0), "water_drunk", {"stretch_s": 3600}),
        (datetime(2026, 10, 25, 13, 0), "unlock", {}),
        (datetime(2026, 10, 25, 14, 0), "idle_break", {}),
        (datetime(2026, 10, 25, 15, 0), "unlock", {}),
    ]
    db.close()


def test_summary_counts_the_rest_when_one_row_is_damaged(tmp_path):
    db = make_store(tmp_path)
    db.log([Event("water_drunk", datetime(2026, 10, 25, 10, 0), {"stretch_s": 3600})])
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-25T11:0x:00", "water_drunk", "{}"))
    db.db.commit()
    assert summary(db, date(2026, 10, 25), Settings()).water == 1
    db.close()


def test_summary_counts_bypass_and_clock_rows_with_damaged_payload(tmp_path):
    db = make_store(tmp_path)
    db.db.executemany(
        "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)",
        [("2026-10-25T12:00:00", "bypass", "[]"), ("2026-10-25T13:00:00", "clock_change", "null")],
    )
    db.db.commit()
    s = summary(db, date(2026, 10, 25), Settings())
    assert (s.bypass, s.clock) == (1, 1)  # испорченные данные не должны прятать сам факт обхода или смены часов
    db.close()


def test_active_rows_skip_minute_in_wrong_format(tmp_path):
    db = make_store(tmp_path)
    db.add_active(datetime(2026, 10, 25, 9, 30), 600)
    db.db.execute("INSERT INTO activity (minute, secs) VALUES (?, ?)", ("2026-10-25T09:3x", 300))  # минута не разбирается
    db.db.commit()
    rows = db.active_rows(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 26, 2, 0))
    assert rows == [(datetime(2026, 10, 25, 9, 30), 600)]
    db.close()


@pytest.mark.parametrize("secs", ["abc", float("inf")])
def test_active_rows_skip_secs_that_is_not_a_finite_number(tmp_path, secs):
    db = make_store(tmp_path)
    db.add_active(datetime(2026, 10, 25, 9, 30), 600)
    db.db.execute("INSERT INTO activity (minute, secs) VALUES (?, ?)", ("2026-10-25T10:00", secs))  # secs не число
    db.db.commit()
    rows = db.active_rows(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 26, 2, 0))
    assert rows == [(datetime(2026, 10, 25, 9, 30), 600)]
    db.close()


def test_events_since_skips_a_row_whose_time_is_not_text(tmp_path):
    """Время записано BLOB. Раньше такая строка роняла запуск: fromisoformat получал байты и падал с TypeError."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x00\x01", "emergency_accepted", "{}"))
    db.log([Event("emergency_accepted", datetime(2026, 10, 26, 2, 5), {"method": "emergency"})])
    assert db.events_since(("emergency_accepted",), datetime(2000, 1, 1)) == [
        (datetime(2026, 10, 26, 2, 5), "emergency_accepted", {"method": "emergency"}),
    ]
    db.close()


def test_ended_since_does_not_take_a_row_whose_time_is_not_text_as_an_ending(tmp_path):
    """BLOB-строка штатного конца после heartbeat им не считается, иначе обход блокировки не записывается."""
    db = make_store(tmp_path)
    db.beat(datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x00\x01", "unlock", "{}"))
    db.db.commit()
    assert not db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.close()


def test_events_since_skips_a_time_at_the_end_of_the_range(tmp_path):
    """31 декабря 9999 года: restore_unlock прибавляет минуты и падал с OverflowError. Такая строка читается как испорченная."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("9999-12-31T23:59:00", "unlock", '{"method": "usb_code"}'))
    db.log([Event("unlock", datetime(2026, 10, 26, 2, 5), {"method": "usb_code"})])
    assert db.events_since(("unlock",), datetime(2000, 1, 1)) == [
        (datetime(2026, 10, 26, 2, 5), "unlock", {"method": "usb_code"}),
    ]
    db.close()


def test_events_skip_a_time_at_the_end_of_the_range(tmp_path):
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("9999-12-31T23:59:00", "unlock", "{}"))
    db.db.commit()
    assert db.events(datetime(2026, 10, 25, 8, 0), datetime(9999, 12, 31, 23, 59, 59)) == []
    db.close()


def test_ended_since_does_not_take_a_time_at_the_end_of_the_range_as_an_ending(tmp_path):
    """Такая строка после heartbeat штатным концом не считается, иначе она прячет обход, как и BLOB-строка."""
    db = make_store(tmp_path)
    db.beat(datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("9999-12-31T23:59:00", "unlock", "{}"))
    db.db.commit()
    assert not db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.close()


def test_a_time_just_before_the_end_of_the_range_is_read(tmp_path):
    """Строка в 21:59 31 декабря 9999 года читается: сдвиг на 120 минут укладывается в диапазон."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("9999-12-31T21:59:00", "unlock", '{"method": "usb_code"}'))
    db.db.commit()
    assert db.events_since(("unlock",), datetime(2000, 1, 1)) == [
        (datetime(9999, 12, 31, 21, 59), "unlock", {"method": "usb_code"}),
    ]
    db.close()


def test_a_time_from_ten_pm_at_the_end_of_the_range_is_skipped(tmp_path):
    """С 22:00 31 декабря 9999 года сдвиг на 120 минут выходит за диапазон: строка пропускается, как испорченная."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("9999-12-31T22:00:00", "unlock", '{"method": "usb_code"}'))
    db.db.commit()
    assert db.events_since(("unlock",), datetime(2000, 1, 1)) == []
    db.close()


def test_a_time_with_bytes_that_are_not_utf8_is_not_an_ending(tmp_path):
    """Байт не UTF-8 на месте разделителя даты и времени: строка испорчена, поэтому штатным концом не считается и не читается."""
    db = make_store(tmp_path)
    db.beat(datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (CAST(X'323032362D31302D3236FF30323A30303A3030' AS TEXT), 'unlock', '{}')")
    db.db.commit()
    assert not db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    assert db.events_since(("unlock",), datetime(2000, 1, 1)) == []
    db.close()


def test_last_beat_raises_value_error_for_a_time_with_bytes_that_are_not_utf8(tmp_path):
    """Байт не UTF-8 на месте разделителя: last_beat проверяет байты сам, а не полагается на fromisoformat."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, CAST(X'323032362D31322D3137FF30323A30303A3030' AS TEXT), 'night', 120.0)")
    db.db.commit()
    with pytest.raises(ValueError):
        db.last_beat()
    db.close()


def test_text_that_is_not_utf8_is_skipped_by_every_reader(tmp_path):
    """TEXT с байтами, которые не UTF-8 (правка журнала вручную), раньше валил выборку: sqlite3 декодирует поле при чтении. Такая строка пропускается, остальные читаются."""
    db = make_store(tmp_path)
    db.beat(datetime(2026, 10, 26, 2, 0, 10), "night", 120.0)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (CAST(X'80' AS TEXT), 'unlock', '{}')")
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES ('2026-10-26T02:05:00', 'unlock', CAST(X'80' AS TEXT))")
    db.log([Event("unlock", datetime(2026, 10, 26, 2, 30), {"method": "usb_code"})])
    assert db.events_since(("unlock",), datetime(2000, 1, 1)) == [
        (datetime(2026, 10, 26, 2, 30), "unlock", {"method": "usb_code"}),
    ]
    assert db.events(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 27, 2, 0)) == [
        (datetime(2026, 10, 26, 2, 5), "unlock", {}),  # payload не читается: событие учитывается с пустыми данными, как при битом JSON
        (datetime(2026, 10, 26, 2, 30), "unlock", {"method": "usb_code"}),
    ]
    assert db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.close()


def test_a_deeply_nested_payload_is_damaged_not_fatal(tmp_path):
    """Вложенность в 100000 скобок даёт RecursionError, а не ValueError. Такой payload (TEXT или BLOB) читается как испорченный; глубина 3000 читается."""
    db = make_store(tmp_path)
    deep = "[" * 100000 + "]" * 100000
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, 'unlock', ?)", ("2026-10-26T02:05:00", deep))
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, 'unlock', ?)", ("2026-10-26T02:06:00", deep.encode("ascii")))
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, 'unlock', ?)", ("2026-10-26T02:07:00", "[" * 3000 + "]" * 3000))
    db.db.commit()
    assert [when for when, _, _ in db.events_since(("unlock",), datetime(2000, 1, 1))] == [datetime(2026, 10, 26, 2, 7)]
    assert len(db.events(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 27, 2, 0))) == 3
    db.close()


def test_a_lone_surrogate_in_a_payload_is_damaged(tmp_path):
    """Экранированный суррогат (\\ud800 в JSON) даёт строку, которую нельзя записать обратно в журнал: такая строка испорчена. Раньше запуск падал на записи пояса (UnicodeEncodeError)."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-26T01:00:00", "settings_loaded", '{"time_zone": "Europe/Kyiv"}'))
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-26T02:00:00", "settings_loaded", '{"time_zone": "\\ud800"}'))
    db.db.commit()
    assert db.events_since(("settings_loaded",), datetime(2000, 1, 1)) == [
        (datetime(2026, 10, 26, 1, 0), "settings_loaded", {"time_zone": "Europe/Kyiv"}),
    ]
    assert db.last_zone() == "Europe/Kyiv"
    db.close()


def test_zone_change_id_and_last_zone_skip_a_time_that_is_not_text(tmp_path):
    """Строки смены пояса и настроек с BLOB-временем раньше сдвигали границу ночи и меняли пояс. Такие строки не читаются."""
    db = make_store(tmp_path)
    db.log([Event("settings_loaded", datetime(2026, 10, 26, 1, 0), {"time_zone": "Europe/Kyiv"})])
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x00\x01", "timezone_changed", '{"to": "Europe/Paris"}'))
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x00\x02", "settings_loaded", '{"time_zone": "Europe/Paris"}'))
    db.db.commit()
    assert db.zone_change_id() == 0
    assert db.last_zone() == "Europe/Kyiv"
    db.log([Event("timezone_changed", datetime(2026, 10, 26, 3, 0), {"from": "Europe/Kyiv", "to": "Europe/Paris"})])
    readable_id = db.db.execute("SELECT id FROM events WHERE kind = 'timezone_changed' AND typeof(ts) = 'text'").fetchone()[0]
    assert db.zone_change_id() == readable_id
    assert db.last_zone() == "Europe/Paris"
    db.close()


def test_an_ending_whose_time_is_not_utf8_does_not_count(tmp_path):
    """Единственная строка конца с временем не UTF-8: выборка не падает, строка штатным концом не считается."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (CAST(X'80' AS TEXT), 'unlock', '{}')")
    db.db.commit()
    assert not db.ended_since(datetime(2026, 10, 26, 2, 0, 10))
    db.close()


def test_an_ending_with_an_unreadable_time_does_not_count(tmp_path):
    """Текст времени, который не читается, раньше сравнивался по тексту и мог закрыть блокировку. Теперь такая строка пропускается, как BLOB."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES ('2026-12-17T09:59:0x', 'unlock', '{}')")
    db.db.commit()
    assert not db.ended_since(datetime(2026, 12, 17, 2, 30))
    db.close()


def test_bad_time_rows_counts_only_times_that_are_not_text(tmp_path):
    """Текст, который не читается, — не BLOB: его число не считаем, такие строки пропускают чтение событий, как и раньше."""
    db = make_store(tmp_path)
    db.log([Event("water_drunk", datetime(2026, 10, 25, 11, 0), {"stretch_s": 3600})])
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (b"\x00\x01", "unlock", "{}"))
    db.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-25T12:0x:00", "unlock", "{}"))
    db.db.commit()
    assert db.bad_time_rows() == 1
    assert db.events(datetime(2026, 10, 25, 8, 0), datetime(2026, 10, 26, 2, 0)) == [
        (datetime(2026, 10, 25, 11, 0), "water_drunk", {"stretch_s": 3600}),
    ]
    db.close()


@pytest.mark.parametrize("ts", [b"\x00\x01", "2026-12-17T02:3x:00", "0001-01-02T00:00:00+05:00"])
def test_last_beat_raises_value_error_for_an_unreadable_time(tmp_path, ts):
    """Heartbeat с нечитаемым временем даёт ValueError: запуск пишет это в error.log и идёт без heartbeat. BLOB раньше давал TypeError."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, 'night', 120.0)", (ts,))
    db.db.commit()
    with pytest.raises(ValueError):
        db.last_beat()
    db.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows не переводит даты до 1970 года в секунды; на других системах такое время читается")
def test_last_beat_raises_value_error_for_a_naive_time_windows_cannot_convert(tmp_path):
    """Наивное время переводит в секунды _rebooted_since. На Windows для 1900 года timestamp() даёт OSError, поэтому проверка в last_beat."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, '1900-01-01T00:00:00', 'night', 120.0)")
    db.db.commit()
    with pytest.raises(ValueError):
        db.last_beat()
    db.close()


@pytest.mark.parametrize("active_s", ["abc", b"\x00", float("inf")])
def test_last_beat_raises_value_error_for_active_time_that_is_not_a_number(tmp_path, active_s):
    """Свежий heartbeat передаёт активное время в max(0.0, ...): текст, BLOB или бесконечность туда попадать не должны."""
    db = make_store(tmp_path)
    db.db.execute("INSERT INTO heartbeat (id, ts, state, active_s) VALUES (1, '2026-12-17T02:30:00', 'night', ?)", (active_s,))
    db.db.commit()
    with pytest.raises(ValueError):
        db.last_beat()
    db.close()


def test_a_lone_surrogate_in_an_event_is_written_as_escape_text(tmp_path):
    """Одиночный суррогат в тексте события (\\ud800) записывается escape-текстом: событие остаётся в журнале, и соседние события пачки тоже записаны."""
    db = make_store(tmp_path)
    db.log([
        Event("water_drunk", datetime(2026, 10, 25, 11, 0), {"stretch_s": 3600}),
        Event("unlock", datetime(2026, 10, 25, 11, 5), {"method": "\ud800"}),
    ])
    rows = db.db.execute("SELECT kind, payload FROM events ORDER BY id").fetchall()
    assert len(rows) == 2
    assert [kind for kind, _ in rows] == ["water_drunk", "unlock"]
    assert "\\ud800" in rows[1][1]
    db.log([Event("unlock", datetime(2026, 10, 25, 12, 0), {"method": "usb_code"})])
    assert db.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 3
    db.close()


def test_a_sqlite_error_still_raises_from_log(tmp_path):
    """Ошибка sqlite3 по-прежнему поднимается наружу: суррогатом её не заменяем."""
    db = make_store(tmp_path)
    db.db.execute("DROP TABLE events")
    with pytest.raises(sqlite3.Error):
        db.log([Event("unlock", datetime(2026, 10, 25, 12, 0), {"method": "usb_code"})])
    db.close()
