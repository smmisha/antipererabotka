import ast
import re
from pathlib import Path

import json

import pytest

from app.config import (
    DEFAULT_TEXTS, NIGHT_ACTIONS, Config, ConfigError, Settings, existing_install_settings, load, load_for_start, save, set_language,
    settings_from_payload, settings_payload, short_settings, validate,
)
from app.texts import EN, OLD_RU_TEXTS, UK

APP = Path(__file__).resolve().parents[1] / "app"
NEW_KEYS = ("allowed_programs", "night_action", "night_action_ack", "lock_background")


def test_new_install_gets_thirty_minutes_and_existing_install_settings_keep_sixty(tmp_path):
    """Новая установка получает 30 минут; установка без сохранённого интервала, которая уже работала, остаётся на 60 (§5.4)."""
    path = tmp_path / "config.json"
    save(path, Config())
    assert load(path).settings.break_interval_min == 30
    assert load(path).settings.day_limit_h == 10
    assert existing_install_settings() == Settings(break_interval_min=60, day_limit_h=0, sit_limit_h=0)


def test_defaults_match_the_spec():
    s = Settings()
    assert s.break_interval_min == 30
    assert s.break_min_lock_s == 300
    assert s.snooze_min == 10
    assert s.idle_reset_min == 5
    assert (s.report_time, s.reminder_time, s.night_time, s.morning_time) == ("01:45", "01:55", "02:00", "08:00")
    assert s.sleep_after_min == 10
    assert s.emergency_len == 40
    assert s.emergency_wait_min == 1
    assert s.unlock_min == 30
    assert s.usb_unlock_min == 30
    assert s.flash_code_len == 40
    assert s.flash_code_period_min == 2
    assert s.emergency_code_period_min == 2
    assert s.flash_unlocks_per_night == 7
    assert s.emergency_unlocks_per_night == 3
    assert s.warn_before_lock_s == 60
    assert s.test_mode is False


def test_test_profile_uses_short_intervals():
    s = short_settings()
    assert s.test_mode is True
    assert s.break_interval_min == 2
    assert s.break_min_lock_s == 15
    assert s.idle_reset_min == 1


def test_every_text_the_ui_uses_is_defined():
    used = set()
    for name in ("runtime.py", "__main__.py", "ui_settings.py", "usbkey.py", "settings_form.py"):
        source = (APP / name).read_text(encoding="utf-8")
        used |= set(re.findall(r'\b(?:t|texts)\["(\w+)"\]', source))
    form = set(re.findall(r'"((?:settings|power|background)_\w+)"', (APP / "settings_form.py").read_text(encoding="utf-8")))
    assert {"settings_tab_break", "settings_error_ack", "settings_programs_full", "background_plain"} <= form
    used |= form
    assert used
    assert used <= set(DEFAULT_TEXTS), used - set(DEFAULT_TEXTS)


def text_dictionaries():
    """Словари модулей, из которых ключ текста выбирают на ходу (как NIGHT_MESSAGES): хотя бы одно значение — ключ текста."""
    found = {}
    for path in APP.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            value = getattr(node, "value", None)
            if isinstance(value, ast.Dict):
                texts = {v.value for v in value.values if isinstance(v, ast.Constant) and isinstance(v.value, str)}
                if texts & set(DEFAULT_TEXTS):
                    target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
                    found[f"{path.name}:{target.id}"] = texts
    return found


def test_every_text_chosen_from_a_dictionary_is_defined():
    found = text_dictionaries()
    assert {"runtime.py:NIGHT_MESSAGES", "runtime.py:POWER_LEFT", "runtime.py:POWER_FAILED", "runtime.py:POWER_REASONS", "settings_form.py:NIGHT_ACTION_TEXTS", "settings_form.py:BACKGROUND_TEXTS"} <= set(found)
    assert {name: texts - set(DEFAULT_TEXTS) for name, texts in found.items() if texts - set(DEFAULT_TEXTS)} == {}


