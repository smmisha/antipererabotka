"""Устойчивость цикла: журнал ошибок, который не пишется, не должен останавливать тики; аварийный режим снимает камеру."""

from types import SimpleNamespace

from app import runtime
from app.failsafe import ErrorThrottle, FailCounter
from app.runtime import Runtime


class Recorder:
    """Записывает вызовы методов по имени."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.calls.append(name)


class FakeRoot:
    def __init__(self):
        self.scheduled = []

    def after(self, ms, func):
        self.scheduled.append((ms, func))


def make_runtime(tmp_path, root=None):
    rt = Runtime.__new__(Runtime)
    rt.root = root or FakeRoot()
    rt.data = tmp_path
    rt._failsafe = FailCounter()
    rt._throttle = ErrorThrottle()
    return rt


def test_loop_schedules_the_next_tick_even_when_the_error_log_cannot_be_written(tmp_path):
    (tmp_path / "error.log").mkdir()  # открыть папку как файл нельзя: настоящий OSError при записи
    root = FakeRoot()
    rt = make_runtime(tmp_path, root)

    def broken_step():
        raise RuntimeError("шаг сломался")

    rt._step = broken_step
    rt._loop()  # исключения наружу быть не должно

    assert root.scheduled == [(runtime.TICK_MS, rt._loop)]


def test_error_log_that_cannot_be_written_is_not_fatal(tmp_path):
    (tmp_path / "error.log").mkdir()
    rt = make_runtime(tmp_path)
    rt._log_error_text("текст ошибки")  # не должно бросать


def test_failsafe_stops_the_camera_as_well_as_the_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.winapi, "keep_awake", lambda on: None)  # реальный вызов трогал бы состояние питания тестового процесса
    rt = make_runtime(tmp_path)
    rt.lock, rt.report, rt.tray, rt.storage, rt.presence = Recorder(), Recorder(), Recorder(), Recorder(), Recorder()
    rt.guard = SimpleNamespace(active=False)
    rt.cfg = SimpleNamespace(texts={"tray_failsafe": "сбой"})
    rt._trip_failsafe()
    assert "stop" in rt.presence.calls
    assert "hide" in rt.lock.calls
