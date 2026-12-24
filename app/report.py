"""Сводка за день и активные часы за неделю. День идёт от morning_time до night_time следующих суток."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .config import Settings
from .core import at_logical_day
from .storage import Storage


@dataclass(frozen=True)
class Summary:
    day: date
    active_h: float
    water: int
    snoozed: int
    longest_min: int
    emergency: int
    usb: int
    bypass: int
    clock: int
    restart: int
    reminders: int = 0  # карточек вместо перерыва, который держали программа или звонок
    walks: int = 0  # перерывов, сделанных по ним
    sit: int = 0  # полных блокировок, открытых раньше срока


@dataclass(frozen=True)
class NightSummary:
    """Ночь дня day: от его ночной блокировки до следующего утра."""

    day: date
    emergency: int
    usb: int
    bypass: int
    restart: int
    ai_min: int


def _hhmm(text: str) -> timedelta:
    hours, minutes = text.split(":")
    return timedelta(hours=int(hours), minutes=int(minutes))


def _stretch_s(value: object) -> float:
    """stretch_s из данных события, если это конечное число. Иначе 0: значение не учитывается, сводка не падает."""
    if not isinstance(value, (int, float)):
        return 0
    try:
        if not math.isfinite(value):
            return 0
    except OverflowError:  # целое длиннее 308 знаков не переводится в float: значение не учитывается
        return 0
    return value


def day_of(at: datetime, s: Settings) -> date:
    return (at - _hhmm(s.morning_time)).date()


def bounds(day: date, s: Settings) -> tuple[datetime, datetime]:
    """От утра до ночной блокировки. Дальше до следующего утра идёт ночь этого же дня."""
    start = datetime.combine(day, time()) + _hhmm(s.morning_time)
    return start, at_logical_day(start, s.night_time, s)


def _night_of(kind: str, payload: dict, delta_s: float) -> int:
    """К какой ночи относится событие, записанное днём: -1 — к прошлой, 1 — к наступающей, 0 — это событие дня.
    Программу сняли ночью, а запустили утром: обход записан временем запуска. Часы перевели во время блокировки: записан уже новым временем."""
    if kind not in ("bypass", "restart_during_lock"):
        return 0
    if payload.get("reason") == "clock":
        return 1 if delta_s < 0 else -1
    return -1 if payload.get("was") == "night" else 0


def _day_events(store: Storage, day: date, s: Settings) -> list[tuple[str, dict, int]]:
    """События от утра до ночной блокировки: вид, данные и ночь по _night_of."""
    rows, delta_s = [], 0.0
    for _, kind, payload in store.events(*bounds(day, s)):
        if kind == "clock_change":
            delta = payload.get("delta_s")
            delta_s = delta if isinstance(delta, (int, float)) else 0.0
        rows.append((kind, payload, _night_of(kind, payload, delta_s)))
    return rows


def active_s(store: Storage, day: date, s: Settings) -> float:
    """Активное время дня вместе с его ночью: работа после разблокировки в 03:00 — это всё ещё вчера."""
    start, _ = bounds(day, s)
    return sum(secs for _, secs in store.active_rows(start, start + timedelta(days=1)))


def summary(store: Storage, day: date, s: Settings) -> Summary:
    counts: Counter = Counter()
    longest_s = 0
    for kind, payload, other in _day_events(store, day, s):
        if other:
            continue  # это показывает блок ночи
        counts[kind] += 1
        if kind in ("water_drunk", "idle_break", "break_done"):
            longest_s = max(longest_s, _stretch_s(payload.get("stretch_s")))
        if kind == "unlock":
            counts[f"unlock_{payload.get('method')}"] += 1
    return Summary(
        day=day,
        active_h=round(active_s(store, day, s) / 3600, 1),
        water=counts["water_drunk"],
        snoozed=counts["break_snoozed"],
        longest_min=round(longest_s / 60),
        emergency=counts["unlock_emergency"],
        usb=counts["unlock_usb"] + counts["unlock_usb_code"],
        bypass=counts["bypass"],
        clock=counts["clock_change"],
        restart=counts["restart_during_lock"],
        reminders=counts["break_reminder"],
        walks=counts["break_done"],
        sit=counts["sit_skip"],
    )


def night(store: Storage, day: date, s: Settings) -> NightSummary | None:
    """None — журнал начат позже этой ночи: сказать о ней нечего."""
    start, lock = bounds(day, s)
    if not store.started_before(lock):
        return None
    counts: Counter = Counter()
    rows = [(kind, payload) for _, kind, payload in store.events(lock, start + timedelta(days=1))]
    rows += [(kind, payload) for kind, payload, other in _day_events(store, day, s) if other == 1]
    rows += [(kind, payload) for kind, payload, other in _day_events(store, day + timedelta(days=1), s) if other == -1]
    for kind, payload in rows:
        counts[f"unlock_{payload.get('method')}" if kind == "unlock" else kind] += 1
    return NightSummary(
        day=day,
        emergency=counts["unlock_emergency"],
        usb=counts["unlock_usb"] + counts["unlock_usb_code"],
        bypass=counts["bypass"],
        restart=counts["restart_during_lock"],
        ai_min=ai_minutes(store, day, s),
    )


def ai_minutes(store: Storage, day: date, s: Settings) -> int:
    """Ночью этого дня работал ИИ: отрезки ai_mode_start → ai_mode_end от его ночной блокировки. Конец режима по утру
    пишется уже следующим днём, поэтому конец отрезка ищем до следующей блокировки. Отрезок без конца (журнал оборвался в режиме) не считаем."""
    start, lock = bounds(day, s)
    morning = start + timedelta(days=1)
    total = 0.0
    since = None
    for at, kind, _ in store.events(lock, lock + timedelta(days=1)):
        if kind == "ai_mode_start" and at < morning:
            since = at
        elif kind == "ai_mode_end" and since is not None:
            total += (at - since).total_seconds()
            since = None
    return round(total / 60)


def week(store: Storage, today: date, s: Settings, days: int = 7) -> list[tuple[date, float]]:
    first = today - timedelta(days=days - 1)
    start, _ = bounds(first, s)
    end = bounds(today, s)[0] + timedelta(days=1)
    totals = {first + timedelta(days=i): 0.0 for i in range(days)}
    for minute, secs in store.active_rows(start, end):
        day = day_of(minute, s)
        totals[day] = totals.get(day, 0.0) + secs
    return [(day, round(secs / 3600, 1)) for day, secs in totals.items()]
