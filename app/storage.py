"""SQLite: журнал событий, активное время по минутам, heartbeat. Все вызовы — из одного потока."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from pathlib import Path

from .core import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE TABLE IF NOT EXISTS activity (
    minute TEXT PRIMARY KEY,
    secs REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS heartbeat (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    ts TEXT NOT NULL,
    state TEXT NOT NULL,
    active_s REAL NOT NULL
);
"""


# События, которые означают штатный конец блокировки после heartbeat.
ENDING_KINDS = (
    "unlock",
    "water_drunk",
    "break_snoozed",
    "idle_break",
    "night_lock_end",
    "test_exit",
    "break_cancelled",
    "ai_mode_end",  # конец режима «ИИ» (тишина, ai_cap_time, разблокировка или утро) — штатный конец блокировки
)


def _ts(at: datetime) -> str:
    return at.isoformat(timespec="seconds")


def _minute(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M")


def local_naive(at: datetime) -> datetime:
    """Время строки журнала как местное наивное, как время ядра. Строка с часовым поясом (правка журнала вручную) переводится;
    наивная не меняется. Дату, которую система не переводит (в Windows это, например, 1900 год и 0001 год), даёт ValueError.
    Чтение events и events_since такую строку пропускает; last_beat её не перехватывает, и запуск падает (открытый пункт (m) в RELEASE_CHECKLIST.md)."""
    if at.tzinfo is None:
        return at
    try:
        return at.astimezone().replace(tzinfo=None)
    except (OSError, OverflowError) as exc:
        raise ValueError(f"время {at.isoformat()} не переводится в местное") from exc


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    def log(self, events: list[Event]) -> None:
        rows = [(_ts(e.at), e.kind, json.dumps(e.payload, ensure_ascii=False)) for e in events]
        self.db.executemany("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", rows)
        self.db.commit()

    def events(self, start: datetime, end: datetime) -> list[tuple[datetime, str, dict]]:
        """Окно отбирается по тексту времени: строка с поясом, записанная вне окна по тексту, сюда не попадает, даже если её местное время внутри."""
        rows = self.db.execute(
            "SELECT ts, kind, payload FROM events WHERE ts >= ? AND ts < ? ORDER BY ts, id",
            (_ts(start), _ts(end)),
        ).fetchall()
        out = []
        for ts, kind, payload in rows:  # строка без читаемого времени не попадает ни в один день: пропускаем, как в events_since
            try:
                when = local_naive(datetime.fromisoformat(ts))
            except ValueError:
                continue
            try:
                data = json.loads(payload)
            except ValueError:
                data = None  # событие произошло и учитывается, а данные пустые
            out.append((when, kind, data if isinstance(data, dict) else {}))  # отчёт читает данные через get: не-объект заменяем пустым словарём
        out.sort(key=lambda row: row[0])  # строки с поясом переведены: порядок по местному времени, а не по тексту из SQL
        return out

    def events_since(self, kinds: tuple[str, ...], since: datetime, after_id: int = 0) -> list[tuple[datetime, str, dict]]:
        """События перечисленных видов, начиная с since. Нужны, чтобы после перезапуска вернуть счётчики ночи.
        after_id — только записи с большим номером: до смены пояса ночь записана по прежним часам.
        Окно отбирается по тексту времени, как в events: строка с поясом вне него по тексту пропускается, даже если её местное время внутри."""
        marks = ", ".join("?" for _ in kinds)
        rows = self.db.execute(
            f"SELECT ts, kind, payload FROM events WHERE ts >= ? AND id > ? AND kind IN ({marks}) ORDER BY id",
            (_ts(since), after_id, *kinds),
        ).fetchall()
        out = []
        for ts, kind, payload in rows:  # порядок записи, а не времени: после отката часов время идёт назад
            try:
                out.append((local_naive(datetime.fromisoformat(ts)), kind, json.loads(payload)))
            except ValueError:  # повреждённая строка не должна мешать запуску
                continue
        return out

    def zone_change_id(self) -> int:
        """Номер последней смены пояса в журнале, 0 если её не было."""
        return self.db.execute("SELECT COALESCE(MAX(id), 0) FROM events WHERE kind = 'timezone_changed'").fetchone()[0]

    def last_zone(self) -> str | None:
        """Пояс, по которому шло расписание: из последней записи settings_loaded или timezone_changed. None — записи нет или она без пояса."""
        row = self.db.execute(
            "SELECT kind, payload FROM events WHERE kind IN ('settings_loaded', 'timezone_changed') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row[1])
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        zone = payload.get("to" if row[0] == "timezone_changed" else "time_zone")
        return zone if isinstance(zone, str) and zone else None

    def has_history(self) -> bool:
        """Был ли в журнале хоть один запуск или событие. По этому отличаем первый запуск от удаления config.json."""
        return self.db.execute("SELECT 1 FROM events LIMIT 1").fetchone() is not None

    def add_active(self, at: datetime, secs: float) -> None:
        if secs <= 0:
            return
        self.db.execute(
            "INSERT INTO activity (minute, secs) VALUES (?, ?) "
            "ON CONFLICT (minute) DO UPDATE SET secs = secs + excluded.secs",
            (_minute(at), secs),
        )
        self.db.commit()

    def active_rows(self, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
        rows = self.db.execute(
            "SELECT minute, secs FROM activity WHERE minute >= ? AND minute < ? ORDER BY minute",
            (_minute(start), _minute(end)),
        ).fetchall()
        out = []
        for minute, secs in rows:  # испорченная строка не должна ломать отчёт: secs не конечное число или минута не разбирается — пропускаем
            if not isinstance(secs, (int, float)) or not math.isfinite(secs):
                continue
            try:
                out.append((datetime.strptime(minute, "%Y-%m-%dT%H:%M"), secs))
            except ValueError:
                continue
        return out

    def beat(self, at: datetime, state: str, active_s: float) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO heartbeat (id, ts, state, active_s) VALUES (1, ?, ?, ?)",
            (_ts(at), state, active_s),
        )
        self.db.commit()

    def last_beat(self) -> tuple[datetime, str, float] | None:
        row = self.db.execute("SELECT ts, state, active_s FROM heartbeat WHERE id = 1").fetchone()
        if row is None:
            return None
        return local_naive(datetime.fromisoformat(row[0])), row[1], row[2]

    def ended_since(self, at: datetime) -> bool:
        """Был ли после heartbeat штатный конец блокировки: любое из ENDING_KINDS. Время сравнивается текстом: строка с поясом, отличным от местного, может решиться неверно."""
        marks = ", ".join("?" for _ in ENDING_KINDS)
        row = self.db.execute(
            f"SELECT 1 FROM events WHERE ts >= ? AND kind IN ({marks}) LIMIT 1", (_ts(at), *ENDING_KINDS)
        ).fetchone()
        return row is not None
