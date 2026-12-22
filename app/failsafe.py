"""Счётчик сбоев цикла и повторы в error.log. Без tkinter и Windows, поэтому проверяется тестами."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

TRIP_AFTER = 10
ERROR_EVERY_S = 60.0


class FailCounter:
    """Сбои подряд. На десятом сбое сообщает о срабатывании. Удачный шаг сбрасывает счётчик."""

    def __init__(self, trip_after: int = TRIP_AFTER) -> None:
        self.trip_after = trip_after
        self.count = 0
        self.tripped = False

    def fail(self) -> bool:
        """True только на том сбое, после которого надо снять блокировку."""
        self.count += 1
        if not self.tripped and self.count >= self.trip_after:
            self.tripped = True
            return True
        return False

    def ok(self) -> bool:
        """True, если до этого сработал failsafe и теперь работа восстановлена."""
        recovered = self.tripped
        self.count = 0
        self.tripped = False
        return recovered


class ErrorThrottle:
    """Одинаковую ошибку пишем не чаще раза в минуту и считаем повторы. Помним каждую ошибку отдельно:
    чередующиеся ошибки не должны писаться при каждом переключении."""

    MAX_TEXTS = 32  # сколько разных текстов помним; старые забываем

    def __init__(self, every_s: float = ERROR_EVERY_S) -> None:
        self.every_s = every_s
        self._seen: dict[str, list] = {}  # текст -> [время последней записи (float), повторов с тех пор (int)]

    def should_write(self, text: str, now: float) -> tuple[bool, int]:
        """(писать ли, сколько повторов пропущено с прошлой записи этого текста)."""
        entry = self._seen.get(text)
        if entry is not None and now - entry[0] < self.every_s:
            entry[1] += 1
            return False, 0
        repeats = int(entry[1]) if entry is not None else 0
        if entry is None and len(self._seen) >= self.MAX_TEXTS:
            self._seen.pop(next(iter(self._seen)))
        self._seen[text] = [now, 0]
        return True, repeats


def append_error_log(data: Path, text: str) -> None:
    """Причина сбоя — в error.log рядом с данными. Если файл не открылся (занят, это папка, диск полон), запись пропускаем: цикл важнее журнала ошибок. Суррогат в тексте пишется escape-текстом (backslashreplace), запись не пропускается."""
    try:
        with open(data / "error.log", "a", encoding="utf-8", errors="backslashreplace") as log:
            log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
    except OSError:
        pass
