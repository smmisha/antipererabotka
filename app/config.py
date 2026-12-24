"""Настройки, язык и свои тексты: config.json со значениями по умолчанию. Тексты языков — в texts.py."""

from __future__ import annotations

import json
import os
import re
import string
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .texts import LANGUAGES, OLD_RU_TEXTS, RU, TEXTS

APP_DIR = "antipererabotka"
CONFIG_NAME = "config.json"
DB_NAME = "antipererabotka.sqlite3"
AI_LOG_NAME = "ai_watch.log"  # журнал калибровки --test --ai-watch
# Процессы ИИ-инструментов, имена без учёта регистра. node.exe и python.exe учитываются, только если в командной строке есть ИИ (см. ai_watch.counted_root).
AI_PROCESSES = ("claude.exe", "Code.exe", "codex.exe", "Antigravity.exe", "node.exe", "python.exe")

TIME_FIELDS = ("report_time", "reminder_time", "night_time", "morning_time", "ai_cap_time")
# Пределы значений из config.json. Значение вне пределов не применяется.
RANGES = {
    "break_interval_min": (5, 240),
    "break_min_lock_s": (0, 600),
    "snooze_min": (1, 60),
    "idle_reset_min": (1, 60),
    "active_gap_s": (10, 600),
    "sleep_after_min": (1, 120),
    "emergency_wait_min": (0, 60),  # 0: код разблокирует сразу
    "unlock_min": (1, 120),  # меньше минуты разблокировка не открывает доступ
    "usb_unlock_min": (1, 120),
    "flash_code_period_min": (1, 10),  # период кода: на нём делится время, 0 невозможен
    "emergency_code_period_min": (1, 10),
    "warn_before_lock_s": (60, 600),
    "ai_quiet_min": (1, 60),
    "ai_poll_s": (5, 60),
    "ai_cpu_pct": (1, 100),
    "ai_io_kb": (10, 100000),
    "day_limit_h": (0, 24),  # 0: предела нет
    "sit_limit_h": (0, 12),  # 0: программа и звонок держат перерыв сколько угодно
}
INT_RANGES = {
    "emergency_len": (8, 80),
    "flash_code_len": (8, 80),
    "flash_unlocks_per_night": (0, 50),  # 0: флешка ночью не разблокирует
    "emergency_unlocks_per_night": (0, 50),  # 0 только при ключе на флешке, см. night_exit
}
BOOL_FIELDS = ("ai_mode_enabled", "break_presence", "apply_changes_now", "usb_one_click", "break_move")
AI_PROCESSES_MAX = 20
PROGRAMS_MAX = 5
PROGRAM_NAME_MAX = 64
NIGHT_ACTIONS = ("sleep", "hibernate", "shutdown", "awake")
ACK_ACTIONS = NIGHT_ACTIONS[1:]  # действуют только после согласия с последствиями
ONCE_ACTIONS = ("hibernate", "shutdown")  # не больше одной попытки за ночь
BACKGROUNDS = ("plain", "ridge", "lake", "yard", "herbs")


class ConfigError(ValueError):
    """Неверный config.json. Причина пишется в журнал и в error.log."""


