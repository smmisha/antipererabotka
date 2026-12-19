from datetime import datetime

from app.config import Settings
from app.core import Core, Event
from app.runtime import Runtime
from app.storage import Storage


def test_counts_and_pending_wait_come_back_from_the_journal(tmp_path):
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log(
        [
            Event("unlock", datetime(2026, 10, 25, 2, 10), {"method": "usb_code"}),  # прошлая ночь: не считается
            Event("unlock", datetime(2026, 10, 26, 2, 15), {"method": "emergency"}),  # старая запись без принятия
            Event("unlock", datetime(2026, 10, 26, 2, 30), {"method": "usb_code"}),
            Event("emergency_accepted", datetime(2026, 10, 26, 2, 40)),
            Event("unlock", datetime(2026, 10, 26, 3, 40), {"method": "emergency"}),  # это разблокировка того кода
            Event("emergency_accepted", datetime(2026, 10, 26, 3, 45)),  # ожидание ещё идёт
        ]
    )
    now = datetime(2026, 10, 26, 4, 0)
    core = Core(Settings(emergency_wait_min=60), now)
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.storage = storage

    rt._restore_night(now)

    assert core.flash_used == 1
    assert core.emergency_used == 3
    assert core.wait_until == datetime(2026, 10, 26, 4, 45)


def test_restart_during_usb_unlock_keeps_the_screen_open(tmp_path):
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log([Event("unlock", datetime(2026, 10, 26, 2, 0), {"method": "usb_code"})])
    now = datetime(2026, 10, 26, 2, 5)
    core = Core(Settings(), now)
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.storage = storage

    rt._restore_night(now)
    rt._restore_night(now)  # второй проход по тому же журналу не добавляет попыток

    assert core.flash_used == 1
    assert core.unlock_until == datetime(2026, 10, 26, 2, 30)
    assert len(storage.events_since(("unlock",), datetime(2026, 10, 26, 1, 45))) == 1  # восстановление ничего не пишет


def test_damaged_unlock_rows_do_not_stop_the_restart(tmp_path):
    """Строка unlock, у которой payload не объект (null или список), не роняет запуск и попыток не меняет."""
    storage = Storage(tmp_path / "journal.sqlite3")
    for payload in ("null", "[]"):
        storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-26T02:10:00", "unlock", payload))
    storage.db.commit()
    now = datetime(2026, 10, 26, 4, 0)
    core = Core(Settings(), now)
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.storage = storage

    rt._restore_night(now)  # исключения наружу быть не должно

    assert core.flash_used == 0
    assert core.emergency_used == 0
    assert core.unlock_until is None
    assert core.wait_until is None


def test_valid_unlock_after_a_damaged_row_still_counts(tmp_path):
    """Испорченная строка пропускается и не обрывает чтение журнала: следующая разблокировка учитывается."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.db.execute("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", ("2026-10-26T02:10:00", "unlock", "null"))
    storage.db.commit()
    storage.log([Event("unlock", datetime(2026, 10, 26, 2, 30), {"method": "usb_code"})])
    now = datetime(2026, 10, 26, 4, 0)
    core = Core(Settings(), now)
    rt = Runtime.__new__(Runtime)
    rt.core = core
    rt.storage = storage

    rt._restore_night(now)

    assert core.flash_used == 1