def write_config(tmp_path, data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "settings",
    [
        {"night_time": "02.00"},
        {"night_time": "25:00"},
        {"break_interval_min": "60"},
        {"break_interval_min": True},
        {"break_interval_min": 1},
        {"active_gap_s": 5},
        {"emergency_len": 4.5},
        {"flash_code_len": 100},
        {"unlock_min": 0},  # разблокировка на 0 минут не открывает доступ и тратит попытку
        {"usb_unlock_min": 0},
        {"flash_code_period_min": 0},  # период кода: на нём делится время
        {"emergency_wait_min": -1},
        {"flash_unlocks_per_night": 51},
        {"emergency_unlocks_per_night": 0},  # без ключа на флешке экстренные коды отключать нельзя: ночью не будет выхода
        {"report_time": "02:30", "reminder_time": "01:55"},
        {"night_time": "08:30"},
    ],
)
def test_invalid_settings_are_rejected(tmp_path, settings):
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, {"settings": settings}))


@pytest.mark.parametrize("text", ["Сейчас {now", "Сейчас {hour}", "Сейчас {now!r}", "Сейчас {}"])
def test_custom_text_with_a_wrong_placeholder_is_refused(tmp_path, text):
    """Подстановка, которой нет в коде окна, роняет окно ночи (KeyError или ValueError): такой файл не применяем."""
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, {"texts": {"night_now": text}}))


def test_custom_text_with_the_same_placeholders_is_kept(tmp_path):
    cfg = load(write_config(tmp_path, {"texts": {"night_now": "Сейчас {now}, спите"}}))
    assert cfg.texts["night_now"] == "Сейчас {now}, спите"


def test_braces_in_a_text_that_is_not_formatted_are_kept(tmp_path):
    """break_title выводится как есть: скобка в нём не делает весь config.json неверным (прежние версии такое принимали)."""
    cfg = load(write_config(tmp_path, {"texts": {"break_title": "Пора { отдохнуть }"}}))
    assert cfg.texts["break_title"] == "Пора { отдохнуть }"


def test_every_text_the_app_formats_is_checked_for_placeholders():
    """Новый вызов format с ключом текста должен попасть в FORMATTED_TEXTS, иначе его подстановки не проверяются и битая скобка уронит окно."""
    from app import config as app_config

    used = set()
    for path in Path(app_config.__file__).parent.glob("*.py"):
        used.update(re.findall(r'\["(\w+)"\]\.format\(', path.read_text(encoding="utf-8")))
    assert used <= app_config.FORMATTED_TEXTS, used - app_config.FORMATTED_TEXTS


def test_every_text_with_a_placeholder_is_checked():
    """Ключ для format бывает выбран из словаря, и поиск по коду его не видит. Поэтому смотрим на сами тексты."""
    from app.config import FORMATTED_TEXTS

    assert {key for key, text in DEFAULT_TEXTS.items() if re.search(r"\{\w+\}", text)} - FORMATTED_TEXTS == set()
    assert FORMATTED_TEXTS <= set(DEFAULT_TEXTS)


def test_every_form_error_text_is_checked():
    """Runtime.save_settings передаёт в format текст любой FormError, даже без подстановок: битая скобка в своём тексте сорвала бы сохранение."""
    from app.config import FORMATTED_TEXTS

    source = (APP / "settings_form.py").read_text(encoding="utf-8")
    keys = set(re.findall(r'"(settings_error_\w+)"', source)) | set(re.findall(r'FormError\("(\w+)"', source))
    assert {"settings_error_ack", "settings_error_number", "settings_programs_full"} <= keys
    assert keys - FORMATTED_TEXTS == set()


def test_file_saved_with_a_byte_order_mark_loads(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("﻿" + json.dumps({"settings": {}}), encoding="utf-8")  # PowerShell 5.1 пишет BOM
    assert load(path).settings == Settings(break_interval_min=60, day_limit_h=0, sit_limit_h=0)  # в файле нет интервала и предела: прежние 60 минут и без предела (см. _check_settings)


def test_invalid_text_is_rejected(tmp_path):
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, {"texts": {"break_title": 5}}))


def test_unknown_texts_are_ignored_and_missing_ones_use_defaults(tmp_path):
    cfg = load(write_config(tmp_path, {"texts": {"no_such_key": "x", "break_title": "Другой текст"}}))
    assert cfg.texts["break_title"] == "Другой текст"
    assert "no_such_key" not in cfg.texts
    assert cfg.texts["break_drunk"] == DEFAULT_TEXTS["break_drunk"]


@pytest.mark.parametrize("language, texts", [("uk", UK), ("en", EN)])
def test_new_file_gets_the_requested_language(tmp_path, language, texts):
    path = tmp_path / "config.json"
    cfg, error = load_for_start(path, language)
    assert error is None
    assert (cfg.language, cfg.texts) == (language, texts)
    assert load(path).texts == texts
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["language"] == language
    assert "texts" not in data  # встроенные тексты в файл не пишутся