def _writable(text: str) -> bool:
    """Строку можно записать в журнал. Суррогаты из JSON-экранирования в UTF-8 не кодируются: запись упала бы при старте."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class Settings:
    """Настройки из config.json. Единицы указаны в имени поля."""

    break_interval_min: float = 30  # новые установки; файлы с сохранённым интервалом его не меняют (см. _check_settings)
    break_min_lock_s: float = 300
    break_presence: bool = True  # во время перерыва таймер стоит, пока человек у экрана (обычная веб-камера)
    snooze_min: float = 10
    idle_reset_min: float = 5
    active_gap_s: float = 120
    report_time: str = "01:45"
    reminder_time: str = "01:55"
    night_time: str = "02:00"
    morning_time: str = "08:00"
    sleep_after_min: float = 10
    emergency_len: int = 40
    emergency_wait_min: float = 1
    emergency_code_period_min: float = 2
    emergency_unlocks_per_night: int = 3
    unlock_min: float = 30
    usb_unlock_min: float = 30
    flash_unlocks_per_night: int = 7
    usb_one_click: bool = False  # кнопка «Разблокировать флешкой»: ключ на флешке открывает одним нажатием, код набирать не нужно
    flash_code_len: int = 40
    flash_code_period_min: float = 2
    warn_before_lock_s: float = 60
    # Расписание и лимиты: по умолчанию вступают утром, в morning_time. True — сразу после сохранения.
    apply_changes_now: bool = False
    # Режим «ИИ работает ночью». Пороги ai_cpu_pct и ai_io_kb ориентировочные, см. калибровку в README.
    ai_mode_enabled: bool = True
    ai_quiet_min: float = 10  # тишина, после которой режим «ИИ» заканчивается
    ai_cap_time: str = "08:00"  # режим «ИИ» заканчивается в это время, даже если ИИ работает; 08:00 — это до утра
    ai_poll_s: float = 15
    ai_cpu_pct: float = 5  # загрузка дерева за 60 с, % одного ядра
    ai_io_kb: float = 200  # прочитано и записано деревом за 60 с, КБ
    ai_processes: tuple[str, ...] = AI_PROCESSES
    allowed_programs: tuple[str, ...] = ()  # пока такая программа используется, перерыв и ночная блокировка ждут; только имена файлов: пути меняются и попали бы в журнал
    night_action: str = "sleep"
    night_action_ack: tuple[str, ...] = ()  # с последствиями каких действий человек согласился
    lock_background: str = "plain"
    day_limit_h: float = 10  # после стольких активных часов за день — карточка и перерывы чаще. Только новые установки, см. _check_settings
    sit_limit_h: float = 4  # столько без перерыва — и экран закрывается, даже если его держит программа из списка. Только новые установки, как и предел дня
    break_move: bool = True  # на экране перерыва одно движение для разминки
    # Не хранится в файле: выставляет только профиль --test.
    test_mode: bool = False


def short_settings() -> Settings:
    """Короткие интервалы для --test."""
    return Settings(
        break_interval_min=2,
        break_min_lock_s=15,
        snooze_min=0.5,
        idle_reset_min=1,
        active_gap_s=30,
        emergency_wait_min=20 / 60,
        unlock_min=0.5,
        usb_unlock_min=0.5,
        warn_before_lock_s=10,
        ai_quiet_min=1,
        ai_poll_s=5,
        day_limit_h=0,
        sit_limit_h=0,
        test_mode=True,
    )


LEGACY_BREAK_INTERVAL_MIN = 60  # до 1.0.3.0 интервал был 60 минут: файл или журнал без интервала по-прежнему означают 60 (§5.4)


def existing_install_settings() -> Settings:
    """Настройки установки, которая уже работала, но снимка настроек у неё нет: интервал прежний, предела дня и полной блокировки нет, остальное по умолчанию."""
    return Settings(break_interval_min=LEGACY_BREAK_INTERVAL_MIN, day_limit_h=0, sit_limit_h=0)


DEFAULT_TEXTS = RU


@dataclass
class Config:
    settings: Settings = field(default_factory=Settings)
    texts: dict = field(default_factory=lambda: dict(DEFAULT_TEXTS))  # действующие тексты выбранного языка
    usb_key_sha256: str = ""
    language: str = "ru"
    own_texts: dict = field(default_factory=dict)  # разделы texts, texts_uk, texts_en из файла: свои тексты по языкам


def text_section(language: str) -> str:
    """Раздел своих текстов в config.json. «texts» — русские: так было до появления других языков."""
    return "texts" if language == "ru" else f"texts_{language}"


def set_language(cfg: Config, language: str) -> None:
    if language not in TEXTS:
        raise ConfigError(f"language: {', '.join(TEXTS)}, получено {language!r}")
    if language != cfg.language:
        if cfg.language == "ru":
            cfg.own_texts["texts"] = cfg.texts  # свои русские тексты не теряем
        cfg.language = language
        cfg.texts = _check_texts(cfg.own_texts.get(text_section(language), {}), language)


def data_dir(test_mode: bool = False) -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_DIR
    return base / "test" if test_mode else base


def _minutes(hhmm) -> int:
    if not isinstance(hhmm, str) or not re.fullmatch(r"\d{2}:\d{2}", hhmm):
        raise ConfigError(f"время должно быть в формате ЧЧ:ММ, получено {hhmm!r}")
    hours, minutes = int(hhmm[:2]), int(hhmm[3:])
    if hours > 23 or minutes > 59:
        raise ConfigError(f"время {hhmm} вне суток")
    return hours * 60 + minutes


def _check_programs(programs) -> tuple[str, ...]:
    """Имена без повторов: регистр не важен, остаётся первое написание."""
    if not isinstance(programs, list) or not all(
        isinstance(p, str) and 1 <= len(p.strip()) <= PROGRAM_NAME_MAX and _writable(p) and not set(p) & set("\\/:") for p in programs
    ):  # само значение не показываем: причина идёт в журнал, а в нём не должно быть путей
        raise ConfigError(f"allowed_programs: список имён файлов вида Zoom.exe, до {PROGRAM_NAME_MAX} знаков и без пути")
    unique: dict[str, str] = {}
    for name in programs:
        unique.setdefault(name.strip().lower(), name.strip())
    if len(unique) > PROGRAMS_MAX:
        raise ConfigError(f"allowed_programs: не больше {PROGRAMS_MAX} программ, получено {len(unique)}")
    return tuple(unique.values())


def _check_settings(section) -> dict:
    if not isinstance(section, dict):
        raise ConfigError("settings должен быть объектом")
    names = {f.name for f in fields(Settings)} - {"test_mode"}
    values = {k: v for k, v in section.items() if k in names}
    for name, (lo, hi) in RANGES.items():
        if name in values:
            value = values[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
                raise ConfigError(f"{name}: число от {lo} до {hi}, получено {value!r}")
    for name, (lo, hi) in INT_RANGES.items():
        if name in values:
            value = values[name]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                raise ConfigError(f"{name}: целое от {lo} до {hi}, получено {value!r}")
    for name in BOOL_FIELDS:
        if name in values and not isinstance(values[name], bool):
            raise ConfigError(f"{name}: true или false, получено {values[name]!r}")
    if "ai_processes" in values:
        procs = values["ai_processes"]
        if not isinstance(procs, list) or not 1 <= len(procs) <= AI_PROCESSES_MAX or not all(
            isinstance(p, str) and p.strip() and _writable(p) for p in procs
        ):
            raise ConfigError(f"ai_processes: список имён из 1–{AI_PROCESSES_MAX} строк, получено {procs!r}")
        values["ai_processes"] = tuple(procs)
    if "allowed_programs" in values:
        values["allowed_programs"] = _check_programs(values["allowed_programs"])
    if "night_action" in values and values["night_action"] not in NIGHT_ACTIONS:
        raise ConfigError(f"night_action: {', '.join(NIGHT_ACTIONS)}, получено {values['night_action']!r}")
    if "night_action_ack" in values:  # непонятное согласие — это его отсутствие: действует обычный сон, файл остаётся рабочим
        ack = values["night_action_ack"]
        values["night_action_ack"] = tuple(a for a in ACK_ACTIONS if isinstance(ack, list) and a in ack)
    if values.get("lock_background") not in BACKGROUNDS:  # из-за рисунка расписание терять нельзя
        values.pop("lock_background", None)
    for name in TIME_FIELDS:
        if name in values:
            _minutes(values[name])
    values.setdefault("break_interval_min", LEGACY_BREAK_INTERVAL_MIN)  # в файле или журнале без интервала действовало 60 минут: прежний интервал не меняем сами (§5.4)
    values.setdefault("day_limit_h", 0)  # предела дня раньше не было: установленной программе его не включаем
    values.setdefault("sit_limit_h", 0)  # раньше список программ откладывал перерыв без срока: сами обещание не меняем
    if "ai_cap_time" not in values:  # в файле нет срока ИИ: он в утро, как и по умолчанию. Общий 08:00 при утре раньше 08:00 давал ошибку
        values["ai_cap_time"] = values.get("morning_time", Settings.morning_time)
    s = Settings(**values)
    morning = _minutes(s.morning_time)
    report, reminder, night = (((_minutes(t) - morning) % 1440) for t in (s.report_time, s.reminder_time, s.night_time))
    if not 0 < report <= reminder <= night < 1440:
        raise ConfigError("порядок времени: утро, отчёт, напоминание, блокировка, блокировка раньше следующего утра")
    cap = (_minutes(s.ai_cap_time) - morning) % 1440 or 1440  # 08:00 — это утро: конец дня, а не его начало
    if not night < cap <= 1440:
        raise ConfigError("ai_cap_time: позже блокировки и не позже следующего утра")
    return values


def validate(s: Settings) -> Settings:
    """Проверяет настройки по тем же правилам, что и config.json."""
    values = {k: v for k, v in asdict(s).items() if k != "test_mode"}
    values = {k: list(v) if isinstance(v, tuple) else v for k, v in values.items()}  # в файле это списки
    _check_settings(values)
    return s


def night_exit(s: Settings, has_key: bool) -> bool:
    """Ночью всегда есть выход (PROMPT.md): экстренные коды, или флешка с созданным ключом и хотя бы одной разблокировкой."""
    return s.emergency_unlocks_per_night >= 1 or (has_key and s.flash_unlocks_per_night >= 1)


def settings_payload(s: Settings) -> dict:
    """Настройки для журнала: как в файле, без режима теста (его задаёт запуск, а не файл)."""
    return {k: v for k, v in asdict(s).items() if k != "test_mode"}


def settings_from_payload(data, has_key: bool) -> Settings:
    """Настройки из журнала с теми же проверками, что у файла. Неверные значения и ночь без выхода дают ConfigError."""
    s = Settings(**_check_settings(data))
    if not night_exit(s, has_key):
        raise ConfigError("ночью нет выхода: экстренные коды на 0, а ключа нет")
    return s


# Тексты, которые приложение подставляет через format (вызовы в app/*.py). Скобки и подстановки проверяются только в них:
# остальные тексты выводятся как есть, и в них скобки допустимы. Новый format-вызов добавлять сюда; тест это проверяет.
FORMATTED_TEXTS = frozenset({
    "first_run", "settings_file_broken", "settings_save_failed", "settings_saved_later", "settings_apply_note",
    "settings_apply_note_now", "hours", "settings_error_ack", "settings_error_one_click",
    "settings_clock", "settings_default", "settings_error_order", "settings_error_no_exit", "settings_error_time",
    "settings_error_integer", "settings_error_number", "usb_write_failed", "usb_night", "usb_config_broken",
    "usb_not_removable", "usb_done", "break_wait_present", "break_wait", "break_wait_manual", "break_snooze", "ai_dark", "ai_detected",
    "night_title", "night_now", "night_wait", "night_code_timer", "flash_timer", "break_warn_text", "report_warning",
    "report_left", "stat_active", "stat_water", "stat_snoozed", "stat_longest", "stat_emergency", "stat_usb",
    "stat_bypass", "stat_restart", "stat_ai", "tray_night", "tray_break", "tray_waiting", "program_warn_text",
    "power_left_sleep", "power_left_hibernate", "power_left_shutdown", "power_failed_sleep", "power_failed_hibernate",
    "power_failed_shutdown", "power_failed_awake", "power_reason_error", "settings_programs_full", "settings_error_program",
    "settings_error_program_missing", "stat_reminders", "remind_title", "remind_program", "remind_later", "remind_again_title",
    "remind_again_text", "remind_strip", "remind_night_text",
    "limit_title", "limit_text", "limit_breaks", "stat_night",
    "sit_title", "sit_text", "sit_skip_note", "sit_card_text", "sit_strip", "stat_sit",
})


def _placeholders(text: str) -> set[str] | None:
    """Имена подстановок вида {имя}. None — запись неверная: незакрытая скобка, пустая или позиционная подстановка, формат, преобразование."""
    names: set[str] = set()
    try:
        parts = list(string.Formatter().parse(text))
    except ValueError:
        return None
    for _, field, spec, conversion in parts:
        if field is None:
            continue
        if not field.isidentifier() or spec or conversion:
            return None
        names.add(field)
    return names


def _check_texts(section, language: str) -> dict:
    name = text_section(language)
    if not isinstance(section, dict):
        raise ConfigError(f"{name} должен быть объектом")
    texts = dict(TEXTS[language])
    for key, value in section.items():
        if key not in texts:
            continue  # неизвестные ключи игнорируем
        if not isinstance(value, str):
            raise ConfigError(f"{name}: текст {key} должен быть строкой")
        if key in FORMATTED_TEXTS:
            allowed = _placeholders(TEXTS[language][key]) or set()
            names = _placeholders(value)
            if names is None or not names <= allowed:
                # Окно подставляет только свои значения: чужое имя или битая скобка сломали бы показ экрана (KeyError или ValueError)
                listed = ", ".join("{" + n + "}" for n in sorted(allowed)) or "нет"
                raise ConfigError(f"{name}: в тексте {key} допустимы подстановки: {listed}")
        texts[key] = value
    return texts


def _own_edits(section, language: str) -> dict:
    """Своя правка: строка, которая отличается и от встроенной, и от прежних (их раньше писал config.json). Остальное, включая неизвестные ключи, не пишется."""
    _check_texts(section, language)  # сначала проверка: неверный раздел даёт ConfigError
    defaults = TEXTS[language]
    old = OLD_RU_TEXTS if language == "ru" else {}
    return {
        key: value
        for key, value in section.items()
        if key in defaults and value != defaults[key] and value not in old.get(key, ())
    }


def load(path: Path) -> Config:
    """Читает config.json и проверяет значения. Неверный файл даёт ConfigError, и ничего не применяется."""
    raw = json.loads(path.read_text(encoding="utf-8-sig"))  # BOM, который дописывает PowerShell 5.1, не ошибка
    if not isinstance(raw, dict):
        raise ConfigError("корень файла должен быть объектом")
    values = _check_settings(raw.get("settings", {}))
    language = raw.get("language", "ru")
    if not isinstance(language, str) or language not in TEXTS:
        raise ConfigError(f"language: {', '.join(TEXTS)}, получено {language!r}")
    own = {text_section(lang): _own_edits(raw[text_section(lang)], lang) for lang in TEXTS if text_section(lang) in raw}
    checked = {lang: _check_texts(own.get(text_section(lang), {}), lang) for lang in TEXTS}
    usb = raw.get("usb_key_sha256", "")
    if not isinstance(usb, str):
        raise ConfigError("usb_key_sha256 должен быть строкой")
    settings = Settings(**values)
    if not night_exit(settings, bool(usb)):
        raise ConfigError("emergency_unlocks_per_night 0 — только при ключе на флешке и flash_unlocks_per_night больше 0: иначе ночью нет выхода")
    return Config(settings, checked[language], usb, language, own)


def save(path: Path, cfg: Config) -> None:
    settings = settings_payload(cfg.settings)
    sections = {}
    for lang in TEXTS:  # пустой раздел не пишем: без него тексты берутся из texts.py
        edits = _own_edits(cfg.own_texts.get(text_section(lang), {}), lang)
        if edits:
            sections[text_section(lang)] = edits
    data = {"settings": settings, "language": cfg.language, **sections, "usb_key_sha256": cfg.usb_key_sha256}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


_KEY_HASH_IN_TEXT = re.compile(r'"usb_key_sha256"\s*:\s*"([0-9a-f]{64})"')


def _salvage_key_hash(path: Path) -> str:
    """Отпечаток ключа из испорченного файла: если JSON не читается, строка с отпечатком всё равно может быть цела. Иначе ключ на флешке перестал бы подходить."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    found = _KEY_HASH_IN_TEXT.search(text)
    return found.group(1) if found else ""


def load_for_start(path: Path, language: str = "ru") -> tuple[Config, str | None]:
    """Для запуска. Нет файла: создаём со значениями по умолчанию на языке language (язык Windows).
    Неверный файл не трогаем, работаем на значениях по умолчанию."""
    if not path.exists():
        cfg = Config()
        set_language(cfg, language)
        save(path, cfg)
        return cfg, None
    try:
        return load(path), None
    except (OSError, ValueError) as exc:
        fallback = Config()
        set_language(fallback, language)
        fallback.usb_key_sha256 = _salvage_key_hash(path)  # ключ на флешке остаётся рабочим, а «Заменить файл» не стирает отпечаток
        # Журнал и окна получают только причину, без пути: в str(OSError) путь есть, а у ValueError его нет.
        reason = (exc.strerror or type(exc).__name__) if isinstance(exc, OSError) else str(exc)
        return fallback, reason
