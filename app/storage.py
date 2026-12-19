"""SQLite: журнал событий, активное время по минутам, heartbeat. Все вызовы — из одного потока."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta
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
    Чтение events и events_since такую строку пропускает; last_beat переводит её в ValueError, и запуск идёт без heartbeat."""
    if at.tzinfo is None:
        return at
    try:
        return at.astimezone().replace(tzinfo=None)
    except (OSError, OverflowError) as exc:
        raise ValueError(f"время {at.isoformat()} не переводится в местное") from exc


# Ядро сдвигает время строки на минуты: restore_unlock — не больше 120 (unlock_min и usb_unlock_min в config.py), emergency_wait — не больше 60.
_SHIFT_MARGIN = timedelta(minutes=120)


def readable_time(ts: str) -> datetime:
    """Время строки журнала как местное наивное, с которым ядро может работать дальше. Иначе ValueError: строка пропускается как испорченная.
    Байты не UTF-8 (суррогаты) не читаются. С 22:00 31 декабря 9999 года сдвиг на 120 минут выходит за диапазон: такую строку отсекаем здесь."""
    if not _encodable(ts):
        raise ValueError(f"время {ts!r} содержит байты не UTF-8")
    when = local_naive(datetime.fromisoformat(ts))
    try:
        when + _SHIFT_MARGIN
    except OverflowError as exc:
        raise ValueError(f"время {ts} у конца диапазона") from exc
    return when


def _text(raw: bytes) -> str:
    """Текст из журнала. Байты, которые не UTF-8 (ручная правка журнала), не роняют выборку: sqlite3 иначе падает при чтении.
    Они остаются суррогатами: такая строка испорчена, её не разбирает readable_time, а JSON с ней не проходит _load."""
    return raw.decode("utf-8", errors="surrogateescape")


