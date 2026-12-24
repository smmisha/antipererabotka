"""Главный цикл: опрос раз в секунду, журнал, heartbeat, блокировки, трей и сон. Всё UI — в главном потоке."""

from __future__ import annotations

import copy
import math
import queue
import random
import shutil
import sqlite3
import time
import tkinter as tk
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import ai_watch, config, presence, programs, report, settings_form, usbkey, winapi
from .config import ACK_ACTIONS, ONCE_ACTIONS, Config, Settings
from .core import SIT_BACK_S, Core, Event, bypass_event, clock_events, flash_code as make_flash_code, flash_window, key_matches, restored_active, same_boot, usb_key_allowed
from .failsafe import ErrorThrottle, FailCounter, append_error_log
from .storage import Storage
from .tray import Tray
from .ui_card import Card, WarningWindow
from .ui_lock import LockScreen
from .ui_report import NOTE_MAX, ReportWindow
from .ui_settings import SettingsWindow

if TYPE_CHECKING:
    from PIL import Image

TICK_MS = 1000
JOURNAL_BACKLOG = 1000  # событий, которых журнал пока не принял, помним не больше стольких
BEAT_S = 10.0
FLUSH_S = 30.0
MOVES = 8  # движений для разминки: тексты move_1 — move_8
NOTE_DAYS = 14  # вчерашняя запись ждёт первого рабочего дня после отпуска, но не вечно
CONFIG_CHECK_S = 5.0
NIGHT_CODE_KINDS = ("emergency_accepted", "unlock")  # по ним после перезапуска восстанавливаем попытки ночи
NIGHT_MESSAGES = {
    "wrong": "night_code_wrong",
    "usb_limit": "night_limit_usb",
    "emergency_limit": "night_limit_emergency",
    "usb_off": "night_usb_off",
    "emergency_off": "night_emergency_off",
}
CALL_HOLD_S = 15.0  # звонок ещё идёт столько после последнего признака: связь рвётся, гарнитуру меняют
HIBERNATE_GAP_S = 10.0  # опроса не было дольше: гибернация состоялась и компьютер проснулся
POWER_LEFT = {"sleep": "power_left_sleep", "hibernate": "power_left_hibernate", "shutdown": "power_left_shutdown"}
POWER_FAILED = {
    "sleep": "power_failed_sleep",
    "hibernate": "power_failed_hibernate",
    "shutdown": "power_failed_shutdown",
    "awake": "power_failed_awake",
}
POWER_REASONS = {
    "error": "power_reason_error",
    "blocked": "power_reason_blocked",
    "same_boot": "power_reason_same_boot",
    "no_resume": "power_reason_no_resume",
    "journal": "power_reason_journal",
}
PREVIEW_SCALE, PREVIEW_ZONE = 1.25, (961, 504)  # фон в настройках: место под текст, как у перерыва на экране 1920x1200


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _minutes(texts: dict, value: float) -> str:
    """«1 минуту», «2 минуты», «5 минут»: число и слово в нужной форме. Форм две (английский) или три."""
    forms = texts["minutes_forms"].split("|")
    if len(forms) < 3:
        form = forms[0] if value == 1 else forms[-1]
    elif value % 1:
        form = forms[1]
    elif value % 10 == 1 and value % 100 != 11:
        form = forms[0]
    else:
        form = forms[1] if 2 <= value % 10 <= 4 and not 12 <= value % 100 <= 14 else forms[2]
    return f"{_num(value)} {form}"


