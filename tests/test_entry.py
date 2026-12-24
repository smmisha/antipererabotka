"""Точка входа: что считать первым запуском и что делать, если журнал не открылся."""

from datetime import datetime

from app.__main__ import is_first_run, open_storage
from app.core import Event
from app.storage import Storage


def test_first_run_needs_a_new_file_and_an_empty_journal(tmp_path):
    storage = Storage(tmp_path / "journal.sqlite3")
    assert is_first_run(cfg_existed=False, storage=storage) is True
    assert is_first_run(cfg_existed=True, storage=storage) is False


def test_deleted_config_after_a_previous_run_is_not_a_first_run(tmp_path):
    """Файл настроек удалили, журнал помнит прошлый запуск: первая настройка снова открыла бы обход ночи."""
    storage = Storage(tmp_path / "journal.sqlite3")
    storage.log([Event("app_start", datetime(2026, 12, 5, 9, 0))])
    assert storage.has_history() is True
    assert is_first_run(cfg_existed=False, storage=storage) is False


def test_damaged_journal_falls_back_to_memory_and_the_reason_is_written(tmp_path):
    path = tmp_path / "journal.sqlite3"
    path.write_bytes(b"this is not a database" * 50)
    storage = open_storage(path)
    storage.log([Event("app_start", datetime(2026, 12, 6, 1, 0))])  # программа работает и без журнала на диске
    assert storage.has_history() is True
    assert "журнал" in (tmp_path / "error.log").read_text(encoding="utf-8").lower()


def test_healthy_journal_is_opened_as_is(tmp_path):
    storage = open_storage(tmp_path / "journal.sqlite3")
    storage.log([Event("app_start", datetime(2026, 12, 6, 1, 0))])
    storage.close()
    assert Storage(tmp_path / "journal.sqlite3").has_history() is True
    assert not (tmp_path / "error.log").exists()
