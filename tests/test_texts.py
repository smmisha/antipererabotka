"""Тексты на всех языках: один и тот же набор ключей и подстановок, иначе окно упадёт, а блокировка уйдёт в аварийный режим."""

import re
from datetime import date

import pytest

from app.config import BACKGROUNDS, NIGHT_ACTIONS, ONCE_ACTIONS
from app.texts import LANGUAGES, RU, TEXTS


def placeholders(text):
    return sorted(re.findall(r"\{(\w*)\}", text))


def test_every_language_has_a_name_and_texts():
    assert set(LANGUAGES) == set(TEXTS) == {"ru", "uk", "en"}


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_same_keys_and_placeholders_as_russian(language):
    texts = TEXTS[language]
    assert set(texts) == set(RU), set(texts) ^ set(RU)
    for key, text in texts.items():
        assert text.strip(), key
        assert placeholders(text) == placeholders(RU[key]), key


def test_english_has_no_cyrillic_left():
    assert [key for key, text in TEXTS["en"].items() if re.search("[а-яА-ЯёЁ]", text)] == []


def test_ukrainian_has_no_russian_only_letters():
    assert [key for key, text in TEXTS["uk"].items() if re.search("[ыЫъЪэЭёЁ]", text)] == []


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_every_night_action_and_background_has_its_texts(language):
    keys = {f"power_{action}" for action in NIGHT_ACTIONS} | {f"power_info_{action}" for action in NIGHT_ACTIONS}
    keys |= {f"power_failed_{action}" for action in NIGHT_ACTIONS} | {f"power_left_{action}" for action in ("sleep", *ONCE_ACTIONS)}
    keys |= {f"power_reason_{reason}" for reason in ("error", "blocked", "same_boot", "no_resume", "journal")}
    keys |= {f"background_{name}" for name in BACKGROUNDS}
    assert keys - set(TEXTS[language]) == set()


@pytest.mark.parametrize("language", sorted(TEXTS))
def test_the_product_name_in_the_programs_hint_is_the_real_one(language):
    stem = TEXTS[language]["app_name"].rstrip("а")  # в русском и украинском имя стоит в родительном падеже
    assert stem in TEXTS[language]["settings_programs_hint"]


@pytest.mark.parametrize("language, shown", [("ru", "06.12.2026"), ("uk", "06.12.2026"), ("en", "06 Dec 2026")])
def test_dates(language, shown):
    assert date(2026, 12, 6).strftime(TEXTS[language]["date_format"]) == shown
    assert date(2026, 12, 6).strftime(TEXTS[language]["week_date_format"]) == shown[: len(shown) - 5]