def test_existing_file_keeps_its_language(tmp_path):
    path = write_config(tmp_path, {})
    cfg, error = load_for_start(path, "en")
    assert error is None
    assert (cfg.language, cfg.texts) == ("ru", DEFAULT_TEXTS)


def test_own_texts_are_kept_per_language(tmp_path):
    path = write_config(tmp_path, {"language": "en", "texts": {"break_title": "Своё"}, "texts_en": {"break_title": "My own"}})
    cfg = load(path)
    assert cfg.texts["break_title"] == "My own"
    assert cfg.texts["break_drunk"] == EN["break_drunk"]
    set_language(cfg, "ru")
    assert cfg.texts["break_title"] == "Своё"
    set_language(cfg, "uk")
    assert cfg.texts == UK
    save(path, cfg)
    again = load(path)
    assert (again.language, again.texts) == ("uk", UK)
    set_language(again, "en")
    assert again.texts["break_title"] == "My own"
    set_language(again, "ru")
    assert again.texts["break_title"] == "Своё"


def test_save_writes_only_the_user_edits(tmp_path):
    path = write_config(tmp_path, {"texts": {"break_title": "Своё", "no_such_key": "x"}})
    save(path, load(path))
    assert json.loads(path.read_text(encoding="utf-8"))["texts"] == {"break_title": "Своё"}  # неизвестный ключ не пишем


def test_default_texts_are_not_written(tmp_path):
    path = tmp_path / "config.json"
    save(path, Config())
    data = json.loads(path.read_text(encoding="utf-8"))
    assert not {"texts", "texts_uk", "texts_en"} & set(data)
    assert load(path).texts == DEFAULT_TEXTS


def test_old_full_copy_does_not_hide_new_texts(tmp_path):
    # Старая версия записала весь раздел texts. В нём прежние строки, которые с тех пор поменялись.
    old_copy = dict(DEFAULT_TEXTS, **{key: values[0] for key, values in OLD_RU_TEXTS.items()})
    path = write_config(tmp_path, {"texts": old_copy})
    cfg = load(path)
    for key in OLD_RU_TEXTS:
        assert cfg.texts[key] == DEFAULT_TEXTS[key]
    save(path, cfg)
    assert "texts" not in json.loads(path.read_text(encoding="utf-8"))


def test_old_report_warning_copy_loads_as_the_new_default(tmp_path):
    # Версия 1.0.2 записывала прежний текст предупреждения в config.json. Он не должен закрывать новый.
    old = "В {night} экран заблокируется. Сохрани работу и закрой всё."
    path = write_config(tmp_path, {"texts": {"report_warning": old}})
    assert load(path).texts["report_warning"] == DEFAULT_TEXTS["report_warning"]


def test_switching_language_keeps_only_the_edits(tmp_path):
    path = write_config(tmp_path, {"texts": {"break_title": "Своё"}})
    cfg = load(path)
    set_language(cfg, "en")
    save(path, cfg)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["texts"] == {"break_title": "Своё"}
    assert "texts_en" not in data
    assert load(path).texts == EN
    back = load(path)
    set_language(back, "ru")
    assert back.texts["break_title"] == "Своё"


@pytest.mark.parametrize("data", [{"language": "de"}, {"language": 5}, {"texts_en": []}, {"texts_uk": {"break_title": 1}}])
def test_invalid_language_data_is_rejected(tmp_path, data):
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, data))


def test_unknown_language_is_not_set():
    with pytest.raises(ConfigError):
        set_language(Config(), "de")


def test_settings_from_the_window_are_checked_like_the_file():
    assert validate(Settings()) == Settings()
    with pytest.raises(ConfigError):
        validate(Settings(night_time="08:30"))


