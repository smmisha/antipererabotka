"""Присутствие у экрана во время перерыва: лицо в кадре обычной веб-камеры. Кадры живут только в памяти и нигде не сохраняются.

present: True — человек у экрана, False — лица нет в кадре, None — неизвестно (камеры нет или кадров давно не было).
None не блокирует отсчёт: при неизвестном присутствии перерыв идёт по времени, как без камеры.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # до cv2: numpy резервирует память под каждый поток OpenBLAS, а он здесь не нужен
try:
    import cv2
except (ImportError, OSError):  # OpenCV не загрузился: приложение запускается без камеры, присутствие неизвестно
    cv2 = None

CAMERA_INDEXES = (0, 1, 2)
STALE_S = 3.0  # кадров дольше этого не было: присутствие неизвестно
FRAME_PAUSE_S = 0.2  # около пяти кадров в секунду достаточно, камера и процессор меньше нагружаются
NO_FRAME_S = 10.0  # камера открыта, а кадров дольше этого нет: поток завершается и камера освобождается
REOPEN_S = 30.0  # после обрыва (кадров нет или камеры нет) новая попытка открыть камеру не раньше, чем через столько секунд от прошлой
JOIN_S = 3.0  # сколько ждём поток при stop(); застрявший поток работает со своим флагом и сам завершится
CASCADE_NAME = "haarcascade_frontalface_default.xml"


def _load_cascade(path: str) -> cv2.CascadeClassifier | None:
    """Классификатор лиц или None. OpenCV открывает файл ANSI-путём: с кириллицей в пути классификатор пустой,
    поэтому XML читаем Python-ом (он открывает пути в Unicode) и отдаём OpenCV текстом из памяти."""
    cascade = cv2.CascadeClassifier()
    try:
        with open(path, encoding="utf-8") as fh:
            storage = cv2.FileStorage(fh.read(), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        try:
            cascade.read(storage.getFirstTopLevelNode())
        finally:
            storage.release()
    except (OSError, ValueError, cv2.error):
        try:
            cascade = cv2.CascadeClassifier(path)  # запасной путь: на обычном пути OpenCV откроет файл сам
        except cv2.error:
            return None
    return None if cascade.empty() else cascade


_CASCADE = _load_cascade(cv2.data.haarcascades + CASCADE_NAME) if cv2 is not None else None  # None: классификатор не загрузился, приложение запускается


def _open_camera() -> cv2.VideoCapture | None:
    if _CASCADE is None:
        return None  # без классификатора лица не найти: камеру не включаем, присутствие остаётся неизвестным
    for index in CAMERA_INDEXES:
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
        cap.release()
    return None


def _has_face(frame) -> bool:
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    return len(_CASCADE.detectMultiScale(grey, 1.2, 5, minSize=(80, 80))) > 0


class Presence:
    def __init__(
        self,
        open_camera: Callable[[], cv2.VideoCapture | None] = _open_camera,
        has_face: Callable[[object], bool] = _has_face,
    ) -> None:
        self._open = open_camera
        self._has_face = has_face
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._face = False
        self._seen_at = 0.0  # когда в последний раз разобрали кадр (time.monotonic)
        self._started_at = 0.0  # когда запущен последний поток (time.monotonic): от этого отсчитывается REOPEN_S

    @property
    def active(self) -> bool:
        # Камера открыта или открывается. Без камеры поток сразу завершается, и звонок учитывается как обычно.
        return self._thread is not None and self._thread.is_alive()

    @property
    def present(self) -> bool | None:
        with self._lock:
            if self._thread is None or time.monotonic() - self._seen_at > STALE_S:
                return None
            return self._face

    def start(self) -> None:
        if self._thread is not None:
            # Поток работает — ничего не делаем. Поток завершился (кадров не было или камеры нет) — камеру откроем снова,
            # но не раньше REOPEN_S от прошлой попытки: start() вызывается на каждом тике перерыва.
            if self._thread.is_alive() or time.monotonic() - self._started_at < REOPEN_S:
                return
        self._stop = threading.Event()  # флаг на каждый запуск: старый поток, которого stop не дождался, его не сбросит
        self._started_at = time.monotonic()
        self._thread = threading.Thread(target=self._run, args=(self._stop,), name="presence", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(JOIN_S)
        self._thread = None
        with self._lock:
            self._face = False
            self._seen_at = 0.0

    def _run(self, stop: threading.Event) -> None:
        cap = self._open()
        if cap is None:
            return  # камеры нет: present остаётся None, отсчёт идёт по времени
        last_frame = time.monotonic()  # от открытия камеры, дальше от последнего удачного кадра
        try:
            while not stop.is_set():
                if time.monotonic() - last_frame > NO_FRAME_S:
                    break  # камера открыта, а кадров нет: поток завершается, active станет False, звонки снова учитываются; start() откроет камеру снова, но не раньше REOPEN_S от запуска этого потока
                ok, frame = cap.read()
                if stop.is_set():
                    break  # остановка этого запуска уже объявлена: кадр в общее состояние не пишем
                if ok:
                    last_frame = time.monotonic()
                    face = self._has_face(frame)
                    with self._lock:
                        self._face = face
                        self._seen_at = time.monotonic()
                stop.wait(FRAME_PAUSE_S)
        finally:
            cap.release()
