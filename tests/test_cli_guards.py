from datetime import datetime

import pytest

from app import __main__ as entry
from app import config
from app.config import Settings, settings_payload
from app.core import Event
from app.storage import Storage


def _must_not_start(*args, **kwargs):
    raise AssertionError("программа дошла до запуска, хотя должна была остановиться в разборе аргументов")


@pytest.fixture
def no_start(monkeypatch, tmp_path):
    """Данные в папке теста, а любой путь запуска (окно, мьютекс, USB-ключ) падает с понятной ошибкой."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for name in ("set_dpi_aware", "set_error_mode", "set_app_id", "single_instance", "register_restart"):
        monkeypatch.setattr(entry.winapi, name, _must_not_start)
    monkeypatch.setattr(entry, "make_usb_key", _must_not_start)
    monkeypatch.setattr(entry.tk, "Tk", _must_not_start)
    return tmp_path


def test_test_key_dir_without_test_exits_with_code_2(no_start, capsys):
    with pytest.raises(SystemExit) as info:
        entry.main(["--test-key-dir", str(no_start / "stick")])
    assert info.value.code == 2
    assert "--test-key-dir работает только вместе с --test" in capsys.readouterr().err


def test_test_key_dir_without_test_does_not_make_a_key(no_start):
    with pytest.raises(SystemExit) as info:
        entry.main(["--make-usb-key", str(no_start / "stick"), "--test-key-dir", str(no_start / "stick")])
    assert info.value.code == 2


def test_test_key_dir_with_test_is_allowed(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    folder = tmp_path / "stick"
    folder.mkdir()
    assert entry.main(["--test", "--test-key-dir", str(folder), "--make-usb-key", str(folder)]) == 0


def test_make_usb_key_takes_the_journal_settings_when_the_file_was_missing(monkeypatch, tmp_path):
    """Файла настроек нет, журнал помнит интервал 60 минут: команда берёт его из журнала, а не умолчание 30 (иначе изменение ждало бы утра)."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    data = config.data_dir(False)
    data.mkdir(parents=True)
    storage = Storage(data / config.DB_NAME)
    storage.log([Event("settings_changed", datetime(2026, 12, 6, 14, 0), {"settings": settings_payload(Settings(break_interval_min=60))})])
    storage.close()
    seen = {}

    def fake_create(target, cfg_path, now, test, *, active=None, language="ru"):
        seen["interval"] = config.load(cfg_path).settings.break_interval_min
        return True, "ok"

    monkeypatch.setattr(entry.usbkey, "create", fake_create)
    assert entry.main(["--make-usb-key", "Z:"]) == 0
    assert seen["interval"] == 60
