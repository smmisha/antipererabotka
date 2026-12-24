"""Поля окна настроек без Tk: какие показывать и как строки из них превращаются в Settings."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from . import config
from .config import Settings


@dataclass(frozen=True)
class Field:
    name: str  # имя поля формы; почти всегда совпадает с полем Settings
    label: str  # ключ подписи в текстах
    kind: str  # number, int, time, bool, choice (одно из options), programs (имена через "\n") или ack (действия через пробел)
    lo: float = 0
    hi: float = 0
    options: tuple[tuple[str, str], ...] = ()  # значение и ключ его подписи


def _ranged(name: str, label: str) -> Field:
    """Пределы те же, что в config.json."""
    kind, (lo, hi) = ("int", config.INT_RANGES[name]) if name in config.INT_RANGES else ("number", config.RANGES[name])
    return Field(name, label, kind, lo, hi)


def _break_length() -> Field:
    lo, hi = config.RANGES["break_min_lock_s"]
    return Field("break_length_min", "settings_break_length", "number", lo // 60, hi // 60)


NIGHT_ACTION_TEXTS = {
    "sleep": "power_sleep",
    "hibernate": "power_hibernate",
    "shutdown": "power_shutdown",
    "awake": "power_awake",
}
BACKGROUND_TEXTS = {
    "plain": "background_plain",
    "ridge": "background_ridge",
    "lake": "background_lake",
    "yard": "background_yard",
    "herbs": "background_herbs",
}
# С этими именами блокировка ждала бы почти всегда: они открыты постоянно, или под ними работают чужие окна и сама Антипереработка.
REFUSED_PROGRAMS = frozenset({
    "explorer.exe", "applicationframehost.exe", "msedgewebview2.exe", f"{config.APP_DIR}.exe", "python.exe", "pythonw.exe",
})

_BREAK = (
    (
        "settings_section_break",
        (
            _ranged("break_interval_min", "settings_break_interval"),
            _break_length(),  # в файле break_min_lock_s, в секундах
            _ranged("snooze_min", "settings_snooze"),
            _ranged("day_limit_h", "settings_day_limit"),
            _ranged("sit_limit_h", "settings_sit_limit"),
            Field("break_presence", "settings_presence", "bool"),
            Field("break_move", "settings_move", "bool"),
        ),
    ),
)
_NIGHT = (
    (
        "settings_section_night",
        (
            Field("night_time", "settings_night_time", "time"),
            Field("morning_time", "settings_morning_time", "time"),
            Field("report_before_min", "settings_report_before", "int", 1, 240),  # в файле report_time
            Field("ai_mode_enabled", "settings_ai_mode", "bool"),
        ),
    ),
    (
        "settings_section_power",
        (
            Field("night_action", "settings_section_power", "choice", options=tuple(NIGHT_ACTION_TEXTS.items())),
            Field("night_action_ack", "power_ack", "ack"),
            _ranged("sleep_after_min", "settings_sleep_after"),
        ),
    ),
)
_UNLOCK = (
    (
        "settings_section_unlock",
        (
            _ranged("emergency_unlocks_per_night", "settings_emergency_per_night"),
            _ranged("emergency_wait_min", "settings_emergency_wait"),
            _ranged("unlock_min", "settings_unlock_min"),
            _ranged("flash_unlocks_per_night", "settings_flash_per_night"),
            _ranged("usb_unlock_min", "settings_usb_unlock_min"),
            Field("usb_one_click", "settings_usb_one_click", "bool"),
        ),
    ),
)
_PROGRAMS = (("settings_section_programs", (Field("allowed_programs", "settings_section_programs", "programs"),)),)
_GENERAL = (
    (
        "settings_section_general",
        (
            Field("lock_background", "settings_background", "choice", options=tuple(BACKGROUND_TEXTS.items())),
            Field("apply_changes_now", "settings_apply_now", "bool"),
        ),
    ),
)
# Вкладка: ключ названия и её разделы. Язык, ключ на флешке и часы — не поля Settings, их окно добавляет само.
TABS: tuple[tuple[str, tuple[tuple[str, tuple[Field, ...]], ...]], ...] = (
    ("settings_tab_break", _BREAK),
    ("settings_tab_night", _NIGHT),
    ("settings_tab_unlock", _UNLOCK),
    ("settings_tab_programs", _PROGRAMS),
    ("settings_tab_general", _GENERAL),
)
SECTIONS = tuple(section for _, sections in TABS for section in sections)
FIELDS = {field.name: field for _, fields in SECTIONS for field in fields}
NIGHT_FIELDS = {"night_time", "morning_time", "report_before_min"}


class FormError(ValueError):
    """Неверное значение в окне настроек. key — ключ текста, params["field"] — ключ подписи поля."""

    def __init__(self, key: str, **params) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def form_values(s: Settings) -> dict:
    """Что показать в полях: строки, для галочек True или False."""
    values = {}
    for field in FIELDS.values():
        if field.name == "break_length_min":
            value = s.break_min_lock_s / 60
        elif field.name == "report_before_min":
            value = (config._minutes(s.night_time) - config._minutes(s.report_time)) % 1440
        else:
            value = getattr(s, field.name)
        if field.kind in ("number", "int"):
            value = str(int(value)) if float(value).is_integer() else str(round(value, 2))
        elif field.kind == "programs":
            value = "\n".join(value)
        elif field.kind == "ack":
            value = " ".join(value)
        values[field.name] = value
    return values


def apply_form(edits: dict, current: Settings, has_key: bool = False) -> Settings:
    """Только изменённые поля поверх current: остальное остаётся точным значением из файла. Неверное значение — FormError.
    has_key — создан ли ключ на флешке: без него экстренные коды отключить нельзя (ночью не будет выхода)."""
    parsed = {name: _parse(FIELDS[name], value) for name, value in edits.items()}
    if "break_length_min" in parsed:
        parsed["break_min_lock_s"] = round(parsed.pop("break_length_min") * 60)
    if NIGHT_FIELDS & parsed.keys():
        parsed.update(_night_schedule(current, parsed))
        parsed.pop("report_before_min", None)
    action = parsed.get("night_action", "sleep")
    if action in config.ACK_ACTIONS and action not in parsed.get("night_action_ack", current.night_action_ack):
        raise FormError("settings_error_ack", field=FIELDS["night_action"].label)
    try:
        new = config.validate(replace(current, **parsed))
    except config.ConfigError as exc:  # сами поля уже проверены: остаётся только порядок времени
        raise FormError("settings_error_order") from exc
    if not config.night_exit(new, has_key):
        raise FormError("settings_error_no_exit")
    if new.usb_one_click and not (has_key and new.flash_unlocks_per_night >= 1):  # без ключа и без разблокировок флешкой кнопка ничего не откроет
        raise FormError("settings_error_one_click")
    return new


def _parse(field: Field, value):
    if field.kind == "bool":
        return bool(value)
    text = value.strip()
    if field.kind == "time":
        match = re.fullmatch(r"(\d{1,2})[:.](\d{2})", text)
        if not match or int(match[1]) > 23 or int(match[2]) > 59:
            raise FormError("settings_error_time", field=field.label)
        return f"{int(match[1]):02d}:{match[2]}"
    if field.kind == "choice":
        if text not in dict(field.options):  # окно предлагает только options: это ошибка в коде, а не в вводе
            raise ValueError(f"{field.name}: нет варианта {text!r}")
        return text
    if field.kind == "programs":
        return _programs(field, text)
    if field.kind == "ack":
        return tuple(action for action in config.ACK_ACTIONS if action in text.split())
    if field.kind not in ("number", "int"):
        raise ValueError(f"{field.name}: неизвестный вид поля {field.kind!r}")
    try:
        number = int(text) if field.kind == "int" else float(text.replace(",", "."))
    except ValueError:
        number = None
    if number is None or not field.lo <= number <= field.hi:  # nan и inf тоже сюда
        key = "settings_error_integer" if field.kind == "int" else "settings_error_number"
        raise FormError(key, field=field.label, lo=field.lo, hi=field.hi)
    return int(number) if float(number).is_integer() else number


def _programs(field: Field, text: str) -> tuple[str, ...]:
    names = []
    for line in text.split("\n"):
        name = line.strip()
        if not name:
            continue
        if not name.lower().endswith(".exe"):
            name += ".exe"
        try:
            config._check_programs([name])
        except config.ConfigError as exc:
            raise FormError("settings_error_program", field=field.label, name=name) from exc
        if name.lower() in REFUSED_PROGRAMS or name.lower() == ".exe":
            raise FormError("settings_error_program", field=field.label, name=name)
        names.append(name)
    if len({name.lower() for name in names}) > config.PROGRAMS_MAX:
        raise FormError("settings_programs_full", field=field.label, max=config.PROGRAMS_MAX)
    return config._check_programs(names)


def _night_schedule(current: Settings, parsed: dict) -> dict:
    """Пользователь задаёт отбой, утро и за сколько до отбоя отчёт. Напоминание и конец режима «ИИ» идут следом:
    напоминание на прежнем расстоянии до отбоя, но не раньше отчёта; конец режима на прежнем расстоянии после, но не позже утра; если шёл до утра, то так и остаётся."""
    old_night = config._minutes(current.night_time)
    night = config._minutes(parsed.get("night_time", current.night_time))
    morning = config._minutes(parsed.get("morning_time", current.morning_time))
    before = parsed.get("report_before_min", (old_night - config._minutes(current.report_time)) % 1440)
    dark = (morning - night) % 1440  # от отбоя до утра
    day = (night - morning) % 1440  # от утра до отбоя
    if dark < 2 or before >= day:
        raise FormError("settings_error_order")
    reminder = min((old_night - config._minutes(current.reminder_time)) % 1440, before)
    if config._minutes(current.ai_cap_time) == config._minutes(current.morning_time):
        cap = dark  # режим «ИИ» шёл до утра: после переноса отбоя он тоже идёт до утра
    else:
        cap = max(1, min((config._minutes(current.ai_cap_time) - old_night) % 1440, dark))
    return {"report_time": _hhmm(night - before), "reminder_time": _hhmm(night - reminder), "ai_cap_time": _hhmm(night + cap)}


def _hhmm(minutes: int) -> str:
    hours, minutes = divmod(minutes % 1440, 60)
    return f"{hours:02d}:{minutes:02d}"
