"""Состояния и расписание. Без Windows и без UI: время и ввод передаются снаружи."""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import string
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta

from .ai_watch import QuietTimer
from .config import ACK_ACTIONS, ONCE_ACTIONS, Settings, settings_payload

# Без похожих знаков: 0/O, 1/l/I и строчная o (похожа на 0).
CODE_ALPHABET = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1lIo")

MAX_STEP_S = 5.0  # больший шаг опроса значит сон или зависание: в активное время не идёт
CLOCK_TOLERANCE_S = 120.0  # расхождение часов больше этого считаем переводом часов
RESUME_GAP_S = 60.0  # опроса не было больше минуты: пробуждение
TEST_NIGHT_MIN = (3.0, 3.5, 4.0, 6.0)  # тест: отчёт, напоминание, блокировка, утро (минуты от старта)
TEST_AI_CAP_MIN = 8.0  # тест: режим «ИИ» заканчивается не позже этого (минуты от старта)
FINAL_WARNING_S = 60.0  # за столько секунд до блокировки окно отчёта показывается снова
LOCK_STATES = ("break", "night")
HOLD_QUIET_S = 60.0  # столько программа из списка молчит, прежде чем начнётся предупреждение: связь рвётся, гарнитуру меняют
POWER_CALM_S = 60.0  # столько без ввода и помех до гибернации или выключения: за работой компьютер не выключаем
POWER_WAIT_S = 120.0  # Windows приняла команду, а компьютер всё ещё работает: дольше блокировку не ждём
POWER_FIELDS = ("night_action", "night_action_ack")
SCREEN_FIELDS = ("lock_background", "break_move")  # вид экрана: меняется сразу
DAY_FIELDS = ("allowed_programs", *POWER_FIELDS)  # днём вступают сразу, ночью ждут утра
OFFSET_STEP_S = 900.0  # смещения местного времени от UTC кратны 15 минутам
REMIND_CARDS = ("due", "again", "strip", "sit")  # карточки с кнопкой «Встаю»
SEAT_S = 5.0  # ввод был не раньше: человек сейчас за компьютером
CARD_OPEN_S = 120.0  # карточку напоминания не трогают столько: сворачивается в полоску
WALK_GRACE_S = 10.0  # первые секунды после «Встаю» ввод не считается: само нажатие и мышь, которую задели, вставая
NIGHT_CARD_S = 1800.0  # «Пора спать», пока программа держит ночную блокировку, повторяется через столько
LIMIT_BREAKS = 2 / 3  # после дневного предела перерывы чаще: интервал умножается на столько
LIMIT_BREAK_MIN = 5  # но не короче
SIT_SOON_S = 600.0  # за столько до полной блокировки предупреждаем
SIT_FINAL_S = 60.0  # и ещё раз за столько: без этой минуты экран не закрывается
SIT_CALL_S = 1800.0  # идущий звонок откладывает её не дольше
SIT_BACK_S = 1800.0  # экран открыли раньше срока, а перерыва не было: блокировка возвращается через столько
SHORT_CALL_S = 60  # звонок короче — это скорее проверка микрофона: начатый перерыв он не обнуляет
# Сроки в местном времени: при сдвиге местного времени их переносим, чтобы длились столько же настоящих минут.
LOCAL_TIMERS = ("break_since", "snooze_until", "_postponed_since", "lock_since", "_slept_at", "unlock_from", "unlock_until", "wait_until")


@dataclass(frozen=True)
class Event:
    kind: str
    at: datetime
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Night:
    report: datetime
    reminder: datetime
    lock: datetime
    morning: datetime
    cap: datetime  # ai_cap_time: после него режим «ИИ» не работает


def _clock(hhmm: str) -> timedelta:
    hours, minutes = hhmm.split(":")
    return timedelta(hours=int(hours), minutes=int(minutes))


def logical_day_start(at: datetime, s: Settings) -> datetime:
    """Начало логического дня: morning_time того календарного дня, который сейчас идёт."""
    morning = _clock(s.morning_time)
    return datetime.combine((at - morning).date(), time()) + morning