def _mmss(seconds: float) -> str:
    seconds = max(0, math.ceil(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _utc_offset(now: datetime) -> str:
    """«UTC+2»: по каким часам идёт расписание. Название пояса Windows пишется только в журнал."""
    minutes = round(now.astimezone().utcoffset().total_seconds() / 60)
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{'+' if minutes >= 0 else '-'}{hours}" + (f":{rest:02d}" if rest else "")


def _utc_now() -> datetime:
    """Текущее время по UTC, наивное: смена местных часов его не сдвигает."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _failure(data: object) -> tuple[str, str, int] | None:
    """Отказ ночного действия из данных power_failed. None — запись испорчена: показывать нечего, запуск не падает."""
    if not isinstance(data, dict):
        return None
    action, reason, code = data.get("action"), data.get("reason"), data.get("code")
    if not isinstance(action, str) or action not in POWER_FAILED or not isinstance(reason, str) or reason not in POWER_REASONS:
        return None
    return action, reason, code if type(code) is int else 0


class Runtime:
    # Значения по умолчанию на уровне класса: объект, собранный без __init__ (тесты), тоже работает
    _unlogged: tuple[Event, ...] | list[Event] = ()  # события, которых журнал пока не принял: пишем на следующем шаге
    _guard_reported = False  # сообщение о неустановленном хуке клавиатуры уже записано
    _ack_reported = False  # строка о ночном действии без согласия уже записана
    _audio: programs.AudioWatch | None = None
    _use_watch: programs.UseWatch | None = None
    _call_until = 0.0  # до этого момента (time.monotonic) звонок считается идущим
    _caller = ""  # кто записывает звук: имя для подсказки у значка, пусто — не узнать
    _in_call = False  # итог последнего опроса: по нему же решают, ставить ли медиа на паузу
    _mic_busy = False
    _use_known = True
    _poll_mark: tuple[float, float] | None = None  # тики и часы прошлого опроса, в секундах
    _sleep_code = 0  # код Windows последнего отказа обычного сна
    _notice: tuple[str, str, int] | None = None  # отказ ночного действия, о котором ещё не сказали вне блокировки
    remind: Card | None = None  # напоминание, пока перерыв или блокировку держит программа
    _break_ready = False  # пункт трея «Перерыв сейчас» доступен
    _day_mark: date | None = None  # день, для которого прочитаны активное время, предел и записи
    _day_saved = 0.0  # активные секунды этого дня, уже записанные в журнал
    _day_stale = True  # журнал с тех пор изменился: сумму пора прочитать заново
    _note = ""  # записанное сегодня в отчёте: что сделать завтра
    _move = 0  # номер движения на этом перерыве
    _notice_shown = False  # в окне предупреждения сейчас он, а не «Скоро блокировка»

    def __init__(
        self,
        root: tk.Tk,
        *,
        data: Path,
        cfg: Config,
        storage: Storage,
        test: bool,
        test_key_dir: str | None,
        config_error: str | None = None,
        first_run: bool = False,
    ) -> None:
        self.root = root
        self.data = data
        self.cfg = cfg
        self.storage = storage
        self.test = test
        self.test_key_dir = test_key_dir
        self._config_error = config_error
        self._first_run = first_run  # новый config.json при этом запуске: первая настройка применяется сразу
        self.cfg_path = data / config.CONFIG_NAME
        self.settings: Settings = config.short_settings() if test else cfg.settings
        self.core: Core | None = None
        self.actions: queue.Queue[str] = queue.Queue()
        self.lock = LockScreen(
            root,
            on_water=self.water_drunk,
            on_snooze=self.snooze,
            on_code=self.emergency,
            on_key=self.key_unlock,
            on_cancel=self.cancel_power,
            on_test_exit=self.test_exit if test else None,
        )
        self.report = ReportWindow(root, on_close=self.report_closed, on_ai=self.ai_request, on_note=self.save_note)
        self.warn = WarningWindow(root, on_close=self.warning_closed, brand=self._brand)
        self.remind = Card(root, brand=self._brand, shared=False)  # карточка появляется посреди звонка: собеседникам её видеть незачем
        self.settings_ui = SettingsWindow(
            root,
            view=self._settings_view,
            on_save=self.save_settings,
            on_key=self.make_key,
            on_programs=self._running_programs,
            on_find=self._find_program,
            on_icons=self._program_icons,
            on_preview=self._preview,
        )
        self._audio = programs.AudioWatch()
        self.presence = presence.Presence()
        self.tray = Tray(
            title=cfg.texts["app_name"],
            break_label=lambda: self.cfg.texts["tray_break_now"],
            break_enabled=lambda: self._break_ready,
            on_break=lambda: self.actions.put("break"),
            stats_label=lambda: self.cfg.texts["tray_stats"],
            settings_label=lambda: self.cfg.texts["tray_settings"],
            on_stats=lambda: self.actions.put("stats"),
            on_settings=lambda: self.actions.put("settings"),
        )
        self.guard = winapi.KeyboardGuard()
        self.roots: set[str] = set()
        self.flash_secret: str | None = None
        self._flash_root: str | None = None
        self._lock_kind: str | None = None
        self._cfg_mtime = self._mtime()
        self._cfg_checked = 0.0
        self._beat_at = 0.0
        self._beat_state: str | None = None
        self._flush_at = 0.0
        self._unflushed = 0.0
        self._report_day = None
        self._report_data = None
        self._failsafe = FailCounter()
        self._throttle = ErrorThrottle()
        self._ai_watch: ai_watch.AiWatch | None = None
        self._ai_next = 0.0  # когда опрашивать процессы ИИ снова (time.monotonic)
        self._ai_last: tuple[bool, tuple[str, ...]] = (False, ())
        self._zone: str | None = None  # часовой пояс, по которому сейчас идёт расписание

    def start(self) -> None:
        if self._audio is not None:
            self._audio.start()
        self._zone = self._start_zone()  # раньше часов: фиксация пояса меняет местное время
        now = datetime.now()
        s = self.settings
        events = [
            Event("app_start", now, {"test": self.test}),
            Event(
                "settings_loaded",
                now,
                {
                    "file_size": self.cfg_path.stat().st_size if self.cfg_path.exists() else None,
                    "config_error": self._config_error,
                    "language": self.cfg.language,
                    "time_zone": self._zone,
                    "break_interval_min": s.break_interval_min,
                    "unlock_min": s.unlock_min,
                    "usb_unlock_min": s.usb_unlock_min,
                    "ai_cap_time": s.ai_cap_time,
                    "flash_unlocks_per_night": s.flash_unlocks_per_night,
                    "emergency_unlocks_per_night": s.emergency_unlocks_per_night,
                },
            ),
        ]
        if self._config_error:
            events.append(Event("config_invalid", now, {"reason": self._config_error}))
            self._log_error_text(f"config.json: {self._config_error}")
        try:
            last = self.storage.last_beat()
        except ValueError as exc:  # испорченный heartbeat не роняет запуск: без него обход не определить, строку перепишет первый beat
            self._log_error_text(f"heartbeat пропущен при запуске: {exc}")
            last = None
        if self._first_run and not self.test:
            self.storage.log([Event("first_run", now)])
        self.core = self._core_for_start(now, setup_open=self._setup_state())
        events += self.core.take_events()  # отложенное изменение и запись действующих настроек пишем вместе с остальным
        request = self._power_request(now)
        events += self._resolve_power(now, self._new_boot())
        if last is not None:
            beat_at, state, active_s = last
            rebooted, clock = self._restart_clock(now, beat_at, self.storage.last_clock())
            bypass = bypass_event(now, state, self.storage.ended_since(beat_at), rebooted)
            if bypass is not None and (request is None or request[0] < beat_at):  # после команды выключения конец программы ожидаем
                events.append(bypass)
            events += clock
            self.core.restore_active(restored_active(active_s, beat_at, now, self.core.s.idle_reset_min))
        if self.core.in_night(now):
            self._restore_night(now)
        bad_time = self.storage.bad_time_rows()
        if bad_time:  # такие строки чтение пропускает молча: число пишем один раз за запуск
            self._log_error_text(f"Журнал: строк со временем, записанным не текстом, пропущено: {bad_time}")
        self.storage.log(events)
        self._notice = self._open_notice(now)
        if any(ev.kind == "clock_change" for ev in events):  # перевод часов уже записан: новая метка сразу, иначе падение до первого heartbeat даст тот же сдвиг второй раз
            self.storage.beat(now, self.core.heartbeat_state(), self.core.active_s, time.time(), winapi.tick_ms(), winapi.boot_marker())
        self.roots = self._roots()
        self.tray.start()
        if self._audio is not None:
            self._audio.wait_first()  # без первого образца блокировка появилась бы посреди звонка в программе из списка
        self.root.after(TICK_MS, self._loop)

    def _rebooted_since(self, beat_at: datetime) -> bool:
        """Windows загрузилась позже последнего heartbeat: время загрузки = time.time() - GetTickCount64."""
        boot_at = time.time() - winapi.tick_ms() / 1000
        return boot_at > beat_at.timestamp() + 60

    def _restart_clock(self, now: datetime, beat_at: datetime, saved: tuple[float, int, int] | None) -> tuple[bool, list[Event]]:
        """Перезагрузка и перевод часов, пока программы не было: (перезагрузка была, события).
        Перезагрузку видно по метке загрузки и по счётчику тиков, часы для этого не нужны: их могли перевести.
        Без метки (строка старой версии или её не прочитать) перевод часов не проверяем: перезагрузку не исключить, и обход по часам был бы ложным. Перезагрузку тогда оцениваем по часам, как раньше."""
        if saved is None:
            return self._rebooted_since(beat_at), []
        saved_wall, saved_ticks, saved_boot = saved
        boot = winapi.boot_marker()
        if boot is None:
            return self._rebooted_since(beat_at), []
        ticks = winapi.tick_ms()
        if not same_boot(saved_ticks, saved_boot, ticks, boot):
            return True, []
        elapsed = (ticks - saved_ticks) / 1000  # настоящее время с heartbeat: тики идут и во сне, а часы могли смениться
        shift = (time.time() - saved_wall) - elapsed
        real_now = datetime.fromtimestamp(saved_wall + elapsed)  # настоящее местное время сейчас
        locked = self.core.night_locked(beat_at) or self.core.night_locked(real_now) or self.core.night_locked(now)  # точный момент перевода неизвестен: окно ночи в момент heartbeat, по настоящему времени и по показанному, как в Core.tick
        return False, clock_events(now, shift, locked)

    def _new_boot(self) -> bool:
        """Windows загрузилась заново после последнего heartbeat. Метку не прочитать — считаем, что запуск тот же."""
        saved = self.storage.last_clock()
        boot = winapi.boot_marker() if saved is not None else None
        return boot is not None and not same_boot(saved[1], saved[2], winapi.tick_ms(), boot)

    def _power_request(self, now: datetime) -> tuple[datetime, str] | None:
        """Последняя команда гибернации или выключения за сутки, о конце которой журнал не знает."""
        found = None
        for at, kind, data in self.storage.events_since(("power_request", "power_done", "power_failed"), now - timedelta(days=1)):
            action = data.get("action") if isinstance(data, dict) else None
            if kind == "power_request":
                found = (at, action) if action in ONCE_ACTIONS else None
            elif action in ONCE_ACTIONS:  # отказ сна или запрета сна команду не закрывает
                found = None
        return found

    def _resolve_power(self, now: datetime, rebooted: bool) -> list[Event]:
        """Чем кончилась команда, после которой программа не дожила до ответа. rebooted — Windows с тех пор загрузилась заново."""
        request = self._power_request(now)
        if request is None:
            return []
        at, action = request
        if rebooted and action == "shutdown":
            return [Event("power_done", now, {"action": action})]
        reason = "no_resume" if rebooted else "same_boot"
        if self.core.in_night(now) and at >= self._power_since(now):
            return self.core.power_failed(now, action, reason)
        return [Event("power_failed", now, {"action": action, "reason": reason, "code": 0})]  # ночь прошла: на экране новой ночи этого отказа нет

    def _power_since(self, now: datetime) -> datetime:
        """С какого времени журнал относится к этой ночи. С прошлого утра, а не с отчёта: время отчёта могли сдвинуть посреди ночи."""
        return self.core.night(now).morning - timedelta(days=1)

    def _open_notice(self, now: datetime) -> tuple[str, str, int] | None:
        """Отказ за сутки, окно о котором ещё не закрывали."""
        notice = None
        for _, kind, data in self.storage.events_since(("power_failed", "power_notice_closed"), now - timedelta(days=1), keep_damaged=("power_notice_closed",)):
            notice = _failure(data) if kind == "power_failed" else None
        return notice

    def _restore_power(self, now: datetime) -> None:
        """Отмена, истраченная попытка и отказ этой ночи. Режим «ИИ» без конца в журнале — тоже попытка: он пропал вместе
        с программой, а работу ИИ обрывать нельзя. Так же с галочкой до блокировки и с режимом, который прервала разблокировка
        или программа из списка: без перезапуска он вернулся бы."""
        kinds = ("power_request", "power_cancel", "power_failed", "ai_mode_requested", "ai_mode_start", "ai_mode_end")
        rows = self.storage.events_since(kinds, self._power_since(now), self.storage.zone_change_id(), keep_damaged=kinds[:2])
        ai_lost = False
        failure = None
        for _, kind, data in rows:
            if kind == "power_request":
                self.core.restore_power("tried")
            elif kind == "power_cancel":
                self.core.restore_power("cancelled")
            elif kind == "power_failed":
                failure = _failure(data) or failure
            else:
                data = data if isinstance(data, dict) else {}
                if kind == "ai_mode_start":
                    ai_lost = True
                elif kind == "ai_mode_requested":
                    ai_lost = data.get("on") is True
                elif data.get("reason") not in ("unlock", "exception"):
                    ai_lost = False
        if ai_lost:
            self.core.restore_power("tried")
        if self.core.power_error is None:  # отказ, найденный при этом запуске, новее
            self.core.power_error = failure

    def _restore_night(self, now: datetime) -> None:
        """Попытки ночи и идущая разблокировка берём из журнала: перезапуск не должен давать новые попытки или отменять открытый экран.
        Попытки считаем после последней читаемой смены пояса, как и раньше. Окно разблокировки и ожидание кода — после любой смены пояса:
        строка смены с нечитаемым временем закрывает ворота, но попыток не сбрасывает. Ожидание кода восстанавливаем, только пока оно ещё идёт."""
        night = self.core.night(now)
        flash, emergency, _, _ = self._night_journal(night.report, self.storage.zone_change_id())
        _, _, accepted_at, last_unlock = self._night_journal(night.report, self.storage.zone_row_id())
        if accepted_at is not None and accepted_at + timedelta(minutes=self.core.s.emergency_wait_min) <= now:
            accepted_at = None  # ожидание уже кончилось: строка с ранним временем не должна снимать блокировку, нужен новый код
        self.core.restore_night(night.report, flash, emergency, accepted_at)
        if last_unlock is not None and accepted_at is None:  # код после разблокировки не принимали: её окно могло ещё идти
            self.core.restore_unlock(last_unlock[0], last_unlock[1], now)
        self._restore_power(now)

    def _night_journal(self, since: datetime, after_id: int) -> tuple[int, int, datetime | None, tuple[datetime, str] | None]:
        """Из журнала после after_id: (разблокировок флешкой, попыток резервным кодом, время принятого кода без разблокировки, последняя разблокировка).
        Строка принятия кода считается попыткой, даже если её данные испорчены: важно её время. Разблокировка с испорченными данными
        или с неизвестным способом не учитывается."""
        flash = emergency = 0
        accepted_at = None
        last_unlock = None  # (начало, способ) последней разблокировки ночи: её окно могло ещё не кончиться
        for at, kind, payload in self.storage.events_since(NIGHT_CODE_KINDS, since, after_id, keep_damaged=("emergency_accepted",)):
            if kind == "emergency_accepted":
                emergency += 1
                accepted_at = at
                continue
            if not isinstance(payload, dict):  # испорченная разблокировка (null, список, суррогат): пропускаем, запуск не должен падать из-за неё
                continue
            method = payload.get("method")
            if method not in ("usb_code", "emergency"):  # неизвестный способ не открывает окно и не считается попыткой
                continue
            last_unlock = (at, method)
            if method == "usb_code":
                flash += 1
            elif accepted_at is None:  # принятого кода в журнале нет: это старая запись, считаем разблокировку
                emergency += 1
            accepted_at = None
        return flash, emergency, accepted_at, last_unlock

    def _db_call(self, fn, *args) -> bool:
        """Запись в журнал. Сбой SQLite не останавливает цикл: экран и перехват клавиш важнее записи. Сбой пишем в error.log с троттлингом."""
        try:
            fn(*args)
            return True
        except sqlite3.Error:
            self._record_error()
            return False

    def _write_journal(self, events: list[Event]) -> bool:
        """События журнала. Если база их не приняла (занята дольше таймаута), они ждут следующего шага и не теряются. True — записано всё."""
        for ev in events:
            if ev.kind == "power_failed":
                self._notice = _failure(ev.payload)
        self._unlogged = [*self._unlogged, *events][-JOURNAL_BACKLOG:]
        if not self._db_call(self.storage.log, self._unlogged):
            return False
        self._unlogged = []
        return True

    def shutdown(self) -> None:
        now = datetime.now()
        if self.core is not None:
            self._unflushed += self.core.take_active_s()
            self.storage.beat(now, "stopped", self.core.active_s, time.time(), winapi.tick_ms(), winapi.boot_marker())
        self.storage.add_active(now, self._unflushed)
        self.storage.log([Event("app_stop", now)])
        winapi.keep_awake(False)
        self.guard.stop()
        self.tray.stop()
        if self._audio is not None:
            self._audio.stop()

    # Цикл

    def _loop(self) -> None:
        try:
            self._step()
            self._failsafe.ok()
        except Exception:
            self._record_error()
            if self._failsafe.fail():
                self._trip_failsafe()
        finally:
            self.root.after(TICK_MS, self._loop)  # цикл не останавливается, даже если сбой нельзя записать в error.log

    def _trip_failsafe(self) -> None:
        """Десять сбоев подряд: блокировка снята, хук клавиатуры остановлен, в трее сообщение."""
        self.lock.hide()
        self.report.hide()
        self.warn.hide()  # окно «Скоро блокировка» тоже снимаем, иначе оно остаётся поверх аварийного режима
        if self.remind is not None:
            self.remind.hide()
        self.presence.stop()  # камера выключается вместе с блокировкой
        winapi.keep_awake(False)
        if self.guard.active:
            self.guard.stop()
        self.tray.set_title(self.cfg.texts["tray_failsafe"])
        try:
            self.storage.log([Event("failsafe", datetime.now(), {"reason": "10 сбоев подряд"})])
        except Exception:
            pass  # журнал тоже мог сломаться: причина уже записана в error.log

    def _step(self) -> None:
        self._follow_time_zone()
        now = datetime.now()
        self._reload_config(now)
        self._process_actions(now)
        ai_active, ai_names = self._poll_ai(now)
        idle_s = winapi.idle_seconds()
        gap = self._poll_gap()
        if gap > programs.STALE_S and self._audio is not None:
            self._audio.wait_fresh()  # после сна образец старый: без нового блокировка мигнула бы поверх программы из списка
        use, in_call, mic_busy = self._poll_use(idle_s)
        events = self.core.power_done(now) if self.core.power_running == "hibernate" and gap > HIBERNATE_GAP_S else []
        events += self.core.tick(
            now,
            idle_s,
            winapi.tick_ms(),
            time.time(),
            in_call=in_call,
            ai_active=ai_active,
            ai_names=ai_names,
            present=self.presence.present,
            program=use.program,
            reason=use.reason,
            use_known=use.known,
            mic_busy=mic_busy,
            day_s=self._day_active(now),
        )
        if self._keep_awake() is False and self.core.stay_awake:  # до сна: после конца режима Windows должна снова уметь уснуть
            events += self.core.power_failed(now, "awake", "error", winapi.last_error())
        self._report_missing_ack()
        if self.core.lock_visible or self.core.sit_lock:  # съёмные диски и файл ключа ищем только на экране, который открывает ключ
            self._update_flash(self._roots())
        else:
            self._flash_root = None
            self.flash_secret = None
        self._write_journal(events)  # раньше запись журнала стояла перед _sync_ui: сбой базы прятал блокировку
        if any(ev.kind == "clock_change" for ev in events):
            self._beat_at = 0.0  # перевод часов уже записан: heartbeat переписываем сразу, иначе перезапуск найдёт тот же сдвиг по старой строке
        self._sync_ui(now)
        self._persist(now)
        self._power(now)  # последним: компьютер усыпляем и выключаем, только если блокировка уже на экране, а журнал записан

    def _poll_gap(self) -> float:
        """Сколько секунд прошло с прошлого опроса, по тикам или по часам: что больше."""
        mark = (winapi.tick_ms() / 1000, time.time())
        last, self._poll_mark = self._poll_mark, mark
        return 0.0 if last is None else max(mark[0] - last[0], mark[1] - last[1])

    def _report_missing_ack(self) -> None:
        """Действие вписали в config.json без согласия с последствиями: вместо него обычный сон. Пишем об этом один раз за запуск."""
        s = self.core.s
        if self._ack_reported or s.night_action not in ACK_ACTIONS or s.night_action in s.night_action_ack:
            return
        self._ack_reported = True
        self._log_error_text(f"Ночное действие {s.night_action} не подтверждено (night_action_ack): вместо него обычный сон. Подтвердить можно в окне настроек.")

    # Ночное действие с компьютером

    def _power(self, now: datetime) -> None:
        """Сон, гибернация или выключение, если ядро их назначило и ночная блокировка правда на экране."""
        core = self.core
        if not (core.sleep_due or core.power_ready) or self.lock.mode != "night":
            return
        if core.take_sleep():
            if not self._sleep(now):
                self._write_journal(core.power_failed(now, "sleep", "error", self._sleep_code))
            return
        action = core.power_ready
        events = core.power_started(now)
        if not events:  # отменили после опроса
            return
        # Без записи на диске следующий запуск не узнал бы о попытке, и компьютер выключался бы снова и снова.
        if not self._write_journal(events) or not self.storage.durable:
            self._write_journal(core.power_failed(now, action, "journal"))
            return
        if action == "shutdown":  # другие программы спросят про несохранённую работу: им нужны экран и клавиатура
            self.lock.hide()
            self.guard.stop()
            self.root.update_idletasks()
        self._beat(now)
        code = self._call_power(action)
        if code:
            self._write_journal(core.power_failed(now, action, "error", code))

    def _call_power(self, action: str) -> int:
        """0 — Windows приняла команду, но это ещё не значит, что она выполнена."""
        try:
            return winapi.hibernate() if action == "hibernate" else winapi.shut_down()
        except Exception:
            self._record_error()
            return winapi.ERROR_GEN_FAILURE

    def cancel_power(self) -> None:
        """Кнопка «Отменить на эту ночь»."""
        self._write_journal(self.core.cancel_power(datetime.now()))

    def _start_zone(self) -> str:
        """Пояс, по которому пойдёт расписание. Журнал помнит пояс прошлого запуска. Если пояс сменили, пока программы не было:
        днём он вступает сразу; ночью — утром по прежнему поясу, а до того часы фиксируем на его смещении."""
        zone = winapi.time_zone()
        old = self.storage.last_zone()
        if not zone or not old or zone == old:
            return zone
        if not self.test:
            utc = _utc_now()
            offset = winapi.zone_offset_s(old, utc)
            if offset is not None and self._night_on(utc + timedelta(seconds=offset)) and self._api_matches_clock(zone):
                winapi.hold_time_zone(offset)
                return old
        self.storage.log([Event("timezone_changed", datetime.now(), {"from": old, "to": zone})])
        return zone

    def _night_on(self, clock: datetime) -> bool:
        """Ночь ли по этим часам. Настройки берём те, с которыми запустится ядро."""
        return self._core_for_start(clock, setup_open=False).in_night(clock)

    @staticmethod
    def _api_matches_clock(zone: str) -> bool:
        """Часы C уже на поясе Windows. Фиксируем, только если API даёт для него то же смещение с допуском в минуту: иначе API ненадёжен.
        UTC и местное время читаем подряд: между чтениями проходят доли секунды."""
        utc = _utc_now()
        clock = datetime.now()
        api = winapi.zone_offset_s(zone, utc)
        return api is not None and abs(api - (clock - utc).total_seconds()) <= 60

    def _follow_time_zone(self) -> None:
        """Python держит пояс, прочитанный при запуске. Пояс в Windows сменили: ночью перечитываем только утром по прежнему поясу,
        днём сразу. Так смена пояса не сдвигает и не снимает ночную блокировку."""
        zone = winapi.time_zone()
        if not zone:
            return
        if zone == self._zone:  # пояс вернули: фиксацию часов снимаем
            if winapi.held_time_zone() is not None:
                winapi.refresh_time_zone()
            return
        if not self._zone:  # прежний пояс не был прочитан: переходить не от чего
            self._zone = zone
            return
        if self.core.in_night(datetime.now()):  # часы пока ещё по прежнему поясу
            self._follow_held_offset()
            return
        winapi.refresh_time_zone()
        self.storage.log([Event("timezone_changed", datetime.now(), {"from": self._zone, "to": zone})])
        self._zone = zone
        self.core.zone_changed()

    def _follow_held_offset(self) -> None:
        """Пока часы зафиксированы на прежнем поясе, его переход на летнее время переносим в фиксацию."""
        held = winapi.held_time_zone()
        if held is None:
            return  # библиотека C сама применяет правила перехода прежнего пояса
        offset = winapi.zone_offset_s(self._zone, _utc_now())
        if offset is not None and offset != held:
            winapi.hold_time_zone(offset)

    def _keep_awake(self) -> bool:
        """В режиме «ИИ» и при «Не выключать» Windows сама не засыпает. Экран гасить можно: это не запрещено. False — Windows отказала."""
        return winapi.keep_awake(self.core.ai_mode or self.core.stay_awake) is not False

    def _sync_ui(self, now: datetime) -> None:
        core = self.core
        kind = "break" if core.break_visible else "night" if core.lock_visible else None
        if kind == "break":
            if self._lock_kind != "break":
                self._move = random.choice([n for n in range(1, MOVES + 1) if n != self._move])
            self.lock.show("break", self._break_view(now))
        elif kind == "night":
            self.lock.show("night", self._night_view(now))
        else:
            self.lock.hide()
        appeared = kind is not None and kind != self._lock_kind
        self._lock_kind = kind
        wanted = core.break_visible or core.lock_visible
        if wanted and not self.guard.active:  # перехват клавиш не зависит от окон статистики и предупреждения
            self.guard.start()
            if not self.guard.active and not self._guard_reported:  # хук не установлен: блокировка есть, клавиши не перехватываются. Пишем один раз
                self._guard_reported = True
                self._log_error_text("Хук клавиатуры не установлен (SetWindowsHookExW): блокировка показана без перехвата Win, Alt+Tab, Alt+F4.")
            elif self.guard.active:
                self._guard_reported = False
        elif not wanted and self.guard.active:
            self.guard.stop()
        if kind is not None:
            self._paint()
        if core.report_open:
            self._show_report(now)
        else:
            self.report.hide()
            self._report_data = None
        notice = False
        card = core.card if kind is None else ""  # все карточки в одном углу: на экране одна
        if (core.warning_visible or core.break_warning_visible) and card != "walk":
            card = ""
            self.warn.show(self._warning_view(now))
        elif self._notice is not None and kind is None and not card and not core.held_program and not core.power_running:
            notice = self._show_notice()
        else:
            self.warn.hide()
        self._notice_shown = notice
        self._show_reminder(now, card)
        self.tray.set_title(self._tray_title(now))
        self._sync_menu(now)
        if appeared:
            self._pause_media(now)  # блокировка уже на экране и с перехватом клавиш: теперь музыка и видео
        self._sync_presence(kind)
        self._sync_settings(kind, now)

    def _sync_menu(self, now: datetime) -> None:
        """Пункт «Перерыв сейчас» серый, когда перерыв не начать. Ошибка меню не должна снимать блокировки."""
        ready = self.core.can_break_now(now)
        if ready != self._break_ready:
            self._break_ready = ready
            try:
                self.tray.refresh_menu()
            except Exception:
                self._record_error()

    def _paint(self) -> None:
        """Фон под виджетами. Сначала на экране ровная блокировка, рисунок — после. Ошибка рисования её не снимает."""
        try:
            self.root.update_idletasks()
            self.lock.paint(self.cfg.settings.lock_background)  # из файла, а не из ядра: фон меняется сразу и виден в --test
        except Exception:
            self._record_error()

    def _show_notice(self) -> bool:
        """Окно об отказе ночного действия: без отсчёта, пока не закроют. Ошибка окна не копится в аварийный режим, как в _show_report."""
        t = self.cfg.texts
        try:
            self.warn.show({
                "title": t["power_notice_title"],
                "text": self._failure_text(self._notice),
                "countdown": "",
                "button": t["warn_button"],
            })
            return True
        except Exception:
            self._record_error()
            self._notice = None
            self.warn.hide()
            return False

    def _show_reminder(self, now: datetime, card: str) -> None:
        """Ошибка карточки не должна копиться в аварийный режим и снимать блокировки, как в _show_report."""
        if self.remind is None:
            return
        try:
            if card:
                self.remind.show(self._reminder_view(now, card))
            else:
                self.remind.hide()
        except Exception:
            self._record_error()
            self.remind.hide()

    def _show_report(self, now: datetime) -> None:
        """Ошибка статистики (например, испорченная строка журнала) не должна копиться в аварийный режим и снимать блокировку:
        пишем её в error.log, окно закрываем, отчёт считаем закрытым. Как в _sync_settings."""
        try:
            self.report.show(self._report_view(now))
        except Exception:
            self._record_error()
            self.report.hide()
            self.core.report_closed()

    def _sync_settings(self, kind: str | None, now: datetime) -> None:
        """Под блокировкой настроек нет. Ошибка окна настроек не должна копиться в аварийный режим и снимать блокировки:
        пишем её в error.log и закрываем окно."""
        try:
            if kind is not None:
                self.settings_ui.close()
            else:
                self.settings_ui.refresh(lambda: self._settings_status(now))
        except Exception:
            self._record_error()
            self.settings_ui.close()

    def _sync_presence(self, kind: str | None) -> None:
        """Камера только на экране перерыва. Включается после паузы медиа и гаснет, как только перерыв ушёл."""
        if kind == "break" and self.core.s.break_presence and not self._in_call:  # звонок под полной блокировкой: камера занята им
            self.presence.start()
        else:
            self.presence.stop()

    def _persist(self, now: datetime) -> None:
        mono = time.monotonic()
        self._unflushed += self.core.take_active_s()
        if mono >= self._flush_at:
            self._flush_at = mono + FLUSH_S
            if self._db_call(self.storage.add_active, now, self._unflushed):
                self._day_saved += self._unflushed  # если журнал сейчас не прочитается, считаем от этого
                self._day_stale = True
                self._unflushed = 0.0  # не записалось — останется до следующей удачной записи
        if self.core.heartbeat_state() != self._beat_state or mono >= self._beat_at:
            self._beat(now)

    def _beat(self, now: datetime) -> None:
        self._beat_state = self.core.heartbeat_state()
        self._beat_at = time.monotonic() + BEAT_S
        self._db_call(self.storage.beat, now, self._beat_state, self.core.active_s, time.time(), winapi.tick_ms(), winapi.boot_marker())

    # Действия пользователя (главный поток)

    def ai_request(self, on: bool) -> None:
        """Галочка «Сейчас в фоне работает ИИ» из окна отчёта."""
        self.core.set_ai_request(on, datetime.now())

    def save_note(self, text: str) -> None:
        """Поле отчёта «Что сделать завтра». Последняя запись главнее, пустая — запись стёрли."""
        if text != self._note:
            self._note = text
            self._write_journal([Event("evening_note", datetime.now(), {"text": text})])

    def water_drunk(self) -> None:
        self.storage.log(self.core.water_drunk(datetime.now()))

    def snooze(self) -> None:
        self.storage.log(self.core.snooze(datetime.now()))

    def emergency(self, typed: str) -> str:
        """Код с флешки или резервный. Пустая строка — код принят, иначе текст для поля ввода."""
        result = self.core.submit(datetime.now(), time.time(), typed, self.flash_secret)
        return self.cfg.texts[NIGHT_MESSAGES[result]] if result else ""

    def key_unlock(self) -> str:
        """Кнопка «Разблокировать флешкой». Ключ читаем с флешки заново: её могли вынуть после последнего опроса. '' — открыто."""
        root = self._flash_root
        secret = winapi.read_key(root) if root is not None else None
        if secret is None or not key_matches(secret, self.cfg.usb_key_sha256):
            self._flash_root = self.flash_secret = None  # флешки нет: следующий опрос ищет её заново
            return self.cfg.texts["key_click_missing"]
        result = self.core.key_unlock(datetime.now(), secret.strip())
        return self.cfg.texts[NIGHT_MESSAGES[result]] if result else ""

    def test_exit(self) -> None:
        self.storage.log(self.core.test_escape(datetime.now()))

    def _remind(self, act) -> None:
        """Кнопка напоминания. act — действие ядра. Карточку обновляем сразу, а не на следующем опросе."""
        self._write_journal(act(datetime.now()) or [])
        self.root.after(1, self._refresh_reminder)  # не из самой кнопки: её окно сейчас закроется

    def _refresh_reminder(self) -> None:
        if self._lock_kind is None and self.remind is not None and self.warn.win is None:
            self._show_reminder(datetime.now(), self.core.card)

    def report_closed(self) -> None:
        self.core.report_closed()

    def warning_closed(self) -> None:
        if self._notice_shown:
            self._notice, self._notice_shown = None, False
            self._write_journal([Event("power_notice_closed", datetime.now())])
            return
        self.core.dismiss_warning()

    def _process_actions(self, now: datetime) -> None:
        while True:
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                return
            if action == "stats":
                if not self.core.lock_visible:  # на экране ночной блокировки статистику из трея не открываем: окно легло бы поверх неё
                    self.core.open_report()
            elif action == "break":
                self._write_journal(self.core.break_now(now))
            elif action == "settings":
                self.open_settings()

    # Настройки

    def _core_for_start(self, now: datetime, setup_open: bool) -> Core:
        """Ядро при запуске. Действуют настройки, применённые до выключения, а не файл: файл мог быть сохранён ночью,
        и его изменения ждут утра. Срок отложенного изменения берём из журнала: перезапуск его не сдвигает."""
        night_skip = self._night_skip_state(now)
        if self.test or setup_open:
            return Core(self.settings, now, setup_open=setup_open, night_skip_until=night_skip)
        active, pending = self._journal_settings()
        if active is None and pending is None:  # журнал ещё не знает настроек (первый запуск или версия без журнала): действуют настройки файла
            # Файл не прочитан: self.settings тогда умолчания новой установки (30 минут). Действуют прежние 60 минут, как до их смены.
            base = config.existing_install_settings() if self._config_error is not None else self.settings
            core = Core(base, now, night_skip_until=night_skip)
            core.record_settings(now)
            return core
        # Снимка действующих настроек нет, а отложенное изменение есть: действуют прежние настройки (интервал 60 минут), отложенное ждёт своего срока
        core = Core(config.existing_install_settings() if active is None else active, now, night_skip_until=night_skip)
        if pending is not None:
            core.restore_pending(*pending)
        if self._config_error is None and (pending is None or pending[0] != self.settings):
            # Файл поменяли, пока программы не было: его набор ждёт утра. Если отложенное отменили, request_settings его погасит.
            # Файл не прочитан: self.settings тогда умолчания, а не решение пользователя, действующие из журнала остаются.
            core.request_settings(self.settings, now)
        core.apply_overdue(now)
        return core

    def _journal_settings(self) -> tuple[Settings | None, tuple[Settings, datetime] | None]:
        return self.journal_settings(self.storage, bool(self.cfg.usb_key_sha256))

    @staticmethod
    def journal_settings(storage, has_key: bool) -> tuple[Settings | None, tuple[Settings, datetime] | None]:
        """Последние применённые настройки и отложенное изменение из журнала. Старые записи без настроек и неверные значения не используем."""
        active = pending = None
        for _, kind, payload in storage.events_since(("settings_changed", "settings_pending"), datetime(2000, 1, 1)):
            if not isinstance(payload, dict):  # испорченная запись: пропускаем, запуск не должен падать из-за неё
                continue
            data = payload.get("settings")
            if kind == "settings_changed":  # применено: прежнее отложенное уже не актуально
                active, pending = Runtime._journal_value(data, has_key), None
            elif data is None:  # отложенное отменили
                pending = None
            else:
                pending = Runtime._journal_pending(data, payload.get("until"), has_key)
        return active, pending

    @staticmethod
    def active_settings(storage, file_settings: Settings, has_key: bool) -> Settings:
        """Настройки, которые действуют сейчас, как в _core_for_start: команда создания ключа смотрит на них, а не на файл.
        Журнала о настройках нет — действуют настройки файла. Есть только отложенное изменение — действуют прежние настройки (интервал 60 минут)."""
        applied, pending = Runtime.journal_settings(storage, has_key)
        if applied is None and pending is None:
            return file_settings
        return config.existing_install_settings() if applied is None else applied

    @staticmethod
    def _journal_pending(data, until, has_key: bool) -> tuple[Settings, datetime] | None:
        settings = Runtime._journal_value(data, has_key)
        try:
            when = datetime.fromisoformat(until)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is not None:  # срок с часовым поясом не сравнить с местным временем ядра
            return None
        return None if settings is None else (settings, when)

    @staticmethod
    def _journal_value(data, has_key: bool) -> Settings | None:
        try:
            return config.settings_from_payload(data, has_key)
        except (config.ConfigError, TypeError, ValueError):
            return None  # старая запись или неверные значения: журнал здесь не помогает

    def _setup_state(self) -> bool:
        """Первая настройка не сохранена: программа ждёт сохранения в окне настроек. Состояние берётся из журнала, поэтому перезапуск ничего не меняет."""
        if self.test:
            return False
        rows = self.storage.events_since(("first_run", "settings_saved"), datetime(2000, 1, 1), keep_damaged=("first_run", "settings_saved"))  # испорченная строка тоже событие: иначе установка снова ждёт настройку
        firsts = [when for when, kind, _ in rows if kind == "first_run"]
        if not firsts:
            return False
        return not any(kind == "settings_saved" and when > firsts[-1] for when, kind, _ in rows)

    def _night_skip_state(self, now: datetime) -> datetime | None:
        """Конец ночного пропуска после первого сохранения при установке с «утром». Берём из журнала, чтобы перезапуск ничего не менял.
        Решает последняя строка, которую журнал отдаёт как читаемую: строки с битым JSON или текстом времени events_since пропускает молча. Испорченные данные этой строки (не объект, нет срока, срок не читается, срок с часовым поясом) дают None: ночь блокируется как обычно, запуск не падает. Время, записанное не текстом (BLOB), events_since не отбирает: такие строки считает bad_time_rows, и при запуске о них пишется в error.log."""
        if self.test:
            return None
        rows = self.storage.events_since(("night_skip",), datetime(2000, 1, 1))
        if not rows:
            return None
        try:
            until = datetime.fromisoformat(rows[-1][2]["until"])
        except (KeyError, TypeError, ValueError):  # данные не объект, срока нет или срок не читается
            return None
        if until.tzinfo is not None:  # срок с часовым поясом пишет только ручная правка журнала: местное время с ним не сравнивают
            return None
        if until > now + timedelta(days=1):  # срок дальше чем на сутки вперёд не бывает: 2099 или 31.12.9999 отключили бы ночную блокировку
            return None
        return until if until > now else None

    def open_settings(self) -> None:
        if self.core.break_visible or self.core.lock_visible:
            return
        try:
            self.settings_ui.open()
        except Exception:
            self._record_error()
            self.settings_ui.close()

    def save_settings(self, edits: dict, language: str, replace_broken: bool) -> tuple[bool, str, bool]:
        """Кнопка «Сохранить»: (сохранено, сообщение, файл повреждён и ждёт согласия на замену).
        Расписание и лимиты, как и при правке файла руками, вступают в силу утром."""
        t = self.cfg.texts
        try:
            broken = None
            try:
                cfg = config.load(self.cfg_path) if self.cfg_path.exists() else copy.deepcopy(self.cfg)
            except ValueError as exc:
                if not replace_broken:
                    return False, t["settings_file_broken"].format(error=exc), True
                broken = exc
                cfg = copy.deepcopy(self.cfg)  # отпечаток ключа из последней рабочей версии
                cfg.settings = self._shown_settings()  # те же настройки, что показаны в окне: умолчания сбросили бы интервал
            cfg.settings = settings_form.apply_form(edits, cfg.settings, has_key=bool(cfg.usb_key_sha256))
            config.set_language(cfg, language)
            if broken is not None:
                shutil.copyfile(self.cfg_path, self.cfg_path.with_name(config.CONFIG_NAME + ".bak"))
            config.save(self.cfg_path, cfg)
        except settings_form.FormError as exc:
            params = {name: t[value] if name == "field" else value for name, value in exc.params.items()}
            return False, t[exc.key].format(**params), False
        except Exception as exc:  # файл занят, диск полон и подобное: говорим в окне и пишем в error.log
            self._record_error()
            return False, t["settings_save_failed"].format(error=exc), False
        now = datetime.now()
        self._reload_now(now)
        if self.core.setup_open:  # файл не перечитался (занят антивирусом и т. п.): первое сохранение всё равно запускает программу
            self.core.request_settings(cfg.settings, now)
        self.storage.log(self.core.take_events())  # night_skip и settings_changed пишем сразу, не дожидаясь опроса
        self.storage.log([Event("settings_saved", now, {"changed": sorted(edits), "language": language})])
        t = self.cfg.texts
        if self.core.pending_settings is not None:
            return True, t["settings_saved_later"].format(morning=self.core.s.morning_time), False
        return True, t["settings_saved"], False

    def make_key(self, drive: str) -> tuple[bool, str]:
        """Кнопка «Записать ключ на флешку». Можно ли сейчас, решают действующие настройки, а не отложенные до утра."""
        now = datetime.now()
        try:
            done, message = usbkey.create(drive, self.cfg_path, now, self.test, active=self.core.s, language=self.cfg.language)
        except Exception as exc:
            self._record_error()
            return False, self.cfg.texts["usb_write_failed"].format(error=exc)
        if done:
            self._reload_now(now)
            self._flash_root = self.flash_secret = None  # прежний секрет больше не подходит
            self.storage.log([Event("usb_key_created", now)])
        return done, message

    def _shown_settings(self) -> Settings:
        """Последние запрошенные настройки: отложенные, если есть, иначе действующие. Так же их пишет файл."""
        pending = self.core.pending_settings
        return pending if pending is not None else self.core.s

    def _settings_view(self) -> dict:
        """Окно настроек показывает то, что в файле: он может отличаться от действующего до утра."""
        try:
            cfg = config.load(self.cfg_path) if self.cfg_path.exists() else self.cfg
            broken = ""
            shown = cfg.settings
        except (OSError, ValueError) as exc:
            cfg, broken = self.cfg, str(exc)
            shown = self._shown_settings()  # файл не читается: показываем не умолчания, иначе «Заменить файл» сбросит интервал
        t = cfg.texts
        return {
            "texts": t,
            "language": cfg.language,
            "values": settings_form.form_values(shown),
            "defaults": settings_form.form_values(Settings()),
            "broken": t["settings_file_broken"].format(error=broken) if broken else "",
            "banner": self._banner(),
            "status": self._settings_status(datetime.now()),
        }

    def _apply_note(self, s: Settings) -> str:
        t = self.cfg.texts
        if self.core.setup_open:
            return t["settings_apply_note_setup"]
        if s.apply_changes_now:
            return t["settings_apply_note_now"].format(report=s.report_time, morning=s.morning_time)
        return t["settings_apply_note"].format(report=s.report_time, morning=s.morning_time)

    def _settings_status(self, now: datetime) -> dict:
        t = self.cfg.texts
        s = self.core.s
        drives = []
        for root in sorted(self._roots()):
            label = winapi.volume_label(root)
            if label is not None:  # None — картридер без карты
                name = root.rstrip("\\")
                drives.append((root, f"{name}  {label}".rstrip()))
        blocked = "" if usb_key_allowed(now, s) else t["usb_night"].format(report=s.report_time, morning=s.morning_time)
        return {
            "drives": drives,
            "key_present": bool(self.cfg.usb_key_sha256),
            "key_blocked": blocked,
            "clock": t["settings_clock"].format(now=now.strftime("%H:%M"), offset=_utc_offset(now)),
            "note": self._apply_note(s),
            "hibernate": winapi.hibernate_allowed(),
        }

    def _running_programs(self) -> list[str]:
        """Запущенные программы для списка в настройках. Не прочитались — остаётся поле для имени."""
        try:
            return programs.running()
        except Exception:
            self._record_error()
            return []

    def _find_program(self, name: str) -> str | None:
        """Имя программы, если она есть на компьютере, иначе пусто. None — проверить не удалось: тогда верим вписанному."""
        try:
            from . import icons

            return icons.find(name)
        except Exception:
            self._record_error()
            return None

    def _program_icons(self, names: list[str], px: int) -> dict[str, Image.Image]:
        """Значки программ для списка в настройках. Не прочитались — остаются имена."""
        try:
            from . import icons  # не вверху, как и фон: сбой Pillow не должен мешать запуску

            return icons.load(names, px)
        except Exception:
            self._record_error()
            return {}

    def _preview(self, name: str, width: int, height: int) -> Image.Image | None:
        """Фон для окна настроек, как на перерыве: ночью он почти чёрный, в уменьшенном виде не разобрать."""
        try:
            from . import backdrop  # не вверху: сбой Pillow не должен мешать запуску

            return backdrop.render(name, "break", width, height, PREVIEW_SCALE, PREVIEW_ZONE)
        except Exception:
            self._record_error()
            return None

    # День: активное время, предел и вчерашняя запись

    def _day_active(self, now: datetime) -> float:
        """Активные секунды за сегодня. Берём из журнала: перезапуск, перевод часов и смена утра в настройках счёта не портят."""
        day = report.day_of(now, self.core.s)
        try:
            if day != self._day_mark:
                self._start_day(now, day)
            if self._day_stale:
                self._day_saved = report.active_s(self.storage, day, self.core.s)
                self._day_stale = False
        except Exception:  # журнал не прочитан: предел и запись подождут, блокировка важнее
            self._record_error()
        return self._day_saved + self._unflushed

    def _start_day(self, now: datetime, day: date) -> None:
        """Новый день или запуск: что записали вчера и сколько раз сегодня уже говорили о пределе."""
        self._day_saved, self._day_stale = 0.0, True
        start, _ = report.bounds(day, self.core.s)
        level, note, written, skipped = 0, "", None, None
        for at, kind, data in self.storage.events_since(("day_limit", "evening_note", "note_read", "sit_skip"), now - timedelta(days=NOTE_DAYS)):
            data = data if isinstance(data, dict) else {}
            if kind == "sit_skip":
                skipped = at
            elif kind == "day_limit":
                if at >= start and type(data.get("level")) is int:
                    level = max(level, data["level"])
            elif kind == "evening_note":
                text = data.get("text")
                note, written = text[:NOTE_MAX] if isinstance(text, str) else "", report.day_of(at, self.core.s)
            elif written is not None and written < day:
                note = ""
        today = written == day
        self._note = note if today else ""
        self.core.note = "" if today else note
        self.core.restore_limit(level)
        if skipped is not None:
            self.core.restore_sit_skip(skipped)
        self._day_mark = day

    # Программы, звонок и микрофон

    def _poll_use(self, idle_s: float) -> tuple[programs.Use, bool, bool]:
        """(программа из списка, которая сейчас используется; идёт ли звонок; занят ли микрофон).
        Список берём действующий, а не из файла: добавленная ночью программа блокировку до утра не снимает."""
        core = self.core
        s = core.s
        mono = time.monotonic()
        sample = self._audio_sample()
        locked = core.lock_visible or core.break_visible
        front = ""
        if s.allowed_programs and not locked and idle_s < s.active_gap_s:
            try:
                front = programs.front_name()
            except Exception:
                self._record_error()
        if self._use_watch is None:
            self._use_watch = programs.UseWatch()
        use = self._use_watch.observe(mono, s.allowed_programs, sample, front, idle_s, s.active_gap_s, locked)
        capture = sample.capture if sample is not None else frozenset()
        callers = sorted(name for name in capture if not any(app in name.lower() for app in winapi.CALL_IGNORED_APPS))
        # Своя камера на экране перерыва — не звонок: иначе перерыв сам себя спрячет. Поэтому при работающей камере звонок ищем только по микрофону.
        if callers or winapi.call_in_progress(webcam=not self.presence.active):
            self._call_until = mono + CALL_HOLD_S
            self._caller = next((name for name in callers if name != programs.UNKNOWN_NAME), "")
        self._in_call, self._mic_busy, self._use_known = mono < self._call_until, bool(capture), use.known
        return use, self._in_call, self._mic_busy

    def _audio_sample(self) -> programs.AudioSample | None:
        if self._audio is None:
            return None
        sample, error = self._audio.latest(), self._audio.error
        if error:
            self._log_repeated(f"Звук не прочитан: {error}")
        elif sample is None:  # ошибки нет, а образца нет: вызов Windows завис
            self._log_repeated("Звук не прочитан: Windows не отвечает дольше 5 с")
        return sample

    # Процессы ИИ

    def _poll_ai(self, now: datetime) -> tuple[bool, tuple[str, ...]]:
        """Процессы ИИ раз в ai_poll_s, только ночью и только если режим включён. Ошибка чтения — ИИ не виден:
        блокировку она не снимает, а режим «ИИ» не включается. Уже идущий режим она не кончает: иначе сон оборвал бы работу ИИ,
        а предел ставит ai_cap_time. Ошибку пишем в error.log не чаще раза в минуту."""
        s = self.core.s
        if not s.ai_mode_enabled or not self.core.in_night(now):
            return False, ()
        mono = time.monotonic()
        if mono < self._ai_next:
            return self._ai_last
        self._ai_next = mono + s.ai_poll_s
        try:
            if self._ai_watch is None or (self._ai_watch.cpu_pct, self._ai_watch.io_bytes) != (s.ai_cpu_pct, s.ai_io_kb * 1024):
                self._ai_watch = ai_watch.AiWatch(s.ai_cpu_pct, s.ai_io_kb)
            state = self._ai_watch.observe(ai_watch.Snapshot(mono, tuple(winapi.ai_process_trees(s.ai_processes))))
            self._ai_last = (state.active, state.names)
        except Exception:
            self._ai_last = (True, self._ai_last[1]) if self.core.ai_mode else (False, ())
            self._record_error()
        return self._ai_last

    # Устройства и файлы

    def _roots(self) -> set[str]:
        return winapi.removable_roots([self.test_key_dir] if self.test_key_dir else [])

    def _update_flash(self, roots: set[str]) -> None:
        """Секрет есть, пока флешка с ключом в порту: из него считается код на экране."""
        if self._flash_root is not None and self._flash_root not in roots:
            self._flash_root = None
            self.flash_secret = None
        if self.flash_secret is None:
            for root in sorted(roots):
                text = winapi.read_key(root)
                if text is not None and key_matches(text, self.cfg.usb_key_sha256):
                    self._flash_root = root
                    self.flash_secret = text.strip()
                    return

    def _pause_media(self, now: datetime) -> None:
        """Музыку и видео на паузу. Во время звонка не трогаем: пауза сорвёт встречу."""
        self.root.update_idletasks()  # окно блокировки сначала нарисуется, потом PowerShell (около 2 с)
        if self._in_call:  # тот же ответ, что получило ядро в этом опросе
            self.storage.log([Event("media_skipped", now, {"reason": "call"})])
            return
        self.storage.log([Event("media_pause", now, {"paused": winapi.pause_media()})])

    def _sleep(self, now: datetime) -> bool:
        """False — обычный сон у компьютера есть, но Windows отказала. Когда его нет, погашенный экран — не отказ."""
        ok = winapi.suspend()
        method = "suspend"
        refused = False
        if not ok:
            self._sleep_code = winapi.last_error()  # сразу: следующий вызов Windows код сотрёт
            refused = winapi.sleep_supported()
            winapi.monitor_off(self.root.winfo_id())
            method = "monitor_off"
        self._write_journal([Event("sleep", now, {"method": method, "ok": ok})])
        return not refused

    def _mtime(self) -> int:
        try:
            return self.cfg_path.stat().st_mtime_ns
        except OSError:
            return 0

    def _reload_now(self, now: datetime) -> None:
        """После сохранения из окна настроек не ждём очередной проверки файла."""
        self._cfg_mtime = None
        self._cfg_checked = 0.0
        self._reload_config(now)

    def _reload_config(self, now: datetime) -> None:
        mono = time.monotonic()
        if mono < self._cfg_checked:
            return
        self._cfg_checked = mono + CONFIG_CHECK_S
        mtime = self._mtime()
        if mtime == self._cfg_mtime:
            return
        try:
            fresh = config.load(self.cfg_path)
        except OSError as exc:  # файл занят, например антивирусом: на следующей проверке прочитаем снова
            write, _ = self._throttle.should_write(f"config.json: {exc}", mono)
            if write:
                self._log_error_text(f"config.json: {exc}")
            return
        except ValueError as exc:  # неверные значения или битый JSON: остаёмся на прежних настройках
            self._cfg_mtime = mtime
            self.storage.log([Event("config_invalid", now, {"reason": str(exc)})])
            self._log_error_text(f"config.json: {exc}")
            return
        self._cfg_mtime = mtime
        texts_changed = fresh.texts != self.cfg.texts
        self.cfg = fresh
        if texts_changed:  # язык или свои тексты: меню трея и открытые окна строим заново
            self.tray.refresh_menu()
            self.report.hide()
            self.warn.hide()
        if not self.test and not self.core.setup_open:  # первую настройку закрывает только «Сохранить», а не перечитанный файл (ключ на флешке)
            self.core.request_settings(fresh.settings, now)

    def _record_error(self) -> None:
        self._log_repeated(traceback.format_exc())

    def _log_repeated(self, text: str) -> None:
        """Одинаковый текст — не чаще раза в минуту."""
        write, repeats = self._throttle.should_write(text, time.monotonic())
        if write:
            suffix = f"\n(повторов за минуту: {repeats})" if repeats else ""
            self._log_error_text(text + suffix)

    def _log_error_text(self, text: str) -> None:
        append_error_log(self.data, text)

    # Тексты для окон

    def _banner(self) -> str:
        return self.cfg.texts["test_banner"] if self.test else ""

    def _break_view(self, now: datetime) -> dict:
        t = self.cfg.texts
        core = self.core
        left = core.break_wait_left(now)
        if left <= 0:
            countdown = ""
        elif self.presence.present:
            countdown = t["break_wait_present"].format(sec=math.ceil(left))
        else:
            countdown = t["break_wait_manual" if core.manual_break or core.sit_lock else "break_wait"].format(sec=math.ceil(left))
        snooze = t["break_snooze"].format(minutes=_num(core.s.snooze_min)) if core.snooze_available(now) else ""
        if core.manual_break:
            snooze = t["break_cancel"]
        extra = {}
        if core.sit_lock:
            extra = self._sit_view(now)
            snooze = t["sit_skip"] if core.sit_skip_available(now) else ""
        return {
            "title": t["break_title"],
            "move": t[f"move_{self._move}"] if self.cfg.settings.break_move and self._move else "",
            "countdown": countdown,
            "water_enabled": left <= 0,
            "water_text": t["break_drunk"],
            "snooze": snooze,
            "banner": self._banner(),
            **extra,
        }

    def _sit_view(self, now: datetime) -> dict:
        """Полная блокировка: чем экран отличается от обычного перерыва."""
        t = self.cfg.texts
        core = self.core
        view = {"water_text": "", "title": t["sit_title"].format(hours=self._sit_hours()), "move": t["sit_text"].format(minutes=self._break_minutes())}
        if core.sit_skip_available(now):
            view["note"] = t["sit_skip_note"].format(minutes=_minutes(t, SIT_BACK_S / 60))
        elif core.sit_code_available(now):
            period = core.s.emergency_code_period_min * 60
            view |= {
                "note": t["sit_code_note"],
                "code": core.emergency_code,
                "code_timer": t["night_code_timer"].format(left=_mmss(period - time.time() % period)),
                "hint": t["night_code_hint"],
                "check": t["night_code_button"],
                "key": t["night_key_button"] if core.s.usb_one_click and self.flash_secret is not None else "",
            }
        return view

    def _sit_hours(self) -> str:
        """Сколько часов без перерыва, до десятых вниз: «4», «4.5»."""
        return _num(int(self.core.stretch_s // 360) / 10)

    def _night_view(self, now: datetime) -> dict:
        t = self.cfg.texts
        core = self.core
        wall = time.time()
        morning = core.night(now).morning.strftime("%H:%M")
        title = t["ai_dark"].format(morning=morning) if core.ai_mode else t["night_title"].format(morning=morning)
        # Код, разблокировки по которому на эту ночь кончились, не показываем: набирать его бесполезно.
        flash_label, flash_code, flash_timer = t["flash_missing"], "", ""
        if core.s.flash_unlocks_per_night == 0:
            flash_label = t["night_usb_off"]
        elif core.flash_spent:
            flash_label = t["night_limit_usb"]
        elif self.flash_secret is not None:
            period = core.s.flash_code_period_min * 60
            flash_label = t["flash_label"]
            flash_code = make_flash_code(self.flash_secret, flash_window(wall, period), core.s.flash_code_len)
            flash_timer = t["flash_timer"].format(left=_mmss(period - wall % period))
        key_button = t["night_key_button"] if core.s.usb_one_click and self.flash_secret is not None and not core.flash_spent else ""
        code_label, code, code_timer = t["night_limit_emergency"], "", ""
        if core.s.emergency_unlocks_per_night == 0:
            code_label = t["night_emergency_off"]
        elif not core.emergency_spent:
            period = core.s.emergency_code_period_min * 60
            code_label = t["night_code_label"]
            code = core.emergency_code
            code_timer = t["night_code_timer"].format(left=_mmss(period - wall % period))
        if core.flash_spent and core.emergency_spent:
            flash_label, code_label = "", t["night_no_unlocks"]
        wait = ""
        if core.wait_until is not None:
            wait = t["night_wait"].format(left=_mmss((core.wait_until - now).total_seconds()))
        power, power_button = self._power_line(now)
        return {
            "title": title,
            "ai_view": core.ai_mode,
            "now": t["night_now"].format(now=now.strftime("%H:%M:%S")),
            "power": power,
            "power_button": power_button,
            "flash_label": flash_label,
            "flash_code": flash_code,
            "flash_timer": flash_timer,
            "key_button": key_button,
            "code_label": code_label,
            "code": code,
            "code_timer": code_timer,
            "hint": t["night_code_hint"],
            "button": t["night_code_button"],
            "wait": wait,
            "banner": self._banner(),
        }

    def _power_line(self, now: datetime) -> tuple[str, str]:
        """Строка о ночном действии и подпись кнопки отмены. Пусто — не показывать."""
        t = self.cfg.texts
        core = self.core
        if core.ai_mode or core.s.test_mode:
            return "", ""
        left = core.power_left(now)
        button = "" if left is None else t["power_cancel_button"]
        if core.power_error is not None:
            return self._failure_text(core.power_error), button
        if core.power_cancelled:
            return t["power_cancelled"], ""
        if left is None or core.wait_until is not None:  # код принят: до разблокировки действия не будет, а кнопка читалась бы как отмена разблокировки
            return "", ""
        once = core.night_action in ONCE_ACTIONS
        if once and (self._in_call or self._mic_busy):
            return t["power_wait_call"], button
        if not self._use_known and (once or core.s.allowed_programs):
            return t["power_wait_unknown"], button
        return t[POWER_LEFT[core.night_action]].format(left=_mmss(left)), button

    def _failure_text(self, failure: tuple[str, str, int]) -> str:
        t = self.cfg.texts
        action, reason, code = failure
        why = t[POWER_REASONS[reason]]
        if reason == "error":  # остальные причины без подстановок: скобка в своём тексте не должна уронить экран
            why = why.format(code=code)
        return t[POWER_FAILED[action]].format(reason=why)

    def _warning_view(self, now: datetime) -> dict:
        t = self.cfg.texts
        if self.core.break_warning_visible and not self.core.warning_visible:  # перед перерывом: отсчёт до него
            left = self.core.break_in_s
            return {
                "title": t["break_warn_title"],
                "text": t["break_warn_text"].format(minutes=self._break_minutes()),
                "countdown": _mmss(left),
                "button": t["warn_button"],
            }
        held = self.core.held_program
        opened = self.core.unlock_until is not None and now < self.core.unlock_until
        return {
            "title": t["warn_title"],
            "text": t["program_warn_text"].format(name=held) if held and not opened else t["warn_text"],
            "countdown": _mmss(self.core.lock_returns_in(now)),
            "button": t["warn_button"],
        }

    def _brand(self) -> str:
        return self.cfg.texts["app_name"]

    def _break_minutes(self) -> str:
        """Длина перерыва словами: «5 минут»."""
        seconds = self.core.s.break_min_lock_s
        return _minutes(self.cfg.texts, max(1, round(seconds / 60)))

    def _reminder_view(self, now: datetime, card: str) -> dict:
        t = self.cfg.texts
        core = self.core
        name = core.held_program
        name = name[:-4] if name.lower().endswith(".exe") else name
        why = t["remind_program"].format(name=name) if name else t["remind_call"]
        minutes = self._break_minutes()
        stretch = max(1, int(core.stretch_s // 60))
        go = (t["remind_go"], lambda: self._remind(core.remind_go))
        view = {"id": card, "strip": card == "strip", "big": "", "lines": [], "note": "", "buttons": []}
        if card == "due":
            later = (t["remind_later"].format(minutes=_minutes(t, core.s.snooze_min)), lambda: self._remind(core.remind_later))
            view |= {
                "title": t["remind_title"].format(minutes=minutes),
                "lines": [t["remind_move"], t["remind_water"]],
                "note": why,
                "buttons": [go, later],
            }
        elif card == "again":
            view |= {
                "title": t["remind_again_title"].format(minutes=_minutes(t, stretch)),
                "lines": [t["remind_again_text"].format(minutes=minutes), t["remind_water"]],
                "note": f"{t['remind_used']} {why}",
                "buttons": [go, (t["remind_fold"], lambda: self._remind(lambda _now: core.remind_fold()))],
            }
        elif card == "sit":
            view |= {
                "title": t["sit_card_title"],
                "big": _mmss(core.sit_card_left or 0),
                "lines": [t["sit_card_text"].format(hours=self._sit_hours(), minutes=minutes)],
                "note": t["sit_card_note"],
                "buttons": [go, (t["remind_fold"], lambda: self._remind(lambda _now: core.remind_fold()))],
            }
        elif card == "strip":
            left = core.sit_card_left
            view |= {"title": t["remind_strip"].format(min=stretch) if left is None else t["sit_strip"].format(left=_mmss(left)), "buttons": [go]}
        elif card == "walk":
            view |= {
                "title": t["remind_walk_title"],
                "big": _mmss(core.walk_left),
                "lines": [t["remind_walk_text"]],
                "note": t["remind_walk_note"],
            }
        elif card == "night":
            view |= {
                "title": t["remind_night_title"],
                "lines": [t["remind_night_text"].format(now=now.strftime("%H:%M"))],
                "note": why,
                "buttons": [(t["warn_button"], lambda: self._remind(core.remind_ok))],
            }
        elif card == "note":
            view |= {
                "title": t["note_title"],
                "lines": [core.note],
                "note": t["note_from"],
                "buttons": [(t["warn_button"], lambda: self._remind(core.remind_ok))],
            }
        elif card == "limit":
            limit = core.s.day_limit_h
            shorter = core.shorter_interval_min
            view |= {
                "title": t["limit_title"].format(hours=_num(limit + max(core.limit_level, 1) - 1)),
                "lines": [t["limit_text"].format(limit=_num(limit))],
                "note": t["limit_breaks"].format(minutes=_minutes(t, shorter)) if shorter < core.s.break_interval_min else "",
                "buttons": [(t["warn_button"], lambda: self._remind(core.remind_ok))],
            }
        else:  # done и water
            view |= {
                "title": t["remind_done_title"] if card == "done" else t["remind_water_title"],
                "lines": [t["remind_water_ask"]],
                "buttons": [
                    (t["remind_water_yes"], lambda: self._remind(lambda at: core.remind_water(at, True))),
                    (t["remind_water_no"], lambda: self._remind(lambda at: core.remind_water(at, False))),
                ],
            }
        return view

    def _report_view(self, now: datetime) -> dict:
        t = self.cfg.texts
        core = self.core
        day = report.day_of(now, core.s)
        night_day = day if now >= report.bounds(day, core.s)[1] else day - timedelta(days=1)  # ночь, которая идёт, или прошлая
        if self._report_data is None or self._report_day != (day, night_day):
            self._report_day = day, night_day
            self._report_data = (
                report.summary(self.storage, day, core.s),
                report.week(self.storage, day, core.s),
                report.night(self.storage, night_day, core.s),
            )
        summary, week, past = self._report_data
        warning = countdown = ""
        if core.in_night(now):
            night = core.night(now)
            warning = " ".join((t["report_warning"].format(night=night.lock.strftime("%H:%M")), t["reboot_note"]))
            left = (night.lock - now).total_seconds()
            if left > 0:
                countdown = t["report_left"].format(left=_mmss(left))
        return {
            "brand": t["app_name"],
            "title": t["report_title"],
            "date": f"{t['report_day']}: {day.strftime(t['date_format'])}",
            "warning": warning,
            "lines": [
                t["stat_active"].format(hours=summary.active_h),
                t["stat_water"].format(n=summary.water),
                t["stat_snoozed"].format(n=summary.snoozed),
                *([t["stat_reminders"].format(n=summary.reminders, done=summary.walks)] if summary.reminders else []),
                *([t["stat_sit"].format(n=summary.sit)] if summary.sit else []),
                t["stat_longest"].format(minutes=summary.longest_min),
                *self._lock_lines(summary),
            ],
            **self._night_block(past),
            "note": {"label": t["note_label"], "text": self._note} if core.in_night(now) else None,
            "week_title": t["stat_week"],
            "week": [(d.strftime(t["week_date_format"]), hours) for d, hours in week],
            "hours": t["hours"],
            "countdown": countdown,
            "ai": self._ai_view(now) if core.s.ai_mode_enabled else None,
            "button": t["report_ok"],
        }

    def _lock_lines(self, part: report.Summary | report.NightSummary) -> list[str]:
        """Разблокировки, обходы и перезагрузки: только то, что было."""
        t = self.cfg.texts
        return [t[f"stat_{name}"].format(n=getattr(part, name)) for name in ("emergency", "usb", "bypass", "restart") if getattr(part, name)]

    def _night_block(self, past: report.NightSummary | None) -> dict:
        t = self.cfg.texts
        if past is None:
            return {"night_title": "", "night": []}
        start, end = (d.strftime(t["week_date_format"]) for d in (past.day, past.day + timedelta(days=1)))
        lines = self._lock_lines(past) or [t["stat_night_clean"]]
        if past.ai_min:
            lines.append(t["stat_ai"].format(n=past.ai_min))
        return {"night_title": t["stat_night"].format(start=start, end=end), "night": lines}

    def _ai_view(self, now: datetime) -> dict:
        t = self.cfg.texts
        if not self.core.in_night(now):
            # Днём ИИ не ищем: не показываем ни старое ночное значение, ни «не обнаружен», а говорим, когда проверка идёт.
            return {
                "checkbox": t["ai_checkbox"],
                "checked": self.core.ai_request,
                "enabled": False,
                "note": t["ai_by_night"],
            }
        active, names = self._ai_last
        note = t["ai_detected"].format(names=ai_watch.ai_titles(names, t["ai_console_agent"])) if active else t["ai_not_detected"]
        return {
            "checkbox": t["ai_checkbox"],
            "checked": self.core.ai_request,
            "enabled": active,
            "note": note,
        }

    def _tray_title(self, now: datetime) -> str:
        t = self.cfg.texts
        if self.core.held_program:
            return t["tray_waiting"].format(name=self.core.held_program)
        minutes = self.core.minutes_to_break(now)
        if minutes is None:
            return t["tray_night"].format(morning=self.core.night(now).morning.strftime("%H:%M"))
        if minutes <= 0 and self._in_call and not self.core.break_visible:  # иначе не понять, почему перерыва нет
            return t["tray_waiting"].format(name=self._caller) if self._caller else t["tray_call"]
        return t["tray_break"].format(min=math.ceil(minutes))