def test_broken_json_at_start_uses_defaults_and_keeps_the_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{не json", encoding="utf-8")
    cfg, error = load_for_start(path)
    assert error is not None
    assert cfg.settings == Settings()
    assert path.read_text(encoding="utf-8") == "{не json"


def test_unreadable_file_gives_a_reason_without_path(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")

    def locked(_path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr("app.config.load", locked)
    cfg, error = load_for_start(path)
    assert error == "Permission denied"  # только причина: путь попадает в журнал, а его там быть не должно
    assert cfg.settings == Settings()


def test_broken_json_gives_a_reason_without_path(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{не json", encoding="utf-8")
    _, error = load_for_start(path)
    assert error and str(tmp_path) not in error and "config.json" not in error


def test_valid_file_starts_without_error(tmp_path):
    path = tmp_path / "config.json"
    save(path, Config())
    cfg, error = load_for_start(path)
    assert error is None
    assert cfg.settings == Settings()


def test_ai_defaults_match_the_spec():
    s = Settings()
    assert s.ai_mode_enabled is True
    assert s.ai_quiet_min == 10
    assert s.ai_cap_time == "08:00"
    assert s.ai_poll_s == 15
    assert s.ai_cpu_pct == 5
    assert s.ai_io_kb == 200
    assert {"claude.exe", "Code.exe", "codex.exe", "Antigravity.exe", "node.exe"} <= set(s.ai_processes)


def test_test_profile_for_ai_is_short():
    s = short_settings()
    assert s.ai_quiet_min == 1
    assert s.ai_poll_s == 5


@pytest.mark.parametrize(
    "settings",
    [
        {"ai_mode_enabled": "yes"},
        {"ai_mode_enabled": 1},
        {"ai_quiet_min": 0},
        {"ai_quiet_min": 61},
        {"ai_quiet_min": "10"},
        {"ai_cap_time": "4:00"},
        {"ai_cap_time": "25:00"},
        {"ai_cap_time": "01:00"},  # раньше блокировки
        {"ai_cap_time": "02:00"},  # совпадает с блокировкой
        {"ai_cap_time": "09:00"},  # после утра
        {"ai_poll_s": 4},
        {"ai_poll_s": 61},
        {"ai_cpu_pct": 0},
        {"ai_cpu_pct": 101},
        {"ai_cpu_pct": True},
        {"ai_io_kb": 9},
        {"ai_io_kb": 100001},
        {"ai_processes": []},
        {"ai_processes": "claude.exe"},
        {"ai_processes": [1]},
        {"ai_processes": [""]},
        {"ai_processes": ["claude.exe"] * 21},
    ],
)
def test_invalid_ai_settings_are_rejected(tmp_path, settings):
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, {"settings": settings}))


def test_ai_process_name_that_cannot_be_written_to_the_journal_is_refused(tmp_path):
    """Имя процесса с суррогатом (JSON-экранирование вида \\ud800) не записывается в журнал: такой config.json даёт ConfigError, а не падение при старте."""
    path = tmp_path / "config.json"
    path.write_text('{"settings": {"ai_processes": ["\\ud800"]}}', encoding="utf-8")
    with pytest.raises(ConfigError):
        load(path)


@pytest.mark.parametrize(
    "settings",
    [
        {"allowed_programs": "Zoom.exe"},
        {"allowed_programs": None},
        {"allowed_programs": [1]},
        {"allowed_programs": [""]},
        {"allowed_programs": ["   "]},
        {"allowed_programs": ["x" * 65]},
        {"allowed_programs": ["C:\\Zoom\\Zoom.exe"]},
        {"allowed_programs": ["bin/Zoom.exe"]},
        {"allowed_programs": ["C:Zoom.exe"]},
        {"allowed_programs": ["\ud800.exe"]},
        {"allowed_programs": [f"{n}.exe" for n in range(6)]},
        {"night_action": "reboot"},
        {"night_action": "Sleep"},
        {"night_action": None},
        {"night_action": ["sleep"]},
    ],
)
def test_invalid_programs_and_night_action_are_rejected(settings):
    with pytest.raises(ConfigError):
        settings_from_payload(settings, has_key=False)


def test_a_path_in_the_program_list_does_not_reach_the_reason(tmp_path):
    """Причина ошибки уходит в журнал, а путь содержит имя пользователя."""
    path = write_config(tmp_path, {"settings": {"allowed_programs": ["C:\\Users\\Somebody\\Zoom.exe"]}})
    _, error = load_for_start(path)
    assert error and "allowed_programs" in error and "Somebody" not in error


def test_program_names_are_trimmed_and_merged_before_the_limit():
    names = [" Zoom.exe ", "Teams.exe", "ZOOM.EXE", "a.exe", "b.exe", "teams.exe", "x" * 64]
    assert settings_from_payload({"allowed_programs": names}, has_key=False).allowed_programs == ("Zoom.exe", "Teams.exe", "a.exe", "b.exe", "x" * 64)


@pytest.mark.parametrize("action", NIGHT_ACTIONS)
def test_every_night_action_is_read(action):
    assert settings_from_payload({"night_action": action}, has_key=False).night_action == action


@pytest.mark.parametrize(
    "stored, kept",
    [
        (["shutdown", "reboot", "sleep", 5, ["awake"], "hibernate", "shutdown"], ("hibernate", "shutdown")),
        ("shutdown", ()),
        (None, ()),
        ({"shutdown": True}, ()),
    ],
)
def test_acknowledgement_keeps_only_known_risky_actions_and_is_never_an_error(stored, kept):
    assert settings_from_payload({"night_action_ack": stored}, has_key=False).night_action_ack == kept


@pytest.mark.parametrize("stored", ["stars", 5, None, ["lake"], {}])
def test_unknown_background_is_plain_and_never_an_error(stored):
    s = settings_from_payload({"lock_background": stored, "night_time": "01:58"}, has_key=False)
    assert (s.lock_background, s.night_time) == ("plain", "01:58")


def test_new_settings_survive_the_file_and_the_journal(tmp_path):
    chosen = Settings(
        allowed_programs=("Zoom.exe", "Teams.exe"), night_action="shutdown", night_action_ack=("hibernate", "shutdown"), lock_background="lake"
    )
    assert validate(chosen) is chosen
    path = tmp_path / "config.json"
    save(path, Config(settings=chosen))
    assert load(path).settings == chosen
    assert settings_from_payload(json.loads(json.dumps(settings_payload(chosen))), has_key=False) == chosen


def test_validate_checks_the_new_settings_too():
    for wrong in (Settings(allowed_programs=("a\\b.exe",)), Settings(night_action="reboot")):
        with pytest.raises(ConfigError):
            validate(wrong)


def test_an_old_file_and_an_old_journal_get_the_safe_defaults():
    """Иначе после обновления появились бы «отложенные» изменения, которых человек не делал."""
    old = {k: v for k, v in json.loads(json.dumps(settings_payload(Settings()))).items() if k not in NEW_KEYS}
    s = settings_from_payload(old, has_key=False)
    assert s == Settings()
    assert tuple(getattr(s, key) for key in NEW_KEYS) == ((), "sleep", (), "plain")


def test_ai_cap_must_follow_a_later_night_lock(tmp_path):
    # Блокировка в 05:00 позже ai_cap_time 04:00: без нового времени конфиг неверный.
    with pytest.raises(ConfigError):
        load(write_config(tmp_path, {"settings": {"night_time": "05:00", "ai_cap_time": "04:00"}}))
    cfg = load(write_config(tmp_path, {"settings": {"night_time": "05:00", "ai_cap_time": "06:30"}}))
    assert cfg.settings.ai_cap_time == "06:30"


def test_ai_cap_defaults_to_the_morning(tmp_path):
    cfg = load(write_config(tmp_path, {"settings": {"night_time": "05:00"}}))
    assert cfg.settings.ai_cap_time == "08:00"


def test_valid_ai_settings_are_read(tmp_path):
    cfg = load(
        write_config(
            tmp_path,
            {"settings": {"ai_cap_time": "03:30", "ai_processes": ["Code.exe", "claude.exe"], "ai_mode_enabled": False, "ai_io_kb": 500}},
        )
    )
    assert cfg.settings.ai_cap_time == "03:30"
    assert cfg.settings.ai_processes == ("Code.exe", "claude.exe")
    assert cfg.settings.ai_mode_enabled is False
    assert cfg.settings.ai_io_kb == 500


def test_ai_settings_survive_save_and_load(tmp_path):
    path = tmp_path / "config.json"
    chosen = Settings(
        ai_mode_enabled=False,
        ai_cap_time="07:15",
        ai_quiet_min=7,
        ai_poll_s=20,
        ai_cpu_pct=9,
        ai_io_kb=350,
        ai_processes=("Code.exe", "claude.exe"),
    )
    save(path, Config(settings=chosen))
    assert load(path).settings == chosen


KEY = "ab" * 32  # отпечаток ключа в config.json: сам ключ на флешке, здесь важно только его наличие


def test_zero_counts_and_wait_are_read_as_zero(tmp_path):
    # 0 раз по флешке: флешка не разблокирует, экстренные коды остаются. 0 минут ожидания: код разблокирует сразу.
    cfg = load(write_config(tmp_path, {"settings": {"flash_unlocks_per_night": 0, "emergency_wait_min": 0}}))
    assert (cfg.settings.flash_unlocks_per_night, cfg.settings.emergency_wait_min) == (0, 0)


def test_zero_emergency_codes_need_a_usb_key_and_a_flash_unlock(tmp_path):
    with pytest.raises(ConfigError):  # без ключа ночью не будет ни одного выхода
        load(write_config(tmp_path, {"settings": {"emergency_unlocks_per_night": 0}}))
    cfg = load(write_config(tmp_path, {"settings": {"emergency_unlocks_per_night": 0}, "usb_key_sha256": KEY}))
    assert cfg.settings.emergency_unlocks_per_night == 0
    with pytest.raises(ConfigError):  # ключ есть, но и флешке 0 раз: выхода снова нет
        load(write_config(tmp_path, {"settings": {"emergency_unlocks_per_night": 0, "flash_unlocks_per_night": 0}, "usb_key_sha256": KEY}))


def test_zero_survives_save_and_an_absent_field_gets_its_default(tmp_path):
    path = write_config(tmp_path, {"settings": {"flash_unlocks_per_night": 0, "emergency_wait_min": 0}})
    save(path, load(path))
    again = load(path)
    assert (again.settings.flash_unlocks_per_night, again.settings.emergency_wait_min) == (0, 0)
    assert json.loads(path.read_text(encoding="utf-8"))["settings"]["flash_unlocks_per_night"] == 0
    assert load(write_config(tmp_path, {"settings": {}})).settings.flash_unlocks_per_night == 7  # поля нет: значение по умолчанию


def test_limits_inside_the_old_range_still_load(tmp_path):
    cfg = load(write_config(tmp_path, {"settings": {"flash_unlocks_per_night": 1, "emergency_unlocks_per_night": 50, "emergency_wait_min": 60}}))
    assert (cfg.settings.flash_unlocks_per_night, cfg.settings.emergency_unlocks_per_night, cfg.settings.emergency_wait_min) == (1, 50, 60)


def test_a_file_without_a_break_interval_keeps_the_old_sixty(tmp_path):
    """§5.4: интервал существующих установок не меняем. Новое умолчание 30 — для новых установок, а файл без ключа читается с прежними 60."""
    from app.config import settings_payload

    settings = settings_payload(Settings())
    del settings["break_interval_min"]
    path = tmp_path / "config.json"
    path.write_text(__import__("json").dumps({"settings": settings}), encoding="utf-8")
    assert load(path).settings.break_interval_min == 60
    assert load_for_start(tmp_path / "missing.json")[0].settings.break_interval_min == 30  # новая установка


def test_broken_file_keeps_the_key_hash_for_the_stick(tmp_path):
    """Испорченный JSON: отпечаток ключа из файла остаётся в настройках запуска. «Заменить файл» его не стирает, и ключ на флешке работает."""
    path = tmp_path / "config.json"
    digest = "ab" * 32
    path.write_text('{"settings": {}, "usb_key_sha256": "' + digest + '",}', encoding="utf-8")  # лишняя запятая
    cfg, error = load_for_start(path)
    assert error
    assert cfg.usb_key_sha256 == digest
    save(path, cfg)
    assert json.loads(path.read_text(encoding="utf-8"))["usb_key_sha256"] == digest


def test_morning_before_eight_needs_no_ai_cap_in_the_file(tmp_path):
    """Файл без срока ИИ с утром раньше 08:00: срок идёт от утра. Раньше общий 08:00 делал такой файл неверным."""
    from app.config import settings_payload

    settings = settings_payload(Settings())
    settings["morning_time"] = "07:00"
    del settings["ai_cap_time"]
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"settings": settings}), encoding="utf-8")
    assert load(path).settings.ai_cap_time == "07:00"


def test_a_removed_text_and_an_own_warning_do_not_break_the_update(tmp_path):
    """Версия 1.0.3 знала warn_countdown, а break_warn_text был без {minutes}. Файл с ними читается, правка остаётся."""
    own = {"warn_countdown": "Осталось {left}", "break_warn_text": "Сохрани всё!"}
    cfg = load(write_config(tmp_path, {"settings": {"break_interval_min": 45}, "texts": own}))
    assert cfg.settings.break_interval_min == 45
    assert cfg.texts["break_warn_text"].format(minutes="5 минут") == "Сохрани всё!"
    assert "warn_countdown" not in cfg.texts