def at_logical_day(day_start: datetime, hhmm: str, s: Settings) -> datetime:
    """Момент ЧЧ:ММ внутри логического дня, который начался в day_start. Время до полуночи тоже попадает в день."""
    offset = int((_clock(hhmm) - _clock(s.morning_time)) // timedelta(minutes=1)) % 1440 or 1440  # утро — конец дня, а не его начало
    return day_start + timedelta(minutes=offset)


def night_for(now: datetime, s: Settings, start: datetime | None = None) -> Night:
    """Ночь дня, который идёт или будет идти. День длится от morning_time до следующего morning_time."""
    if s.test_mode:
        base = start or now
        report, reminder, lock, morning = (base + timedelta(minutes=m) for m in TEST_NIGHT_MIN)
        return Night(report, reminder, lock, morning, base + timedelta(minutes=TEST_AI_CAP_MIN))
    day_start = logical_day_start(now, s)
    return Night(
        report=at_logical_day(day_start, s.report_time, s),
        reminder=at_logical_day(day_start, s.reminder_time, s),
        lock=at_logical_day(day_start, s.night_time, s),
        morning=day_start + timedelta(days=1),
        cap=at_logical_day(day_start, s.ai_cap_time, s),
    )


def usb_key_allowed(now: datetime, s: Settings) -> bool:
    """Ключ нельзя создать с 01:45 до 08:00."""
    if s.test_mode:
        return True
    night = night_for(now, s)
    return not night.report <= now < night.morning


def new_usb_secret() -> str:
    return secrets.token_hex(32)


def key_hash(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()


def key_matches(secret: str, expected_hash: str) -> bool:
    if not expected_hash:
        return False
    return hmac.compare_digest(key_hash(secret).encode(), expected_hash.encode())


def bypass_event(now: datetime, prev_state: str | None, ended_since_prev: bool, rebooted: bool = False) -> Event | None:
    """Приложение пропало во время блокировки без штатного конца. После перезагрузки это restart_during_lock, а не обход."""
    if prev_state not in LOCK_STATES or ended_since_prev:
        return None
    if rebooted:
        return Event("restart_during_lock", now, {"was": prev_state})
    return Event("bypass", now, {"reason": "restart", "was": prev_state})


def same_boot(saved_ticks: int, saved_boot: int, ticks: int, boot: int) -> bool:
    """Тот же запуск Windows, а не перезагрузка: маркер загрузки тот же и счётчик тиков не начался заново. Иначе перезагрузка."""
    return boot == saved_boot and ticks >= saved_ticks


def clock_events(now: datetime, shift_s: float, locked: bool) -> list[Event]:
    """Перевод часов: время и тики разошлись больше CLOCK_TOLERANCE_S. Событие пишется всегда. Если ночная блокировка действовала, это ещё и обход (PROMPT.md, «Перевод часов»)."""
    if abs(shift_s) <= CLOCK_TOLERANCE_S:
        return []
    events = [Event("clock_change", now, {"delta_s": round(shift_s)})]
    if locked:
        events.append(Event("bypass", now, {"reason": "clock"}))
    return events


def flash_window(wall: float, period_s: float) -> int:
    """Номер окна времени. Код меняется на границе окна."""
    return int(wall // period_s)


def flash_code(secret: str, window: int, length: int) -> str:
    """Код из секрета флешки и номера окна: без флешки его не получить."""
    key = secret.strip().encode("utf-8")
    chars = []
    for i in range(length):
        digest = hmac.new(key, f"{window}:{i}".encode(), hashlib.sha256).digest()
        chars.append(CODE_ALPHABET[int.from_bytes(digest, "big") % len(CODE_ALPHABET)])
    return "".join(chars)


MAX_ACTIVE_S = 24 * 3600  # активного времени дольше суток в heartbeat быть не может: такое значение (1e308 и т. п.) испорчено


def restored_active(active_s: float, beat_at: datetime, now: datetime, idle_reset_min: float) -> float:
    """Счётчик активного времени переносим через перезапуск, только если heartbeat свежий (моложе idle_reset_min).
    Значение, которое не может быть правдой (не конечное, отрицательное, больше суток), не переносим: иначе перерыв показался бы сразу."""
    if now - beat_at < timedelta(minutes=idle_reset_min) and math.isfinite(active_s) and 0 <= active_s <= MAX_ACTIVE_S:
        return float(active_s)
    return 0.0


def _with(base: Settings, source: Settings, names: tuple[str, ...]) -> Settings:
    """Настройки base, в которых поля names взяты из source."""
    return replace(base, **{name: getattr(source, name) for name in names})


class Core:
    def __init__(
        self,
        s: Settings,
        start: datetime,
        make_code: Callable[[], str] | None = None,
        *,
        setup_open: bool = False,
        night_skip_until: datetime | None = None,
    ) -> None:
        self.s = s
        self.start = start
        self._make_code = make_code or self._random_code
        self.active_s = 0.0
        self.break_since: datetime | None = None
        self._served_s = 0.0  # сколько перерыва прошло до того, как его спрятал звонок
        self._break_present_s = 0.0  # сколько перерыва человек провёл у экрана: это время не идёт в счёт перерыва
        self.snoozed = False
        self.snooze_until: datetime | None = None
        self._postponed_since: datetime | None = None
        self._call_seen = False  # идёт звонок вне ночи
        self._call_ended: datetime | None = None  # конец последнего звонка вне ночи: простой после него считаем от этого момента
        self.report_open = False
        self.lock_since: datetime | None = None
        self.unlock_from: datetime | None = None
        self.unlock_until: datetime | None = None
        self.wait_until: datetime | None = None
        self.emergency_code = self._make_code()
        self._emergency_prev: str | None = None
        self._emergency_window: int | None = None
        self.flash_used = 0
        self.emergency_used = 0
        self._unlock_method = ""
        self._warned = False
        self._warning_on = False
        self._break_warned = False  # предупреждение перед перерывом уже показано в этом перерыве
        self._break_warning_on = False
        self.sleep_due = False
        self._lock_shown = False
        self._slept_at: datetime | None = None  # когда в эту блокировку просили сон
        self._night_key: datetime | None = None
        self._counted_night: datetime | None = None  # ночь, за которую попытки уже посчитаны: возврат в неё после перевода часов их не обнуляет (смена пояса — исключение, см. zone_changed)
        self._night_started = False
        self._report_for: datetime | None = None
        self._reminder_for: datetime | None = None
        self._pending: tuple[Settings, datetime] | None = None
        self._last: tuple[int, float, datetime] | None = None
        self._unflushed_s = 0.0
        self._events: list[Event] = []
        self.ai_request = False  # галочка «Сейчас в фоне работает ИИ», живёт одну ночь
        self._ai_mode = False  # блокировка видна, но сон отложен
        self._ai_active = False
        self._ai_names: tuple[str, ...] = ()
        self._quiet: QuietTimer | None = None
        self._final_for: datetime | None = None
        self._setup_open = setup_open  # первая настройка при установке: пока не сохранена, применяется сразу
        self._hold_s = 0.0  # сколько ещё ждут перерыв и блокировка из-за программы. По тикам: перевод часов срок не меняет
        self._program = ""
        self._reason = ""
        self._in_use = False  # программа используется прямо сейчас, а не досчитывает тишину
        self._night_held = False  # ночная блокировка должна быть на экране, но ждёт программу
        self._power_calm_s = 0.0  # сколько подряд нет ввода и помех: только для гибернации и выключения
        self._power_used = ""  # "tried" — попытка этой ночи истрачена, "cancelled" — действие отменили
        self._power_until: datetime | None = None  # до какого утра действуют _power_used и power_error
        self._power_running = ""  # Windows приняла команду, ждём её
        self._power_wait_s = 0.0
        self.power_ready = ""  # действие, которое пора начать на этом тике
        self.power_error: tuple[str, str, int] | None = None  # (действие, причина, код Windows)
        # Напоминание вместо перерыва, который держит программа или звонок. Счётчики по тикам: перевод часов их не меняет.
        self.card = ""  # due — пора вставать, again — после переноса, strip — свёрнуто, walk — отсчёт, done и water — вопрос о воде, night — «Пора спать», note — вчерашняя запись, limit — дневной предел, sit — скоро полная блокировка
        self._card_s = 0.0  # сколько карточка открыта
        self._card_wait_s = 0.0  # через сколько её показать: перенос или звонок, который спрятал начатый перерыв
        self._held_s = 0.0  # сколько перерыв уже ждёт
        self._holder: dict = {}  # кто его держит: данные события break_postponed
        self._held_active_s = 0.0  # активное время, когда он начал ждать
        self._walk_s = 0.0  # сколько прошло после «Встаю»
        self._rest_s = 0.0  # сколько перерыва уже прошло без ввода: прерванный отсчёт продолжается, а не начинается заново
        self._water_wait_s: float | None = None  # через сколько ещё раз спросить о воде
        self._night_card_s = 0.0  # через сколько снова показать «Пора спать»
        self._busy = False  # перерыв сейчас ждал бы звонок или программу: итог последнего опроса
        self._manual = False  # перерыв начали сами, из трея
        self._day_s = 0.0  # активное время за день, считает runtime по журналу
        self._over_limit = False  # интервал до следующего перерыва уже короче. Решается в начале отрезка: посреди него перерыв наступил бы без предупреждения
        self._limit_seen = 0  # о скольких часах сверх предела сегодня уже сказали: 1 — сам предел
        self.note = ""  # записанное вчера в отчёте: показываем утром, пока не нажмут «Понятно»
        # Полная блокировка: перерыва не было sit_limit_h, а его держит программа или звонок
        self.sit_lock = False  # на экране перерыв, который программа и звонок уже не откладывают
        self._sit_free = False  # такой экран открыли раньше срока: он вернётся в snooze_until
        self._sit_told = False  # о том, что она скоро, уже сказали
        self._sit_shown_s = 0.0  # сколько до неё осталось: число для карточки
        self._sit_wait_s: float | None = None  # идёт последняя минута перед ней
        self._sit_skip_at: datetime | None = None  # когда экран последний раз открыли раньше срока
        self._night_skip_until = night_skip_until  # первое сохранение с «утром»: ночь до этого времени не блокируется

    def _random_code(self) -> str:
        return "".join(secrets.choice(CODE_ALPHABET) for _ in range(self.s.emergency_len))

    # Что показывать. Читается после каждого tick().

    def night(self, now: datetime) -> Night:
        return night_for(now, self.s, self.start)

    def in_night(self, now: datetime) -> bool:
        night = self.night(now)
        return night.report <= now < night.morning

    def night_locked(self, at: datetime) -> bool:
        """Ночная блокировка действует в этот момент: ночь и её не отложило утреннее сохранение настроек."""
        return self.in_night(at) and not self._night_skipped(at)

    @property
    def lock_visible(self) -> bool:
        return self._lock_shown

    @property
    def break_visible(self) -> bool:
        return self.break_since is not None

    @property
    def warning_visible(self) -> bool:
        return self._warning_on

    @property
    def break_warning_visible(self) -> bool:
        return self._break_warning_on

    @property
    def flash_spent(self) -> bool:
        """Разблокировки флешкой на эту ночь кончились."""
        return self.flash_used >= self.s.flash_unlocks_per_night

    @property
    def emergency_spent(self) -> bool:
        """Разблокировки без флешки на эту ночь кончились."""
        return self.emergency_used >= self.s.emergency_unlocks_per_night

    @property
    def ai_mode(self) -> bool:
        return self._ai_mode

    def break_wait_left(self, now: datetime) -> float:
        if self.break_since is None:
            return 0.0
        away_s = (now - self.break_since).total_seconds() - self._break_present_s
        return max(0.0, self.s.break_min_lock_s - away_s)

    def snooze_available(self, now: datetime) -> bool:
        return self.break_visible and not self.snoozed and self.break_wait_left(now) == 0.0

    @property
    def manual_break(self) -> bool:
        """Этот перерыв начали сами: его можно отменить."""
        return self.break_visible and self._manual

    def sit_skip_available(self, now: datetime) -> bool:
        """Кнопка «Разблокировать сейчас»: раз в день и пока перерыв не закончился."""
        return self.sit_lock and self.break_wait_left(now) > 0 and not self._sit_skipped_today(now)

    def sit_code_available(self, now: datetime) -> bool:
        """Кнопки сегодня уже нет: раньше срока открывает только экстренный код."""
        return self.sit_lock and self.break_wait_left(now) > 0 and self._sit_skipped_today(now)

    def _sit_skipped_today(self, now: datetime) -> bool:
        return self._sit_skip_at is not None and self._sit_skip_at >= logical_day_start(now, self.s)

    def sit_left(self, now: datetime, in_call: bool) -> float | None:
        """Секунды до полной блокировки. None — она не грозит: перерыв ещё не наступил или экран ничто не держит."""
        if not self.s.sit_limit_h:
            return None
        grace = SIT_CALL_S if in_call else 0.0
        if self._sit_free and self.snooze_until is not None:
            return (self.snooze_until - now).total_seconds() + grace
        if self._postponed_since is None or not self._busy:
            return None
        return self.s.sit_limit_h * 3600 + grace - self.stretch_s

    @property
    def sit_card_left(self) -> float | None:
        """Секунды для карточки и полоски «Экран закроется через». None — такого предупреждения сейчас нет."""
        return self._sit_shown_s if self._sit_told or self._sit_wait_s is not None else None

    def can_break_now(self, now: datetime) -> bool:
        """Пункт «Перерыв сейчас» в трее. Пока экран держит звонок или программа, он годится только вместо «Встаю»."""
        if self._setup_open or self.break_since is not None or self._lock_shown or self.in_night(now):
            return False
        return not self._busy or self.card in REMIND_CARDS

    def minutes_to_break(self, now: datetime) -> float | None:
        if self.in_night(now):
            return None
        return max(0.0, self.break_in_s / 60)

    @property
    def interval_min(self) -> float:
        """Интервал до перерыва, который действует сейчас."""
        full = self.s.break_interval_min
        if not self._over_limit or not self.s.day_limit_h:
            return full
        return self.shorter_interval_min

    @property
    def shorter_interval_min(self) -> float:
        """Интервал после дневного предела, целые минуты."""
        full = self.s.break_interval_min
        return min(full, max(LIMIT_BREAK_MIN, round(full * LIMIT_BREAKS)))

    @property
    def break_in_s(self) -> float:
        """Активных секунд до перерыва. Меньше нуля — перерыв уже ждёт."""
        return self.interval_min * 60 - self.active_s

    @property
    def limit_level(self) -> int:
        """0 — до дневного предела ещё далеко, 1 — предел, дальше плюс один за каждый час."""
        over = self._day_s - self.s.day_limit_h * 3600
        return int(over // 3600) + 1 if self.s.day_limit_h and over >= 0 else 0

    @property
    def held_program(self) -> str:
        """Программа, из-за которой ждут перерыв и блокировка. Пусто — никто не держит."""
        return self._program if self._hold_s > 0 else ""

    @property
    def night_action(self) -> str:
        """Что сделать с компьютером этой ночью. Без согласия с последствиями и после истраченной попытки это обычный сон."""
        action = self.s.night_action
        if action in ACK_ACTIONS and action not in self.s.night_action_ack:
            return "sleep"
        if action in ONCE_ACTIONS and self._power_used == "tried":
            return "sleep"
        return action

    @property
    def stay_awake(self) -> bool:
        """Windows не должна засыпать сама: с первой ночной блокировки до утра."""
        return self._night_started and self.night_action == "awake" and not self.s.test_mode

    @property
    def power_running(self) -> str:
        return self._power_running

    @property
    def power_cancelled(self) -> bool:
        return self._power_used == "cancelled"

    def power_left(self, now: datetime) -> float | None:
        """Секунды до ночного действия. None — показывать нечего. Помехи (звонок, принятый код) отсчёт не прячут: отменить можно и при них."""
        action = self.night_action
        if not self._lock_shown or self.s.test_mode or self._ai_mode or self.power_cancelled:
            return None
        if self._power_running or action == "awake" or self._slept_at is not None:
            return None
        left = (self.lock_since - now).total_seconds() + self.s.sleep_after_min * 60
        if action in ONCE_ACTIONS:
            left = max(left, POWER_CALM_S - self._power_calm_s)
        return max(0.0, left)

    @property
    def stretch_s(self) -> float:
        """Сколько человек без перерыва. Пока перерыв ждёт, считаем всё время: на звонке слушают и без ввода."""
        return max(self.active_s, self._held_active_s + self._held_s)

    @property
    def walk_left(self) -> float:
        """Секунды до конца перерыва, начатого кнопкой «Встаю»."""
        return max(0.0, self.s.break_min_lock_s - self._rest_s)

    def lock_returns_in(self, now: datetime) -> float:
        """Секунды до возврата блокировки или перерыва: ждём и конца разблокировки, и программу."""
        opened = (self.unlock_until - now).total_seconds() if self._unlocked(now) else 0.0
        return max(opened, self._hold_s)

    # Ночное действие. Windows вызывает runtime: ядро говорит, когда, и помнит, чем кончилось.

    def cancel_power(self, now: datetime) -> list[Event]:
        """Кнопка «Отменить на эту ночь»."""
        if self.power_left(now) is None:
            return []
        action = self.night_action
        self._power_used = "cancelled"
        self._drop_power()
        return [Event("power_cancel", now, {"action": action})]

    def power_started(self, now: datetime) -> list[Event]:
        """Попытка истрачена ещё до вызова Windows: если программа упадёт на нём, второго выключения за ночь не будет."""
        if not self.power_ready:
            return []
        action, self.power_ready = self.power_ready, ""
        self._power_used, self._power_running, self._power_wait_s = "tried", action, POWER_WAIT_S
        return [Event("power_request", now, {"action": action})]

    def power_done(self, now: datetime) -> list[Event]:
        """Компьютер был в гибернации и проснулся: до обычного сна снова sleep_after_min."""
        if not self._power_running:
            return []
        action, self._power_running = self._power_running, ""
        self._restart_delay(now)
        return [Event("power_done", now, {"action": action})]

    def power_failed(self, now: datetime, action: str, reason: str, code: int = 0) -> list[Event]:
        """Действие не выполнено. Отказ сна или запрета сна повторяется на каждой попытке: за ночь записываем один."""
        if action in ONCE_ACTIONS:
            self._power_running = ""
            self._restart_delay(now)
        elif self.power_error is not None and self.power_error[0] == action:
            return []
        self.power_error = (action, reason, code)
        if self._power_until is None and not self.in_night(now):
            self._power_until = now  # о прошлой ночи узнали днём: на следующей ночной блокировке этого уже не показываем
        return [Event("power_failed", now, {"action": action, "reason": reason, "code": code})]

    def restore_power(self, used: str) -> None:
        """После перезапуска ночью: "tried" или "cancelled" из журнала. Отмена главнее."""
        if not self.power_cancelled:
            self._power_used = used

    def _restart_delay(self, now: datetime) -> None:
        """Отсчёт до сна заново."""
        if self._lock_shown:
            self.lock_since, self._slept_at, self.sleep_due = now, None, False

    def _drop_power(self) -> None:
        """Назначенное, но ещё не начатое действие отменяется."""
        if self.sleep_due:
            self._slept_at = None  # сна не было: когда помеха уйдёт, он ещё нужен
        self.power_ready, self.sleep_due = "", False

    def heartbeat_state(self) -> str:
        if self._power_running:
            return "power"  # конец программы под такой отметкой — не обход блокировки
        if self._lock_shown:
            return "night"
        if self.break_since is not None:
            return "break"
        return "ok"

    # Время и ввод. Вызывается раз в 1–2 секунды.

    def tick(
        self,
        now: datetime,
        idle_s: float,
        ticks_ms: int,
        wall: float,
        in_call: bool = False,
        ai_active: bool = False,
        ai_names: tuple[str, ...] = (),
        present: bool | None = None,
        program: str = "",
        reason: str = "",
        use_known: bool = True,
        mic_busy: bool = False,
        day_s: float = 0.0,
    ) -> list[Event]:
        """ticks_ms — GetTickCount64, wall — time.time(), idle_s — секунды без ввода, in_call — идёт звонок,
        ai_active — детектор видит ИИ, ai_names — процессы, которые он видит,
        present — человек у экрана (True), нет (False), неизвестно (None: отсчёт идёт по времени),
        program и reason — программа из списка, которая сейчас используется, и почему (mic, sound, window),
        use_known — состояние звука прочитано, mic_busy — микрофон занят любой программой,
        day_s — активное время за сегодня."""
        ev: list[Event] = self._events
        self._events = []
        if self._setup_open:  # первая настройка не сохранена: программа ничего не показывает и не считает
            return ev
        self._apply_pending(now, ev)
        self._day_s = day_s
        if self.active_s == 0:
            self._over_limit = self.limit_level > 0
        self._ai_active = ai_active
        self._ai_names = tuple(ai_names) if ai_active else ()
        in_night = self.in_night(now)
        locked_night = in_night and not self._night_skipped(now)
        # Перевод часов уводит из ночи: блокировка до скачка была на экране, значит это обход, даже если сейчас уже не ночь.
        was_locked = locked_night or self._night_key is not None
        dt, resumed = self._check_time(now, ticks_ms, wall, was_locked, ev)
        self._power_calm_s = min(self._power_calm_s + dt, idle_s)
        if resumed or any(e.kind == "clock_change" for e in ev):
            self._power_calm_s = 0.0
        self._follow_program(program, reason, dt, resumed)
        if self._power_running:
            self._power_wait_s -= dt
            if self._power_wait_s <= 0:  # выключение остановила другая программа: блокировка возвращается
                ev.extend(self.power_failed(now, self._power_running, "blocked"))
        # Программа из списка откладывает перерыв так же, как звонок. После «Встаю» перерыв уже идёт: программа могла замолчать, экран не блокируем.
        busy = self._busy = in_call or self._hold_s > 0 or self.card == "walk"
        if self.break_since is not None and present:
            self._break_present_s += dt  # перерыв стоит, пока человек у экрана
        if locked_night:
            self._night_tick(now, idle_s, resumed, wall, ev)
            self._power_tick(now, in_call or mic_busy, use_known)
        elif self._night_key is not None:
            self._end_night(now, ev)
        if self._lock_shown or self.sit_lock:
            self._rotate_emergency(wall)
        self._warn_before_lock(now, in_call, ev)
        if busy and not in_night:
            self._call_seen = True
        elif self._call_seen:
            self._call_seen = False
            if not in_night:
                self._call_ended = now
        quiet_s = idle_s  # простой: с последнего ввода, но не раньше конца звонка (звонок простоем не считаем)
        if self._call_ended is not None:
            quiet_s = min(idle_s, (now - self._call_ended).total_seconds())
        if quiet_s >= self.s.idle_reset_min * 60 and self.break_since is None and not (busy and not in_night):
            # Перерыв на экране простой не закрывает: отметку «Вода выпита» ставят по возвращении.
            # Во время звонка вне ночи простой счётчик не сбрасывает, и после него отсчёт простоя идёт от конца звонка.
            if self.active_s > 0:
                ev.append(Event("idle_break", now, {"stretch_s": round(self.active_s)}))
            self._end_break()
        elif idle_s < self.s.active_gap_s and not self._lock_shown:
            self._unflushed_s += dt  # в отчёт идёт и работа ночью после разблокировки
            if not in_night and not self._manual:  # перерыв из трея можно отменить: счётчик под ним стоит
                self.active_s += dt
        self._schedule_break(now, in_night, busy, wall, ev)
        self._warn_before_break(now, in_night, busy, ev)
        if in_night:
            self._remind_night(now, dt, ev)
        else:
            self._remind_day(now, idle_s, dt, in_call, wall, ev)
        return ev

    def _follow_program(self, program: str, reason: str, dt: float, resumed: bool) -> None:
        """Программа из списка используется: блокировка и перерыв ждут, пока она не замолчит на HOLD_QUIET_S и не пройдёт предупреждение."""
        if resumed:
            self._hold_s = 0.0  # компьютер спал: держать блокировку больше нечему
        self._in_use = bool(program)
        if program:
            self._program, self._reason = program, reason
            self._hold_s = HOLD_QUIET_S + self.s.warn_before_lock_s
        else:
            self._hold_s = max(0.0, self._hold_s - dt)

    def _schedule_break(self, now: datetime, in_night: bool, busy: bool, wall: float, ev: list[Event]) -> None:
        """Перерыв по расписанию. Пока идёт звонок или используется программа из списка (busy), перерыв не показывается. Предел ставит полная блокировка (_sit_tick)."""
        if self.sit_lock:
            if self.break_wait_left(now) <= 0:  # срок вышел: экран открывается сам, дальше карточка о воде, как после «Встаю»
                ev.append(Event("break_done", now, {"stretch_s": round(self.active_s)}))
                self._end_break()
                self.card = "done"
            return  # до срока ни программа, ни звонок её не снимают
        if busy and not in_night:
            if self._manual:  # начали сами, а тут звонок: срок этого перерыва ещё не пришёл, ждать нечему
                self._cancel_manual(now, "call", ev)
                return
            if self.break_since is None and not self._break_due(now, in_night):
                return  # отсрочку держим, пока перерыв не закончился, в том числе отложенный «Отложить»
            if self._postponed_since is None:
                self._postponed_since = now
                self._held_active_s, self._held_s = self.active_s, 0.0
                # Перерыв уже был на экране: звонок только начался, с напоминанием подождём
                self._card_wait_s = 0.0 if self.break_since is None else SHORT_CALL_S
                self._holder = {"reason": "call"}
                self._holder = self._held_by()
                ev.append(Event("break_postponed", now, self._holder))
            if self.break_since is not None:
                self._served_s = self.s.break_min_lock_s - self.break_wait_left(now)
            self.break_since = None
            return
        postponed = self._postponed_since is not None
        short = postponed and (now - self._postponed_since).total_seconds() < SHORT_CALL_S
        self._postponed_since = None
        if self.break_since is None and self._break_due(now, in_night):
            # Микрофон мигнул на несколько секунд: перерыв продолжается, а не начинается сначала. После настоящего звонка — заново.
            served = max(self._served_s if short else 0.0, self._rest_s)
            if self._sit_free and self.s.sit_limit_h:  # экран открывали раньше срока, а программа тем временем замолчала
                self._sit_show(now, wall, ev)
                return
            self.break_since = now - timedelta(seconds=min(served, self.s.break_min_lock_s))
            self._served_s = self._rest_s = 0.0
            if postponed and not short:
                self.snoozed = True  # перерыв уже ждал программу или звонок: ещё раз отложить нельзя
            self._break_present_s = 0.0
            self.snooze_until = None
            ev.append(Event("break_shown", now))

    def _break_due(self, now: datetime, in_night: bool) -> bool:
        """Пора показать перерыв: набрано активное время, ночи нет, отложенный «Отложить» уже вернулся."""
        if in_night or self.break_in_s > 0:
            return False
        return self.snooze_until is None or now >= self.snooze_until

    def _warn_before_break(self, now: datetime, in_night: bool, in_call: bool, ev: list[Event]) -> None:
        """За warn_before_lock_s до перерыва: предупреждение один раз за перерыв. Перерыв оно не откладывает, окно можно закрыть."""
        left = self.break_in_s
        due_soon = (
            self.break_since is None and not in_night and not in_call and self.snooze_until is None
            and 0 < left <= self.s.warn_before_lock_s
        )
        if not due_soon:
            self._break_warning_on = False
            return
        if not self._break_warned:
            self._break_warned = True
            self._break_warning_on = True
            ev.append(Event("break_warning", now))

    # Напоминание, пока перерыв или ночную блокировку держит программа

    def _held_by(self) -> dict:
        """Кто держит перерыв. Программа могла замолчать, пока человек ходит: тогда та, из-за которой перерыв начал ждать."""
        held = self.held_program
        return {"reason": "program", "program": held} if held else self._holder

    def _sit_show(self, now: datetime, wall: float, ev: list[Event]) -> None:
        """Полная блокировка. Прошедшее без ввода после «Встаю» засчитывается, как и на обычном перерыве."""
        self.active_s = max(self.active_s, self.stretch_s)  # счётчик уходит в heartbeat: перезапуск не даёт сидеть ещё столько же
        self.sit_lock, self.snoozed = True, True
        self._sit_free = self._sit_told = False
        self._sit_wait_s = self.snooze_until = self._postponed_since = None
        self.break_since = now - timedelta(seconds=min(self._rest_s, self.s.break_min_lock_s))
        self._served_s = self._rest_s = self._break_present_s = 0.0
        self.card = ""
        self._rotate_emergency(wall, fresh=True)
        ev.append(Event("break_shown", now, {"sit": True, "stretch_s": round(self.active_s)}))

    def _sit_tick(self, now: datetime, in_call: bool, dt: float, wall: float, ev: list[Event]) -> bool:
        """Предупреждения перед полной блокировкой: за SIT_SOON_S и за SIT_FINAL_S. True — угол экрана занят ими."""
        left = self.sit_left(now, in_call)
        if left is None or left > SIT_SOON_S:  # не грозит, или начался звонок и срок отодвинулся
            if self._sit_told and self.card in ("sit", "strip"):
                self.card = "strip" if left is not None and not self._sit_free else ""
            self._sit_told, self._sit_wait_s = False, None
            return False
        self._card_s += dt
        if self._sit_wait_s is not None:
            self._sit_wait_s -= dt
            if self._sit_wait_s <= 0:
                self._sit_show(now, wall, ev)
                return True
        elif left <= SIT_FINAL_S or not self._sit_told:
            final = left <= SIT_FINAL_S
            self._sit_told, self.card, self._card_s = True, "sit", 0.0
            self._sit_wait_s = SIT_FINAL_S if final else None
            ev.append(Event("sit_warning", now, {"left_s": round(SIT_FINAL_S if final else left)}))
        self._sit_shown_s = left if self._sit_wait_s is None else self._sit_wait_s
        if self.card != "strip":
            self.card = "sit" if self._sit_wait_s is not None or self._card_s < CARD_OPEN_S else "strip"
        return True

    def _remind_day(self, now: datetime, idle_s: float, dt: float, in_call: bool, wall: float, ev: list[Event]) -> None:
        """Перерыв ждёт программу или звонок: экран открыт, но о перерыве напоминает карточка в углу."""
        if self.card == "night":
            self.card = ""
        self._night_card_s = 0.0
        if self.break_since is not None:  # перерыв на экране: там и про воду, и про разминку
            self.card, self._water_wait_s = "", None
            return
        held = self._postponed_since is not None and self._break_due(now, False)
        if held:
            self._held_s += dt
            self._water_wait_s = None  # пора снова вставать: вопрос о воде прошлого перерыва уже не нужен
        if self.card == "walk" and self._sit_free:
            self._walk(now, idle_s, dt, ev)
            return
        if self.card != "walk" and self._sit_tick(now, in_call, dt, wall, ev):
            return
        if not held:
            if self.card in (*REMIND_CARDS, "walk"):
                self.card = ""
            self._ask_water_again(dt)
            self._tell_day(now, idle_s, ev)
            return
        self._card_s += dt
        if self.card == "walk":
            self._walk(now, idle_s, dt, ev)
        elif self.card in ("due", "again"):
            if self._card_s >= CARD_OPEN_S:
                self.card = "strip"
        elif self.card != "strip":
            self.card = ""
            self._card_wait_s -= dt
            if self._card_wait_s <= 0:
                self._open_card()
                ev.append(Event("break_reminder", now, {**self._held_by(), "again": self.snoozed}))

    def _open_card(self) -> None:
        self.card, self._card_s = "again" if self.snoozed else "due", 0.0

    def _walk(self, now: datetime, idle_s: float, dt: float, ev: list[Event]) -> None:
        """Отсчёт после «Встаю»: засчитывается, только если к мыши и клавиатуре не прикасались."""
        self._walk_s += dt
        self._rest_s += dt
        if self._walk_s - idle_s > WALK_GRACE_S:
            self._open_card()
            ev.append(Event("break_interrupted", now, {"left_s": round(self.walk_left)}))
        elif self.walk_left == 0:
            ev.append(Event("break_done", now, {**self._held_by(), "stretch_s": round(self.stretch_s)}))
            self._end_break()
            self.card = "done"

    def _ask_water_again(self, dt: float) -> None:
        if self._water_wait_s is not None:
            self._water_wait_s -= dt
            if self._water_wait_s <= 0:
                self.card, self._water_wait_s = "water", None

    def _tell_day(self, now: datetime, idle_s: float, ev: list[Event]) -> None:
        """Вчерашняя запись и дневной предел. Только в свободный угол и только когда за компьютером кто-то есть."""
        level = self.limit_level
        if level == 0:
            self._limit_seen = 0  # новый день
        if self.card == "limit":
            self._limit_seen = max(self._limit_seen, level)  # карточка не закрыта, а часы в ней уже новые
        if self.card or self._busy or idle_s > SEAT_S:  # во время звонка и показа экрана молчим
            return
        if self.note:
            self.card = "note"
        elif level > self._limit_seen:
            self.card, self._limit_seen = "limit", level
            ev.append(Event("day_limit", now, {"level": level, "active_s": round(self._day_s)}))

    def _remind_night(self, now: datetime, dt: float, ev: list[Event]) -> None:
        """Ночную блокировку держит программа: «Пора спать» сразу и потом каждые NIGHT_CARD_S."""
        self._water_wait_s = None
        if self.card != "night":
            self.card = ""
        if not self._night_held or self._unlocked(now):
            self.card, self._night_card_s = "", 0.0
            return
        self._night_card_s -= dt
        if self._night_card_s <= 0:
            self.card, self._night_card_s = "night", NIGHT_CARD_S
            ev.append(Event("night_reminder", now, {"program": self._program}))

    def _check_time(self, now: datetime, ticks_ms: int, wall: float, was_locked: bool, ev: list[Event]) -> tuple[float, bool]:
        if self._last is None:
            self._last = (ticks_ms, wall, now)
            return 0.0, False
        last_ticks, last_wall, last_now = self._last
        self._last = (ticks_ms, wall, now)
        d_ticks = (ticks_ms - last_ticks) / 1000
        d_wall = wall - last_wall
        self._follow_local_shift((now - last_now).total_seconds() - d_wall)
        dt = min(max(d_ticks, 0.0), MAX_STEP_S)
        clock = clock_events(now, d_wall - d_ticks, was_locked)
        if clock:
            ev.extend(clock)
            return dt, False
        return dt, d_wall > RESUME_GAP_S

    def _follow_local_shift(self, shift_s: float) -> None:
        """Местное время сдвинулось относительно UTC: переход на летнее или зимнее время или новый часовой пояс."""
        step = round(shift_s / OFFSET_STEP_S) * OFFSET_STEP_S
        if not step or abs(shift_s - step) > RESUME_GAP_S:
            return
        delta = timedelta(seconds=step)
        for name in LOCAL_TIMERS:
            value = getattr(self, name)
            if value is not None:
                setattr(self, name, value + delta)
        if self._quiet is not None:
            self._quiet.shift(delta)

    def _night_tick(self, now: datetime, idle_s: float, resumed: bool, wall: float, ev: list[Event]) -> None:
        night = self.night(now)
        self._follow_power_night(now, night)
        if night.report != self._night_key:
            self._night_key = night.report
            self._night_started = False
            self._slept_at = None
            if night.report != self._counted_night:  # та же ночь после перевода часов: попытки и ожидание сохраняем (после смены пояса _counted_night сброшен, см. zone_changed)
                self._counted_night = night.report
                self.flash_used = 0
                self.emergency_used = 0
                self.wait_until = None
            self.ai_request = False  # галочка живёт одну ночь
            self._ai_mode = False
            if self.break_since is not None:
                ev.append(Event("break_cancelled", now, {"reason": "night"}))
            self._end_break()
        held = self._hold_s > 0  # окна отчёта ждут вместе с блокировкой: отметок не ставим, и они откроются после программы, если ещё не поздно
        if not held and now >= night.report and self._report_for != night.report:
            self._report_for = night.report
            if now < night.lock:
                self.report_open = True
                ev.append(Event("report_shown", now))
        if not held and night.reminder <= now < night.lock and self._reminder_for != night.reminder:
            self._reminder_for = night.reminder
            self.report_open = True
            ev.append(Event("reminder_shown", now))
        if not held and night.lock - timedelta(seconds=FINAL_WARNING_S) <= now < night.lock and self._final_for != night.report:
            self._final_for = night.report
            self.report_open = True  # окно отчёта снова на экране, если его закрыли
            ev.append(Event("final_warning_shown", now))
        lock_due = now >= night.lock
        if self.wait_until is not None and now >= self.wait_until:
            self._unlock(now, "emergency", self.s.unlock_min, ev)
        # Пока Windows выключается, экран открыт: иначе не ответить программе, которая спрашивает про несохранённую работу
        visible = lock_due and not self._unlocked(now) and not held and self._power_running != "shutdown"
        if lock_due and held and not self._night_held:
            self._night_held = True
            ev.append(Event("exception_start", now, {"program": self._program, "reason": self._reason}))
        elif not held:
            self._end_hold(now, ev)
        if visible and not self._lock_shown:
            self._lock_shown = True
            self.report_open = False
            self.lock_since = now
            self._slept_at = None
            self._rotate_emergency(wall, fresh=True)
            if not self._night_started:
                self._night_started = True
                ev.append(Event("night_lock_start", now))
            self._ai_on_lock(now, night, ev)
        elif not visible and self._lock_shown:
            self._lock_shown = False
            self.lock_since = None
            if held:
                self._end_ai_mode(now, "exception", ev)
        elif visible and (resumed or self._input_after_sleep(now, idle_s)):  # экран снова включили: до сна опять sleep_after_min
            self._restart_delay(now)
        self._ai_check(now, night, ev)

    def _follow_power_night(self, now: datetime, night: Night) -> None:
        """Отмена и истраченная попытка живут, пока ночь не кончилась. Настройки могут сдвинуть и её начало, и утро:
        новая ночь — только та, что началась после прежнего утра, иначе вторая попытка появилась бы той же ночью."""
        until = self._power_until
        if until is not None and (until <= night.report or now < until - timedelta(days=1)):  # второе — часы вернули на прежний день
            self._power_used, self.power_error, until = "", None, None
        self._power_until = night.morning if until is None else max(until, night.morning)

    def _power_tick(self, now: datetime, mic: bool, use_known: bool) -> None:
        """Пора ли усыпить или выключить компьютер. Действие назначается заново каждый тик: помеха, которая появилась только что, его снимает."""
        self.power_ready = ""
        once = self.night_action in ONCE_ACTIONS
        waiting = not self._lock_shown or self.wait_until is not None or self._ai_mode
        if not use_known:  # звук не прочитан: неизвестно, не идёт ли звонок в программе из списка
            waiting = waiting or once or bool(self.s.allowed_programs)
        if once and mic:  # сон звонку мешал и раньше, а оборвать его выключением нельзя
            waiting = True
        if waiting:
            self._power_calm_s = 0.0
            self._drop_power()
        elif self.power_left(now) == 0:
            if once:
                self.power_ready = self.night_action
            else:
                self._slept_at, self.sleep_due = now, True

    def _end_hold(self, now: datetime, ev: list[Event]) -> None:
        if self._night_held:
            self._night_held = False
            ev.append(Event("exception_end", now, {"program": self._program}))

    def _input_after_sleep(self, now: datetime, idle_s: float) -> bool:
        """После запроса сна был ввод. Погашенный экран включает любое движение мыши, а паузы в опросе (resumed) при этом может не быть."""
        return self._slept_at is not None and now - timedelta(seconds=idle_s) > self._slept_at

    def _unlocked(self, now: datetime) -> bool:
        return self.unlock_from is not None and self.unlock_from <= now < self.unlock_until

    def _unlock(self, start: datetime, method: str, minutes: float, ev: list[Event]) -> None:
        self._begin_unlock(start, method, minutes)
        ev.append(Event("unlock", start, {"method": method}))
        self._end_ai_mode(start, "unlock", ev)

    def _begin_unlock(self, start: datetime, method: str, minutes: float) -> None:
        self.unlock_from = start
        self.unlock_until = start + timedelta(minutes=minutes)
        self.wait_until = None
        self._unlock_method = method
        self._warned = False
        self._warning_on = False
        self._drop_power()  # экран открыли между опросами: назначенное действие уже не к месту

    def _warn_before_lock(self, now: datetime, in_call: bool, ev: list[Event]) -> None:
        """За warn_before_lock_s до конца разблокировки или ожидания программы: предупреждение один раз, потом экран заблокируется.
        Программу учитываем, только если она правда что-то держит: ночную блокировку или перерыв, который не ждёт ещё и звонка."""
        held = self._hold_s > 0 and (self._night_held or (self._postponed_since is not None and not in_call))
        if self._in_use or self.card == "walk" or not (self._unlocked(now) or held):
            self._warning_on = False
            if self._in_use:
                self._warned = False  # программа снова занята: перед блокировкой предупредим заново
            return
        if not self._warned and self.lock_returns_in(now) <= self.s.warn_before_lock_s:
            self._warned = True
            self._warning_on = True
            ev.append(Event("lock_warning", now, {"method": "program" if held and not self._unlocked(now) else self._unlock_method}))

    def _end_night(self, now: datetime, ev: list[Event]) -> None:
        self._end_ai_mode(now, "morning", ev)
        self._end_hold(now, ev)
        self._drop_power()
        if self._night_started:
            ev.append(Event("night_lock_end", now))
        self._night_key = None
        self._night_started = False
        self._lock_shown = False
        self.lock_since = None
        self.report_open = False
        self.unlock_from = self.unlock_until = None  # ожидание кода не сбрасываем: иначе перевод часов его отменял бы
        self.ai_request = False

    # Режим «ИИ работает ночью»

    def set_ai_request(self, on: bool, now: datetime) -> None:
        """Галочка «Сейчас в фоне работает ИИ» в окне отчёта. Ставится только до блокировки и только когда ИИ виден."""
        if not self.s.ai_mode_enabled:
            return
        if not on:
            if self.ai_request:
                self.ai_request = False
                self._events.append(Event("ai_mode_requested", now, {"on": False}))
            return
        night = self.night(now)
        if self.ai_request or not night.report <= now < night.lock or not self._ai_active:
            return
        self.ai_request = True
        self._events.append(Event("ai_mode_requested", now, {"on": True, "processes": list(self._ai_names)}))

    def _ai_on_lock(self, now: datetime, night: Night, ev: list[Event]) -> None:
        """Появилась блокировка: режим «ИИ» включается, только если галочка стоит, ИИ виден и ai_cap_time ещё не настал."""
        if not self.ai_request:
            return
        if now >= night.cap:
            ev.append(Event("ai_mode_not_started", now, {"reason": "cap"}))
        elif self._ai_active:
            self._ai_mode = True
            self._quiet = QuietTimer(now)
            ev.append(Event("ai_mode_start", now, {"processes": list(self._ai_names)}))
        else:
            ev.append(Event("ai_mode_not_started", now, {"reason": "no_ai"}))

    def _ai_check(self, now: datetime, night: Night, ev: list[Event]) -> None:
        """Пока режим «ИИ» идёт: тишина ai_quiet_min или ai_cap_time заканчивают его."""
        if not self._ai_mode or self._quiet is None:
            return
        if self._quiet.update(now, self._ai_active) >= self.s.ai_quiet_min * 60:
            self._end_ai_mode(now, "quiet", ev)
        elif now >= night.cap:
            self._end_ai_mode(now, "cap", ev)

    def _end_ai_mode(self, at: datetime, reason: str, ev: list[Event]) -> None:
        """Режим «ИИ» закончился. После тишины или ai_cap_time сон наступает сразу, без sleep_after_min.
        Гибернация и выключение всё равно дают минуту на отмену: спокойствие считается заново."""
        if not self._ai_mode:
            return
        self._ai_mode = False
        self._quiet = None
        ev.append(Event("ai_mode_end", at, {"reason": reason}))
        if reason in ("quiet", "cap"):
            self.lock_since = at - timedelta(minutes=self.s.sleep_after_min)
            self._slept_at = None
            self._power_calm_s = 0.0

    def _cancel_manual(self, now: datetime, reason: str, ev: list[Event]) -> None:
        """Перерыв, начатый из трея, снят. Счётчик активного времени остаётся: свой срок следующий перерыв не сдвигает."""
        self._manual, self.break_since = False, None
        ev.append(Event("break_cancelled", now, {"reason": reason}))

    def _end_break(self) -> None:
        self.active_s = 0.0
        self._manual = False
        self._break_warned = False  # следующий перерыв снова предупредит заранее
        self.snoozed = False
        self.snooze_until = None
        self.break_since = None
        self._postponed_since = None
        self.sit_lock = self._sit_free = self._sit_told = False
        self._sit_wait_s = None
        self._served_s = self._rest_s = 0.0
        self._held_s = self._held_active_s = self._card_wait_s = 0.0
        if self.card in (*REMIND_CARDS, "walk"):
            self.card = ""

    def _apply_pending(self, now: datetime, ev: list[Event]) -> None:
        if self._pending is None or now < self._pending[1]:
            return
        new, until = self._pending
        self._pending = None
        night = night_for(now, new, self.start)
        if night.report <= until <= now < night.morning:  # новое утро позже: ночь, в которую сохраняли, ещё идёт, и новое ночное действие её не касается
            self._apply(_with(new, self.s, POWER_FIELDS), new, now, ev, True)
        else:
            self._apply(new, new, now, ev, True)

    def _apply(self, ready: Settings, new: Settings, now: datetime, ev: list[Event], record: bool) -> None:
        """Действуют ready, остальное из new ждёт утра. record — записать действующий набор, даже если он не изменился. Порядок событий важен: settings_changed в журнале гасит прежнее отложенное."""
        self._pending = None
        if record or ready != self.s:
            self.s = ready
            ev.append(Event("settings_changed", now, {"settings": settings_payload(ready)}))
        if ready != new:
            until = self._next_morning(now)
            self._pending = (new, until)
            ev.append(Event("settings_pending", now, {"settings": settings_payload(new), "until": until.isoformat(timespec="minutes")}))

    def _next_morning(self, now: datetime, morning: str | None = None) -> datetime:
        at = datetime.combine(now.date(), time()) + _clock(morning or self.s.morning_time)
        return at if at > now else at + timedelta(days=1)

    def _night_skipped(self, now: datetime) -> bool:
        """Первое сохранение при установке с «утром»: до ближайшего утра ночь не блокируется, перерывы идут как обычно."""
        return self._night_skip_until is not None and now < self._night_skip_until

    # Действия пользователя и служебные вызовы.

    def water_drunk(self, now: datetime) -> list[Event]:
        if self.break_since is None or self.break_wait_left(now) > 0:
            return []
        ev = [Event("water_drunk", now, {"stretch_s": round(self.active_s)})]
        self._end_break()
        return ev

    def break_now(self, now: datetime) -> list[Event]:
        """«Перерыв сейчас» из трея: перерыв раньше срока засчитывается как обычный."""
        if not self.can_break_now(now):
            return []
        if self._busy:
            return self.remind_go(now)
        self._manual, self.break_since = True, now
        self._break_present_s = self._served_s = 0.0
        return [Event("break_shown", now, {"manual": True})]

    def snooze(self, now: datetime) -> list[Event]:
        if self.manual_break:
            ev: list[Event] = []
            self._cancel_manual(now, "user", ev)
            return ev
        if self.sit_lock:
            return self._sit_skip(now, "button") if self.sit_skip_available(now) else []
        if not self.snooze_available(now):
            return []
        self.snoozed = True
        self.snooze_until = now + timedelta(minutes=self.s.snooze_min)
        self.break_since = None
        return [Event("break_snoozed", now)]

    def _sit_skip(self, now: datetime, method: str) -> list[Event]:
        """Экран открыли раньше срока. Счётчик не обнуляется: без перерыва блокировка вернётся через SIT_BACK_S."""
        left = self.break_wait_left(now)
        self._sit_skip_at = now
        self.sit_lock, self.break_since, self._sit_free = False, None, True
        self.snooze_until = now + timedelta(seconds=SIT_BACK_S)
        return [Event("sit_skip", now, {"method": method, "left_s": round(left)})]

    def restore_sit_skip(self, at: datetime) -> None:
        """Сегодня экран уже открывали раньше срока до перезапуска."""
        self._sit_skip_at = at

    # Кнопки напоминания. Карточка меняется раз в секунду: нажатие не из того состояния ничего не делает.

    def remind_go(self, now: datetime) -> list[Event]:
        """«Встаю»: пошёл отсчёт перерыва."""
        if self.card not in REMIND_CARDS:
            return []
        self.card, self._walk_s = "walk", 0.0
        return [Event("break_walk", now)]

    def remind_later(self, now: datetime) -> list[Event]:
        """«Через 10 минут»: один перенос на перерыв, общий с «Отложить» на экране перерыва."""
        if self.card != "due":
            return []
        self.card, self.snoozed, self._card_wait_s = "", True, self.s.snooze_min * 60
        return [Event("break_snoozed", now, {"reminder": True})]

    def remind_fold(self) -> None:
        if self.card in ("again", "sit"):
            self.card = "strip"

    def remind_water(self, now: datetime, drunk: bool) -> list[Event]:
        """Ответ на «Вода выпита?». После «Ещё нет» спросим ещё один раз."""
        asked, first = self.card in ("done", "water"), self.card == "done"
        if not asked:
            return []
        self.card = ""
        if drunk:
            return [Event("water_drunk", now, {"reminder": True})]
        if first:
            self._water_wait_s = self.s.snooze_min * 60
        return []

    def remind_ok(self, now: datetime) -> list[Event]:
        """«Понятно»: «Пора спать» и дневной предел — до следующего раза, вчерашняя запись — насовсем."""
        card = self.card
        if card not in ("night", "limit", "note"):
            return []
        self.card = ""
        if card != "note":
            return []
        self.note = ""
        return [Event("note_read", now)]

    def report_closed(self) -> None:
        self.report_open = False

    def open_report(self) -> None:
        self.report_open = True

    def submit(self, now: datetime, wall: float, typed: str, secret: str | None) -> str:
        """Введённый код: сначала флешка, потом резервный. '' — принят. Иначе причина: usb_off, emergency_off (способ выключен в настройках),
        usb_limit, emergency_limit (попытки на эту ночь кончились) или wrong."""
        if self.sit_code_available(now):
            if not self._emergency_matches(typed):
                return "wrong"
            self._events.extend(self._sit_skip(now, "code"))
            return ""
        if not self._lock_shown:
            return "wrong"
        if secret and self._flash_matches(wall, typed, secret):
            if self.s.flash_unlocks_per_night == 0:
                return "usb_off"
            if self.flash_spent:
                return "usb_limit"
            self.flash_used += 1
            self._begin_unlock(now, "usb_code", self.s.usb_unlock_min)
            self._events.append(Event("unlock", now, {"method": "usb_code"}))
            self._end_ai_mode(now, "unlock", self._events)
            return ""
        if self.wait_until is None and self._emergency_matches(typed):
            if self.s.emergency_unlocks_per_night == 0:
                return "emergency_off"
            if self.emergency_spent:
                return "emergency_limit"
            self.emergency_used += 1
            self.wait_until = now + timedelta(minutes=self.s.emergency_wait_min)
            self._drop_power()
            self._rotate_emergency(wall, fresh=True)
            self._events.append(Event("emergency_accepted", now))
            return ""
        return "wrong"

    def key_unlock(self, now: datetime, secret: str) -> str:
        """Кнопка «Разблокировать флешкой» (usb_one_click): код не набирают. secret прочитан с флешки и проверен в runtime.
        '' — открыто; иначе wrong, usb_off или usb_limit, как у кода. Счётчик, лимит и длина разблокировки — как у кода с флешки."""
        if secret and self.s.usb_one_click and self.sit_code_available(now):  # полная блокировка днём: ночные попытки не тратятся
            self._events.extend(self._sit_skip(now, "usb"))
            return ""
        if not self._lock_shown or not secret or not self.s.usb_one_click or self.wait_until is not None:
            return "wrong"  # в этих случаях кнопку на экране не показываем
        if self._unlocked(now):  # второй клик до следующего опроса: экран уже открыт, вторую попытку не тратим
            return ""
        if self.s.flash_unlocks_per_night == 0:
            return "usb_off"
        if self.flash_spent:
            return "usb_limit"
        self.flash_used += 1
        self._unlock(now, "usb_code", self.s.usb_unlock_min, self._events)
        return ""

    def _flash_matches(self, wall: float, typed: str, secret: str) -> bool:
        """Принимаются текущее и предыдущее окно."""
        window = flash_window(wall, self.s.flash_code_period_min * 60)
        given = typed.strip().encode()
        codes = (flash_code(secret, w, self.s.flash_code_len) for w in (window, window - 1))
        return any(hmac.compare_digest(given, code.encode()) for code in codes)

    def _emergency_matches(self, typed: str) -> bool:
        """Принимаются текущий и предыдущий резервный код, как у флешки."""
        given = typed.strip().encode()
        codes = (self.emergency_code, self._emergency_prev)
        return any(code is not None and hmac.compare_digest(given, code.encode()) for code in codes)

    def _rotate_emergency(self, wall: float, fresh: bool = False) -> None:
        """Резервный код меняется каждые emergency_code_period_min минут. fresh — новый показ блокировки или принятый код."""
        window = flash_window(wall, self.s.emergency_code_period_min * 60)
        if fresh or window != self._emergency_window:
            self._emergency_prev = None if fresh else self.emergency_code
            self.emergency_code = self._make_code()
            self._emergency_window = window

    def restore_night(self, night_key: datetime, flash_used: int, emergency_used: int, accepted_at: datetime | None) -> None:
        """После перезапуска счётчики ночи и ожидание резервного кода берутся из журнала: перезапуск не даёт новых попыток."""
        self._night_key = night_key
        self._counted_night = night_key
        self.flash_used = flash_used
        self.emergency_used = emergency_used
        if accepted_at is not None:
            self.wait_until = accepted_at + timedelta(minutes=self.s.emergency_wait_min)

    def zone_changed(self) -> None:
        """Пояс сменили утром или днём. Ночь по новым часам считается новой: попытки начинаются заново, как и в журнале после смены."""
        self._counted_night = None
        self.flash_used = 0
        self.emergency_used = 0
        self._power_used, self.power_error, self._power_until = "", None, None

    def restore_unlock(self, start: datetime, method: str, now: datetime) -> None:
        """Разблокировка, которая ещё идёт после перезапуска, продолжается до своего конца. Окно берём из журнала, новое событие не пишем."""
        minutes = self.s.usb_unlock_min if method == "usb_code" else self.s.unlock_min
        if start + timedelta(minutes=minutes) > now:
            self._begin_unlock(start, method, minutes)

    def dismiss_warning(self) -> None:
        self._warning_on = False
        self._break_warning_on = False  # на экране одно окно предупреждения: закрыли его — оба предупреждения сняты

    def test_escape(self, now: datetime) -> list[Event]:
        """Ctrl+Shift+F12 в тестовом режиме: снимает текущую блокировку."""
        if not self.s.test_mode:
            return []
        ev: list[Event] = []
        if self.break_since is not None:
            self._end_break()
            ev.append(Event("test_exit", now, {"what": "break"}))
        if self._lock_shown:
            self._unlock(now, "test", self.s.unlock_min, ev)
        return ev

    def request_settings(self, new: Settings, now: datetime) -> None:
        """Новые настройки вступят утром, в morning_time, если не выбрано «сразу». Программы и ночное действие днём вступают сразу, а с report_time ждут утра; вид экрана — сразу. Первая настройка при установке применяется сразу, но ночь до утра не блокируется, если не выбрано «сразу». В тестовом режиме игнорируются."""
        if self.s.test_mode:
            return
        first, self._setup_open = self._setup_open, False
        if first and not new.apply_changes_now:
            self._night_skip_until = self._next_morning(now, new.morning_time)
            self._events.append(Event("night_skip", now, {"until": self._night_skip_until.isoformat(timespec="minutes")}))
        if new == self.s:
            if first:  # первая настройка без изменений: журналу нужен снимок действующих настроек, иначе перезапуск его не найдёт
                self.record_settings(now)
            if self._pending is not None:  # отложенное отменили: файл вернули к действующему набору
                self._pending = None
                self._events.append(Event("settings_pending", now, {"settings": None}))
            return
        at_once = first or self.s.apply_changes_now
        coming = night_for(now, new, self.start)
        # «Сразу» может начать ночь прямо сейчас: для ночного действия это уже ночь, в свою ночь оно не вступает
        if self.in_night(now) or (at_once and coming.report <= now < coming.morning):
            ready = _with(new, self.s, POWER_FIELDS if first else DAY_FIELDS) if at_once else self.s
        else:
            ready = new if at_once else _with(self.s, new, DAY_FIELDS)
        self._apply(_with(ready, new, SCREEN_FIELDS), new, now, self._events, first)

    def restore_pending(self, new: Settings, until: datetime) -> None:
        """Отложенное изменение из журнала после перезапуска. Срок тот же, что был записан: перезапуск его не сдвигает."""
        self._pending = (new, until)

    def apply_overdue(self, now: datetime) -> None:
        """Отложенное изменение, чей срок прошёл, пока программы не было. До вопроса «ночь ли сейчас»: новое утро могло продлить ночь."""
        self._apply_pending(now, self._events)

    def record_settings(self, now: datetime) -> None:
        """Записывает в журнал действующие настройки. Нужно, когда журнал о них ещё не знает: первый запуск с журналом или обновление."""
        self._events.append(Event("settings_changed", now, {"settings": settings_payload(self.s)}))

    @property
    def setup_open(self) -> bool:
        """Первая настройка при установке ещё не сохранена."""
        return self._setup_open

    @property
    def pending_settings(self) -> Settings | None:
        """Настройки, которые ждут утра."""
        return self._pending[0] if self._pending is not None else None

    def take_events(self) -> list[Event]:
        """События, накопленные вне опроса (сохранение настроек). Их пишем в журнал сразу: выход до следующего опроса не должен их терять."""
        ev, self._events = self._events, []
        return ev

    def take_sleep(self) -> bool:
        due, self.sleep_due = self.sleep_due, False
        return due

    def take_active_s(self) -> float:
        seconds, self._unflushed_s = self._unflushed_s, 0.0
        return seconds

    def restore_limit(self, level: int) -> None:
        """О дневном пределе сегодня уже говорили до перезапуска."""
        self._limit_seen = level

    def restore_active(self, active_s: float) -> None:
        self.active_s = max(0.0, active_s)
