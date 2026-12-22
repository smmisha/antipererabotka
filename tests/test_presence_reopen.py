"""Присутствие после обрыва камеры: повторное открытие не раньше REOPEN_S, второго потока нет, stop() ставит точку.

Время подменяем только в модуле presence, камера и кадры — фейки. Окон и реальной камеры нет.
"""

import threading
import time

from app import presence
from app.presence import Presence


class FakeCamera:
    def __init__(self):
        self.released = False

    def read(self):
        return True, object()  # кадры идут: поток живёт, пока его не остановят

    def release(self):
        self.released = True


class SilentCamera(FakeCamera):
    """Камера открылась, кадров не отдаёт. Каждый read() сдвигает общие часы на секунду."""

    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    def read(self):
        self.clock.now += 1.0
        return False, None


class FakeClock:
    """Часы модуля presence: там время читается только через monotonic()."""

    def __init__(self, now=1000.0):
        self.now = now

    def monotonic(self):
        return self.now


def use_fake_clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(presence, "time", clock)  # подменяем часы только в модуле presence
    monkeypatch.setattr(presence, "FRAME_PAUSE_S", 0.0)  # без паузы между кадрами: тест быстрый
    return clock


def live_camera_threads():
    return {t for t in threading.enumerate() if t.name == "presence" and t.is_alive()}


def test_silent_camera_is_reopened_only_after_reopen_interval(monkeypatch):
    clock = use_fake_clock(monkeypatch)
    cameras = []

    def open_camera():
        cameras.append(SilentCamera(clock))
        return cameras[-1]

    watcher = Presence(open_camera=open_camera, has_face=lambda frame: False)
    first = clock.now
    watcher.start()  # первая попытка
    watcher._thread.join(2)  # кадров нет дольше NO_FRAME_S: поток завершился, камера освобождена
    assert watcher.active is False
    assert cameras[0].released

    clock.now = first + 11
    watcher.start()  # 11 с от попытки: камеру не открываем
    clock.now = first + 29.9
    watcher.start()  # 29,9 с: всё ещё рано
    assert len(cameras) == 1

    clock.now = first + 30.0
    watcher.start()  # 30 с от попытки: открываем снова
    watcher._thread.join(2)
    assert len(cameras) == 2
    assert cameras[1].released
    watcher.stop()


def test_stop_ends_the_retries_and_next_break_opens_at_once(monkeypatch):
    clock = use_fake_clock(monkeypatch)
    cameras = []

    def open_camera():
        cameras.append(SilentCamera(clock))
        return cameras[-1]

    watcher = Presence(open_camera=open_camera, has_face=lambda frame: False)
    watcher.start()
    watcher._thread.join(2)  # первая попытка без кадров закончилась
    watcher.stop()  # конец перерыва
    clock.now += 5  # меньше REOPEN_S: без сброса старого потока в stop() здесь камера бы не открылась
    assert len(cameras) == 1
    assert watcher.present is None

    watcher.start()  # следующий перерыв: камера открывается сразу, а не через REOPEN_S
    watcher._thread.join(2)
    assert len(cameras) == 2
    assert cameras[1].released
    watcher.stop()


def test_reopen_never_runs_two_camera_threads(monkeypatch):
    clock = use_fake_clock(monkeypatch)
    cameras = iter([SilentCamera(clock), FakeCamera()])  # первая попытка без кадров, вторая с кадрами
    watcher = Presence(open_camera=lambda: next(cameras), has_face=lambda frame: False)
    before = live_camera_threads()

    watcher.start()
    watcher._thread.join(2)  # первая попытка закончилась
    clock.now += 30
    watcher.start()  # вторая попытка: кадры идут, поток живёт до stop()
    try:
        assert len(live_camera_threads() - before) == 1
        watcher.start()  # поток работает: второй не запускаем
        watcher.start()
        assert len(live_camera_threads() - before) == 1
    finally:
        watcher.stop()
    assert live_camera_threads() - before == set()


def test_missing_camera_is_tried_again_after_reopen_interval(monkeypatch):
    clock = use_fake_clock(monkeypatch)
    attempts = []
    camera = FakeCamera()

    def open_camera():
        attempts.append(clock.now)
        return None if len(attempts) == 1 else camera  # сначала камеры нет, потом её подключили

    watcher = Presence(open_camera=open_camera, has_face=lambda frame: True)
    first = clock.now
    watcher.start()
    watcher._thread.join(2)  # камеры нет: попытка закончилась сразу
    assert len(attempts) == 1
    assert watcher.active is False

    clock.now = first + 29.9
    watcher.start()
    assert len(attempts) == 1

    clock.now = first + 30.0
    watcher.start()
    deadline = time.monotonic() + 2  # реальное время: камеру открывает поток
    while len(attempts) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        assert len(attempts) == 2
        assert watcher.active is True
    finally:
        watcher.stop()
