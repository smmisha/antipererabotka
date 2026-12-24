"""Отсчёт перерыва по времени отсутствия у экрана и модуль присутствия без настоящей камеры."""

import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import cv2

from app import presence
from app.config import Settings
from app.core import Core
from app.presence import Presence

START = datetime(2026, 11, 2, 12, 0)
SETTINGS = Settings(break_interval_min=60, break_min_lock_s=300)
STEP_S = 5  # больше MAX_STEP_S в core не даём, иначе время урежется


def start_break():
    core = Core(SETTINGS, START)
    now, ticks, wall = START, 10_000, 1_700_000_000.0
    core.tick(now, 0.0, ticks, wall)  # первый вызов только запоминает отметку времени
    core.active_s = 60 * 60  # час активной работы: перерыв пора показывать на следующем шаге
    now, ticks, wall = advance(core, now, ticks, wall, STEP_S, present=None)
    assert core.break_visible
    return core, now, ticks, wall


def advance(core, now, ticks, wall, seconds, present):
    for _ in range(int(seconds // STEP_S)):
        now += timedelta(seconds=STEP_S)
        ticks += STEP_S * 1000
        wall += STEP_S
        core.tick(now, 0.0, ticks, wall, present=present)
    return now, ticks, wall


def test_countdown_stops_while_person_is_at_screen():
    core, now, ticks, wall = start_break()
    now, ticks, wall = advance(core, now, ticks, wall, 100, present=True)
    assert core.break_wait_left(now) == 300


def test_countdown_runs_while_person_is_away():
    core, now, ticks, wall = start_break()
    now, ticks, wall = advance(core, now, ticks, wall, 100, present=True)
    now, ticks, wall = advance(core, now, ticks, wall, 60, present=False)
    assert core.break_wait_left(now) == 240


def test_unknown_presence_counts_time_as_before():
    core, now, ticks, wall = start_break()
    now, ticks, wall = advance(core, now, ticks, wall, 100, present=None)
    assert core.break_wait_left(now) == 200


def test_water_button_waits_for_time_away_not_wall_clock():
    core, now, ticks, wall = start_break()
    now, ticks, wall = advance(core, now, ticks, wall, 400, present=True)
    assert core.water_drunk(now) == []  # прошло 400 с, но все у экрана
    assert core.break_visible
    now, ticks, wall = advance(core, now, ticks, wall, 300, present=False)
    assert core.water_drunk(now) != []


class FakeCamera:
    def __init__(self):
        self.released = False

    def read(self):
        return True, object()

    def release(self):
        self.released = True


def test_presence_is_unknown_without_camera():
    presence = Presence(open_camera=lambda: None)
    presence.start()
    time.sleep(0.1)
    assert presence.present is None
    presence.stop()


def test_presence_reports_face_and_releases_camera():
    camera = FakeCamera()
    presence = Presence(open_camera=lambda: camera, has_face=lambda frame: True)
    presence.start()
    deadline = time.monotonic() + 2
    while presence.present is not True and time.monotonic() < deadline:
        time.sleep(0.05)
    assert presence.present is True
    presence.stop()
    assert presence.present is None
    assert camera.released


def test_without_camera_presence_is_not_active():
    # Без камеры приложение не считает свою камеру занятой: звонок тогда отменяет перерыв, как обычно.
    presence = Presence(open_camera=lambda: None)
    presence.start()
    deadline = time.monotonic() + 2
    while presence.active and time.monotonic() < deadline:
        time.sleep(0.02)
    assert presence.active is False
    presence.stop()


def test_camera_counts_as_active_until_stop():
    camera = FakeCamera()
    presence = Presence(open_camera=lambda: camera, has_face=lambda frame: False)
    presence.start()
    assert presence.active is True
    presence.stop()
    assert presence.active is False
    assert camera.released


def test_cascade_loads_from_a_cyrillic_path(tmp_path):
    folder = tmp_path / "каскад"
    folder.mkdir()
    copy = folder / presence.CASCADE_NAME
    shutil.copyfile(cv2.data.haarcascades + presence.CASCADE_NAME, copy)
    cascade = presence._load_cascade(str(copy))
    assert cascade is not None and not cascade.empty()


def test_missing_cascade_file_gives_none(tmp_path):
    assert presence._load_cascade(str(tmp_path / "нет.xml")) is None


def test_without_cascade_the_camera_stays_off(monkeypatch):
    monkeypatch.setattr(presence, "_CASCADE", None)
    assert presence._open_camera() is None


def test_module_imports_without_opencv():
    # Без OpenCV приложение запускается, камера просто не включается. Проверяем в отдельном процессе: cv2 в этом прогоне уже загружен.
    code = (
        "import sys\n"
        "sys.modules['cv2'] = None\n"  # импорт cv2 падает, как при неудачной загрузке OpenCV
        "from app import presence\n"
        "assert presence.cv2 is None\n"
        "assert presence._CASCADE is None\n"
        "watcher = presence.Presence()\n"
        "watcher.start()\n"
        "watcher.stop()\n"
        "assert watcher.present is None\n"
    )
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert done.returncode == 0, done.stderr


class SilentCamera(FakeCamera):
    """Камера открылась, а кадров не отдаёт: отказ доступа или камеру отключили во время перерыва."""

    def read(self):
        return False, None


def test_camera_without_frames_is_released(monkeypatch):
    monkeypatch.setattr(presence, "NO_FRAME_S", 0.2, raising=False)  # вместо десяти секунд
    camera = SilentCamera()
    watcher = Presence(open_camera=lambda: camera, has_face=lambda frame: False)
    watcher.start()
    try:
        deadline = time.monotonic() + 2
        while watcher.active and time.monotonic() < deadline:
            time.sleep(0.02)
        assert watcher.active is False
        assert camera.released
    finally:
        watcher.stop()


class BlockingCamera(FakeCamera):
    """read() застревает, пока тест его не отпустит: так ведёт себя камера, которая зависла."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.gate = threading.Event()

    def read(self):
        self.entered.set()
        self.gate.wait(5)
        return True, object()


def test_old_thread_releases_its_camera_after_timed_out_stop(monkeypatch):
    # stop() не дождался застрявшего потока, а новый запуск не должен сбросить флаг старого потока.
    monkeypatch.setattr(presence, "JOIN_S", 0.1, raising=False)
    stuck = BlockingCamera()
    cameras = iter([stuck, FakeCamera()])
    watcher = Presence(open_camera=lambda: next(cameras), has_face=lambda frame: False)
    watcher.start()
    try:
        assert stuck.entered.wait(2)  # поток застрял в read()
        watcher.stop()  # ожидание истекло, поток остался в read()
        watcher.start()  # новый запуск со второй камерой
        stuck.gate.set()  # первый read() вернулся
        deadline = time.monotonic() + 2
        while not stuck.released and time.monotonic() < deadline:
            time.sleep(0.02)
        assert stuck.released
        assert watcher.active
    finally:
        stuck.gate.set()
        watcher.stop()
