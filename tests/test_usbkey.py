"""Запись USB-ключа: общая для окна настроек и команды --make-usb-key."""

from datetime import datetime

import pytest

from app import config, usbkey, winapi
from app.__main__ import main
from app.config import Config, Settings
from app.core import key_matches
from app.texts import EN, RU

DAY = datetime(2026, 12, 6, 14, 0)
NIGHT = datetime(2026, 12, 6, 3, 0)


@pytest.fixture
def stick(tmp_path):
    folder = tmp_path / "stick"
    folder.mkdir()
    return folder, tmp_path / "data" / config.CONFIG_NAME


@pytest.fixture
def drive_z(monkeypatch):
    """Съёмный диск Z: без настоящей флешки: что на него записали."""
    written = []
    monkeypatch.setattr(winapi, "removable_roots", lambda extra: {"Z:\\"})
    monkeypatch.setattr(winapi, "write_key", lambda root, secret: written.append((root, secret)))
    return written


def test_key_is_written_and_its_hash_saved(stick):
    folder, cfg_path = stick
    done, message = usbkey.create(str(folder), cfg_path, DAY, True)
    assert done, message
    assert key_matches((folder / winapi.KEY_FILE).read_text(encoding="utf-8"), config.load(cfg_path).usb_key_sha256)
    assert str(folder / winapi.KEY_FILE) in message


def test_failed_write_keeps_the_old_key_on_the_stick(tmp_path, monkeypatch):
    """Сбой при записи (флешку вынули, данные не дописались) не трогает прежний ключ: он остаётся на флешке, временного файла не остаётся."""
    (tmp_path / winapi.KEY_FILE).write_text("old-key\n", encoding="utf-8")

    def failing_fsync(fd):
        raise OSError("флешку вынули")

    monkeypatch.setattr(winapi.os, "fsync", failing_fsync)
    with pytest.raises(OSError):
        winapi.write_key(str(tmp_path), "new-key")
    assert (tmp_path / winapi.KEY_FILE).read_text(encoding="utf-8") == "old-key\n"
    assert not (tmp_path / (winapi.KEY_FILE + ".tmp")).exists()


def test_drive_letter_in_normal_mode(tmp_path, drive_z):
    done, message = usbkey.create("z:", tmp_path / config.CONFIG_NAME, DAY, False)
    assert done, message
    assert [root for root, _ in drive_z] == ["Z:\\"]
    assert message == RU["usb_done"].format(path="Z:\\" + winapi.KEY_FILE)


def test_no_key_at_night_by_the_active_schedule(tmp_path, drive_z):
    """В файле отбой уже перенесён на 05:00, но до утра действует прежнее расписание."""
    cfg_path = tmp_path / config.CONFIG_NAME
    later = Settings(report_time="04:45", reminder_time="04:55", night_time="05:00", ai_cap_time="07:00")
    config.save(cfg_path, Config(settings=later))
    done, message = usbkey.create("Z:", cfg_path, NIGHT, False, active=Settings())
    assert (done, message) == (False, RU["usb_night"].format(report="01:45", morning="08:00"))
    assert drive_z == []


def test_no_key_while_the_file_has_no_way_out(stick):
    """Файл без выхода ночью (отредактирован руками): ключ не создаём и файл не трогаем, пока его не поправят."""
    folder, cfg_path = stick
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text('{"settings": {"emergency_unlocks_per_night": 0}}', encoding="utf-8")
    before = cfg_path.read_bytes()
    done, message = usbkey.create(str(folder), cfg_path, DAY, True)
    assert done is False
    assert "emergency_unlocks_per_night" in message
    assert not (folder / winapi.KEY_FILE).exists()
    assert cfg_path.read_bytes() == before


def test_only_removable_drives(tmp_path, monkeypatch):
    monkeypatch.setattr(winapi, "removable_roots", lambda extra: set())
    done, message = usbkey.create("c:\\", tmp_path / config.CONFIG_NAME, DAY, False)
    assert (done, message) == (False, RU["usb_not_removable"].format(drive="C:\\"))


def test_folder_counts_as_a_drive_only_in_test_mode(tmp_path):
    done, message = usbkey.create(str(tmp_path), tmp_path / config.CONFIG_NAME, DAY, False)
    assert (done, message) == (False, RU["usb_need_letter"])
    assert not (tmp_path / winapi.KEY_FILE).exists()


def test_write_error_keeps_the_old_key(tmp_path, monkeypatch):
    cfg_path = tmp_path / config.CONFIG_NAME
    config.save(cfg_path, Config(usb_key_sha256="прежний"))
    monkeypatch.setattr(winapi, "removable_roots", lambda extra: {"Z:\\"})

    def protected(root, secret):
        raise PermissionError("защита от записи")

    monkeypatch.setattr(winapi, "write_key", protected)
    done, message = usbkey.create("Z:", cfg_path, DAY, False)
    assert not done and "защита от записи" in message
    assert config.load(cfg_path).usb_key_sha256 == "прежний"


def test_message_in_the_language_of_the_settings_file(stick):
    folder, cfg_path = stick
    done, message = usbkey.create(str(folder), cfg_path, DAY, True, language="en")
    assert done
    assert message == EN["usb_done"].format(path=str(folder / winapi.KEY_FILE))


def test_broken_settings_file_is_not_touched(stick):
    folder, cfg_path = stick
    cfg_path.parent.mkdir()
    cfg_path.write_text("{", encoding="utf-8")
    done, message = usbkey.create(str(folder), cfg_path, DAY, True)
    assert not done and "config.json" in message
    assert cfg_path.read_text(encoding="utf-8") == "{"
    assert not (folder / winapi.KEY_FILE).exists()


def test_settings_file_failure_leaves_the_stick_alone(tmp_path, monkeypatch, drive_z):
    """Раньше флешка писалась первой: сбой файла настроек оставлял новый ключ на флешке при прежнем отпечатке в файле."""
    cfg_path = tmp_path / config.CONFIG_NAME
    config.save(cfg_path, Config(usb_key_sha256="прежний"))

    def failing_save(path, cfg):
        raise PermissionError("файл занят")

    monkeypatch.setattr(config, "save", failing_save)
    done, message = usbkey.create("Z:", cfg_path, DAY, False)
    assert not done and "файл занят" in message
    assert drive_z == []  # флешка не тронута
    assert config.load(cfg_path).usb_key_sha256 == "прежний"


def test_command_line_makes_the_same_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    folder = tmp_path / "stick"
    folder.mkdir()
    assert main(["--test", "--make-usb-key", str(folder)]) == 0
    saved = config.load(config.data_dir(True) / config.CONFIG_NAME)
    assert key_matches((folder / winapi.KEY_FILE).read_text(encoding="utf-8"), saved.usb_key_sha256)
    assert str(folder) in capsys.readouterr().out