def _encodable(text: str) -> bool:
    """Строку можно записать обратно в журнал. Суррогаты (байты не UTF-8 из _text или \\ud800 из JSON) не записываются."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _load(payload) -> object:
    """Данные события из JSON. Испорченный текст, вложенность глубже, чем выдерживает разбор, и значение, которое нельзя записать обратно, дают ValueError: строка пропускается, запуск не падает."""
    try:
        data = json.loads(payload)
        text = json.dumps(data, ensure_ascii=False)
    except RecursionError as exc:
        raise ValueError("вложенность JSON глубже допустимой") from exc
    if not _encodable(text):
        raise ValueError("значение нельзя записать в журнал")
    return data


def _readable(ts) -> bool:
    """Время строки журнала читается (см. readable_time). Время не текстом (BLOB) не читается."""
    if not isinstance(ts, str):
        return False
    try:
        readable_time(ts)
    except ValueError:
        return False
    return True


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.text_factory = _text  # байты не UTF-8 не роняют выборку (см. _text)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    def log(self, events: list[Event]) -> None:
        rows = [(_ts(e.at), e.kind, json.dumps(e.payload, ensure_ascii=False)) for e in events]
        self.db.executemany("INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", rows)
        self.db.commit()

    def events(self, start: datetime, end: datetime) -> list[tuple[datetime, str, dict]]:
        """Окно отбирается по тексту времени: строка с поясом, записанная вне окна по тексту, сюда не попадает, даже если её местное время внутри.
        Строка, у которой время записано не текстом (BLOB), не отбирается ни одним запросом: её число даёт bad_time_rows()."""
        rows = self.db.execute(
            "SELECT ts, kind, payload FROM events WHERE typeof(ts) = 'text' AND ts >= ? AND ts < ? ORDER BY ts, id",
            (_ts(start), _ts(end)),
        ).fetchall()
        out = []
        for ts, kind, payload in rows:  # строка без читаемого времени не попадает ни в один день: пропускаем, как в events_since
            try:
                when = readable_time(ts)
            except ValueError:
                continue
            try:
                data = _load(payload)
            except ValueError:
                data = None  # событие произошло и учитывается, а данные пустые
            out.append((when, kind, data if isinstance(data, dict) else {}))  # отчёт читает данные через get: не-объект заменяем пустым словарём
        out.sort(key=lambda row: row[0])  # строки с поясом переведены: порядок по местному времени, а не по тексту из SQL
        return out

    def events_since(self, kinds: tuple[str, ...], since: datetime, after_id: int = 0) -> list[tuple[datetime, str, dict]]:
        """События перечисленных видов, начиная с since. Нужны, чтобы после перезапуска вернуть счётчики ночи.
        after_id — только записи с большим номером: до смены пояса ночь записана по прежним часам.
        Окно отбирается по тексту времени, как в events: строка с поясом вне него по тексту пропускается, даже если её местное время внутри.
        Строка, у которой время записано не текстом, не отбирается: её число даёт bad_time_rows()."""
        marks = ", ".join("?" for _ in kinds)
        rows = self.db.execute(
            f"SELECT ts, kind, payload FROM events WHERE typeof(ts) = 'text' AND ts >= ? AND id > ? AND kind IN ({marks}) ORDER BY id",
            (_ts(since), after_id, *kinds),
        ).fetchall()
        out = []
        for ts, kind, payload in rows:  # порядок записи, а не времени: после отката часов время идёт назад
            try:
                out.append((readable_time(ts), kind, _load(payload)))
            except ValueError:  # повреждённая строка не должна мешать запуску
                continue
        return out

    def bad_time_rows(self) -> int:
        """Строки журнала, у которых время записано не текстом (BLOB). Чтение их пропускает; при запуске их число пишется в error.log."""
        return self.db.execute("SELECT COUNT(*) FROM events WHERE typeof(ts) <> 'text'").fetchone()[0]

    def zone_change_id(self) -> int:
        """Номер последней смены пояса с читаемым временем, 0 если её не было. Строка смены с нечитаемым временем не действует: как и другие испорченные строки, она пропускается."""
        for row_id, ts in self.db.execute("SELECT id, ts FROM events WHERE kind = 'timezone_changed' ORDER BY id DESC"):
            if _readable(ts):
                return row_id
        return 0

    def last_zone(self) -> str | None:
        """Пояс, по которому шло расписание: из последней читаемой записи settings_loaded или timezone_changed. None — читаемой записи нет или в ней нет пояса.
        Запись с нечитаемым временем или испорченными данными пропускается: берётся предыдущая. Иначе ночное удержание пояса могло бы не сработать."""
        rows = self.db.execute("SELECT ts, kind, payload FROM events WHERE kind IN ('settings_loaded', 'timezone_changed') ORDER BY id DESC")
        for ts, kind, payload in rows:
            if not _readable(ts):
                continue
            try:
                data = _load(payload)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            zone = data.get("to" if kind == "timezone_changed" else "time_zone")
            return zone if isinstance(zone, str) and zone else None  # читаемая запись без пояса: None, как и раньше
        return None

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
        """Последний heartbeat. Испорченная строка даёт ValueError: запуск пишет причину в error.log и идёт без heartbeat.
        Время проверяем здесь, а не у потребителя: _rebooted_since переводит его в секунды, а Windows не делает этого для дат до 1970 года и около него."""
        row = self.db.execute("SELECT ts, state, active_s FROM heartbeat WHERE id = 1").fetchone()
        if row is None:
            return None
        ts, state, active_s = row
        try:
            if not isinstance(ts, str) or not _encodable(ts):
                raise ValueError(f"время {ts!r} содержит байты не UTF-8")
            when = local_naive(datetime.fromisoformat(ts))
            when.timestamp()  # Windows не переводит в секунды даты около 1970 года и раньше: отсекаем здесь, а не в _rebooted_since
        except (TypeError, ValueError, OSError, OverflowError) as exc:
            raise ValueError(f"время {ts!r} не читается") from exc
        if not isinstance(state, str) or not _encodable(state) or not isinstance(active_s, (int, float)) or not math.isfinite(active_s):
            raise ValueError(f"состояние {state!r} или активное время {active_s!r} не читаются")
        return when, state, float(active_s)

    def ended_since(self, at: datetime) -> bool:
        """Был ли после heartbeat штатный конец блокировки: любое из ENDING_KINDS. Время сравнивается текстом: строка с поясом, отличным от местного, может решиться неверно. Строка, у которой время записано не текстом или не читается (см. readable_time), не считается."""
        marks = ", ".join("?" for _ in ENDING_KINDS)
        rows = self.db.execute(
            f"SELECT ts FROM events WHERE typeof(ts) = 'text' AND ts >= ? AND kind IN ({marks})", (_ts(at), *ENDING_KINDS)
        )
        for (ts,) in rows:
            try:
                readable_time(ts)
            except ValueError:  # такая строка штатным концом не считается, как и BLOB-строка
                continue
            return True
        return False
