"""Какие программы сейчас используются: микрофон, звук и окно впереди. Чтение Core Audio и окон через ctypes и правило «используется» отдельно от Windows."""

from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass

from . import winapi

SAMPLE_S = 1.0
STALE_S = 5.0  # образца дольше этого не было: занят ли звук, неизвестно
SOUND_S = 5.0  # короткий звук уведомления — ещё не использование
JOIN_S = 1.0  # сколько ждём поток при stop(): зависший вызов Windows поток не отпустит, он завершится вместе с программой

WEBVIEW = "msedgewebview2.exe"
FRAME_HOST = "applicationframehost.exe"  # рамка окна программы из Store, сама программа — дочернее окно
UNKNOWN_NAME = "?"  # запись идёт, а чья — не узнать. Такого имени файла не бывает, с программой из списка не спутать


@dataclass(frozen=True)
class AudioSample:
    capture: frozenset[str]  # имена exe, которые пишут звук. Своего процесса нет, у WebView2 добавлены родители
    playback: frozenset[str]
    at: float  # time.monotonic()


@dataclass(frozen=True)
class Use:
    program: str = ""  # как записано в списке пользователя
    reason: str = ""  # mic, sound, window
    known: bool = True  # False: занят ли звук, неизвестно


# --- Core Audio ---------------------------------------------------------------------------------------------------------

# Свои экземпляры библиотек: argtypes здесь не меняют функции, которыми пользуется winapi.
_ole32 = ctypes.WinDLL("ole32")
_ole32.CoInitializeEx.restype = ctypes.c_long
_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoUninitialize.restype = None
_ole32.CoUninitialize.argtypes = []
_ole32.CoCreateInstance.restype = ctypes.c_long
_ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]


def _guid(text: str) -> ctypes.Array:
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


_CLSID_DEVICE_ENUMERATOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_DEVICE_ENUMERATOR = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_SESSION_MANAGER2 = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_SESSION_CONTROL2 = _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")

_CLSCTX_INPROC_SERVER = 1
_COINIT_MULTITHREADED = 0
_RENDER, _CAPTURE = 0, 1  # EDataFlow
_DEVICE_STATE_ACTIVE = 1
_SESSION_ACTIVE = 1  # AudioSessionStateActive
_S_NO_SINGLE_PROCESS = 0x0889000D  # успех: поток звука у нескольких процессов, номер — того, кто его создал
_E_DEVICE_INVALIDATED = 0x88890004
_E_SERVICE_NOT_RUNNING = 0x88890010

_OUT = ctypes.POINTER(ctypes.c_void_p)


def _method(index: int, name: str, *args) -> Callable[..., int]:
    """Метод COM по номеру в таблице. Номера сверены с mmdeviceapi.h и audiopolicy.h из Windows SDK 10.0.26100."""
    return ctypes.WINFUNCTYPE(ctypes.c_long, *args)(index, name)


_query_interface = _method(0, "QueryInterface", ctypes.c_void_p, _OUT)
_release = _method(2, "Release")
_enum_endpoints = _method(3, "IMMDeviceEnumerator.EnumAudioEndpoints", ctypes.c_int, wintypes.DWORD, _OUT)
_device_count = _method(3, "IMMDeviceCollection.GetCount", ctypes.POINTER(wintypes.UINT))
_device_item = _method(4, "IMMDeviceCollection.Item", wintypes.UINT, _OUT)
_activate = _method(3, "IMMDevice.Activate", ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, _OUT)
_session_enumerator = _method(5, "IAudioSessionManager2.GetSessionEnumerator", _OUT)
_session_count = _method(3, "IAudioSessionEnumerator.GetCount", ctypes.POINTER(ctypes.c_int))
_session_item = _method(4, "IAudioSessionEnumerator.GetSession", ctypes.c_int, _OUT)
_session_state = _method(3, "IAudioSessionControl.GetState", ctypes.POINTER(ctypes.c_int))
_session_pid = _method(14, "IAudioSessionControl2.GetProcessId", ctypes.POINTER(wintypes.DWORD))


class AudioError(OSError):
    """Отказ Core Audio. Код важен: служба не запущена и пропавшее устройство — не ошибка."""

    def __init__(self, what: str, hr: int) -> None:
        self.code = hr & 0xFFFFFFFF
        super().__init__(f"Core Audio: {what} вернул 0x{self.code:08X}")


def _check(hr: int, what: str) -> int:
    """Отказ — только отрицательный HRESULT: у успеха бывают и ненулевые коды."""
    if hr < 0:
        raise AudioError(what, hr)
    return hr


@contextmanager
def _owned(what: str, fill: Callable[..., int]) -> Iterator[ctypes.c_void_p]:
    """Указатель COM, который отпускается при любом исходе."""
    pointer = ctypes.c_void_p()
    try:
        _check(fill(ctypes.byref(pointer)), what)
        yield pointer
    finally:
        if pointer:
            _release(pointer)


@contextmanager
def _skip_vanished() -> Iterator[None]:
    """Наушники отключили во время чтения: пропускаем одно устройство. Любая другая ошибка делает неизвестным весь образец —
    иначе идущий звонок выглядел бы как свободный микрофон."""
    try:
        yield
    except AudioError as exc:
        if exc.code != _E_DEVICE_INVALIDATED:
            raise


def _active_pids(enumerator: ctypes.c_void_p, flow: int) -> dict[int, bool]:
    """PID процессов с идущим звуком. Значение True — звук у нескольких процессов сразу."""
    pids: dict[int, bool] = {}
    with _owned("EnumAudioEndpoints", lambda out: _enum_endpoints(enumerator, flow, _DEVICE_STATE_ACTIVE, out)) as devices:
        count = wintypes.UINT()
        _check(_device_count(devices, ctypes.byref(count)), "IMMDeviceCollection.GetCount")
        for i in range(count.value):
            with _skip_vanished(), _owned("Item", lambda out, i=i: _device_item(devices, i, out)) as device:
                _device_pids(device, pids)
    return pids


def _device_pids(device: ctypes.c_void_p, pids: dict[int, bool]) -> None:
    with (
        _owned("Activate", lambda out: _activate(device, _IID_SESSION_MANAGER2, _CLSCTX_INPROC_SERVER, None, out)) as manager,
        _owned("GetSessionEnumerator", lambda out: _session_enumerator(manager, out)) as sessions,
    ):
        count = ctypes.c_int()
        _check(_session_count(sessions, ctypes.byref(count)), "IAudioSessionEnumerator.GetCount")
        for i in range(count.value):
            with _skip_vanished(), _owned("GetSession", lambda out, i=i: _session_item(sessions, i, out)) as session:
                state = ctypes.c_int()
                _check(_session_state(session, ctypes.byref(state)), "GetState")
                if state.value != _SESSION_ACTIVE:
                    continue
                with _owned("QueryInterface", lambda out: _query_interface(session, _IID_SESSION_CONTROL2, out)) as control:
                    pid = wintypes.DWORD()
                    shared = _check(_session_pid(control, ctypes.byref(pid)), "GetProcessId") == _S_NO_SINGLE_PROCESS
                    pids[pid.value] = pids.get(pid.value, False) or shared


class _Processes:
    """Имена процессов на один опрос. Полный список дорог, поэтому читаем его, только если без него не обойтись."""

    def __init__(self) -> None:
        self._table: dict[int, winapi.Process] | None = None

    @property
    def table(self) -> dict[int, winapi.Process]:
        if self._table is None:
            self._table = winapi.processes()
        return self._table

    def name(self, pid: int) -> str:
        name = winapi.process_name(pid)
        if not name and pid in self.table:  # защищённый процесс открыть нельзя, но в списке его имя есть
            name = self.table[pid].name
        return name


def _with_hosts(pid: int, processes: _Processes) -> list[str]:
    """Имя процесса. Для WebView2 дальше идут родители до первой обычной программы: звук и окно на самом деле её."""
    name = processes.name(pid)
    if name.lower() != WEBVIEW:
        return [name] if name else []
    names = [name]
    table = processes.table
    child = _parent(table, table.get(pid))
    while child is not None:
        names.append(child.name)
        if child.name.lower() != WEBVIEW:
            break
        child = _parent(table, child)
    return names


def _parent(table: dict[int, winapi.Process], child: winapi.Process | None) -> winapi.Process | None:
    """Родитель создан раньше потомка. Иначе прежний родитель завершился, а его номер достался чужому процессу."""
    parent = table.get(child.parent) if child is not None else None
    return parent if parent is not None and parent.name and parent.created < child.created else None


def _names(pids: dict[int, bool], processes: _Processes, own: int) -> frozenset[str]:
    names: set[str] = set()
    for pid, shared in pids.items():
        if pid in (0, own):  # 0 — системные звуки
            continue
        found = _with_hosts(pid, processes)
        if not found and shared:
            found = [UNKNOWN_NAME]  # создатель завершился, а звук идёт у других процессов: молча терять его нельзя
        names.update(found)
    return frozenset(names)


def read_audio() -> AudioSample:
    """Один образец. COM в этом потоке уже инициализирован. Ошибка — исключение: пустой образец значит «звука точно нет»."""
    try:
        with _owned("CoCreateInstance", _create_enumerator) as enumerator:
            capture, playback = _active_pids(enumerator, _CAPTURE), _active_pids(enumerator, _RENDER)
    except AudioError as exc:
        if exc.code != _E_SERVICE_NOT_RUNNING:
            raise
        capture, playback = {}, {}  # служба звука не запущена: потоков нет ни у кого
    processes, own = _Processes(), os.getpid()
    return AudioSample(_names(capture, processes, own), _names(playback, processes, own), time.monotonic())


def _create_enumerator(out) -> int:
    return _ole32.CoCreateInstance(_CLSID_DEVICE_ENUMERATOR, None, _CLSCTX_INPROC_SERVER, _IID_DEVICE_ENUMERATOR, out)


class AudioWatch:
    """Опрос звука раз в секунду в своём потоке: зависший вызов Windows не остановит окно блокировки и ввод кода."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._first = threading.Event()
        self._sample: AudioSample | None = None
        self.error = ""  # причина последней неудачи для error.log, пустая строка — последний образец получен

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        # События на каждый запуск: зависший прежний поток, если очнётся, увидит свою остановку и ничего не запишет.
        self._stop, self._first = threading.Event(), threading.Event()
        self._sample, self.error = None, ""
        self._thread = threading.Thread(target=self._run, args=(self._stop, self._first), name="audio-watch", daemon=True)
        self._thread.start()

    def wait_first(self, timeout_s: float = 2.0) -> None:
        """Ждёт первую попытку, удачную или нет."""
        if self._thread is not None:
            self._first.wait(timeout_s)

    def wait_fresh(self, timeout_s: float = 2.0) -> None:
        """После сна компьютера ждёт новый образец вместо устаревшего, но не дольше timeout_s."""
        end = time.monotonic() + timeout_s
        while self.latest() is None and not self.error and time.monotonic() < end:
            time.sleep(0.02)

    def latest(self) -> AudioSample | None:
        """None — образца нет или он старше STALE_S."""
        sample = self._sample
        return sample if sample is not None and time.monotonic() - sample.at <= STALE_S else None

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(JOIN_S)
        self._thread = None
        self._sample = None

    def _run(self, stop: threading.Event, first: threading.Event) -> None:
        ready = False
        try:
            while not stop.is_set():
                sample, error = None, ""
                try:
                    if not ready:
                        _check(_ole32.CoInitializeEx(None, _COINIT_MULTITHREADED), "CoInitializeEx")
                        ready = True
                    sample = read_audio()
                except Exception as exc:  # поток не должен умереть: через секунду пробуем снова, а пока образец стареет
                    error = f"{type(exc).__name__}: {exc}"
                if stop.is_set():
                    break
                self.error = error
                if sample is not None:
                    self._sample = sample
                first.set()
                stop.wait(SAMPLE_S)
        finally:
            first.set()
            if ready:
                _ole32.CoUninitialize()


# --- Правило «используется» ---------------------------------------------------------------------------------------------


class UseWatch:
    """Используется ли программа из списка. Windows не вызывает."""

    def __init__(self) -> None:
        self._since: dict[str, float] | None = None  # с какого времени играет каждая программа. None — образцов ещё не было

    def observe(
        self, mono: float, allowed: tuple[str, ...], sample: AudioSample | None, front: str, idle_s: float, gap_s: float, locked: bool
    ) -> Use:
        if sample is not None and mono - sample.at > STALE_S:
            sample = None
        capture: set[str] = set()
        sounding: set[str] = set()
        if sample is not None:
            capture = {name.lower() for name in sample.capture}
            sounding = self._sounding(sample)
        window = "" if locked or idle_s >= gap_s else front.lower()  # под блокировкой окно впереди мигало бы вместе с ней
        known = sample is not None
        for reason, names in (("mic", capture), ("sound", sounding), ("window", {window} - {""})):
            for program in allowed:
                if program.lower() in names:
                    return Use(program, reason, known)
        return Use(known=known)

    def _sounding(self, sample: AudioSample) -> set[str]:
        """Кто играет не меньше SOUND_S. Считаем все программы, не только из списка: добавленная днём уже может играть."""
        names = {name.lower() for name in sample.playback}
        if self._since is None:  # первый образец: сколько звук уже идёт, не узнать, поэтому верим сразу
            self._since = dict.fromkeys(names, float("-inf"))
        else:
            self._since = {name: self._since.get(name, sample.at) for name in names}
        return {name for name, since in self._since.items() if sample.at - since >= SOUND_S}


# --- Окна ---------------------------------------------------------------------------------------------------------------

MIN_WINDOW = (200, 100)
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x80
_DWMWA_CLOAKED = 14

_user32 = ctypes.WinDLL("user32")
_dwmapi = ctypes.WinDLL("dwmapi")
_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetForegroundWindow.argtypes = []
_user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]
_user32.EnumChildWindows.argtypes = [wintypes.HWND, _ENUMPROC, wintypes.LPARAM]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.GetWindowLongW.restype = wintypes.LONG
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _child_pids(hwnd: int) -> list[int]:
    pids: list[int] = []

    def collect(child, _):
        pids.append(_window_pid(child))
        return True

    _user32.EnumChildWindows(hwnd, _ENUMPROC(collect), 0)
    return pids


def _top_windows() -> list[int]:
    windows: list[int] = []

    def collect(hwnd, _):
        windows.append(hwnd)
        return True

    _user32.EnumWindows(_ENUMPROC(collect), 0)
    return windows


def _window_program(hwnd: int, processes: _Processes) -> str:
    """Имя программы окна: у рамки Store — программа внутри неё, у WebView2 — та, что его запустила. Пусто — своё окно или не узнать."""
    pid, own = _window_pid(hwnd), os.getpid()
    if pid in (0, own):
        return ""
    if processes.name(pid).lower() == FRAME_HOST:
        pid = next((child for child in _child_pids(hwnd) if child not in (0, own, pid)), 0)
        if not pid:
            return ""
    names = _with_hosts(pid, processes)
    return names[-1] if names else ""


def _is_real(hwnd: int) -> bool:
    """Окно, которое человек видит сам: не скрытое, не панель инструментов и не служебное малого размера. Свёрнутое тоже считается."""
    if not _user32.IsWindowVisible(hwnd) or _user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
        return False
    cloaked = wintypes.DWORD()
    if _dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
        return False
    if _user32.IsIconic(hwnd):  # у свёрнутого окна GetWindowRect даёт размер заглушки за краем экрана
        place = _WINDOWPLACEMENT(length=ctypes.sizeof(_WINDOWPLACEMENT))
        if not _user32.GetWindowPlacement(hwnd, ctypes.byref(place)):
            return False
        rect = place.rcNormalPosition
    else:
        rect = wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
    return rect.right - rect.left >= MIN_WINDOW[0] and rect.bottom - rect.top >= MIN_WINDOW[1]


def front_name() -> str:
    """Имя exe программы, чьё окно впереди. Пусто — окна нет, оно своё или узнать не удалось."""
    hwnd = _user32.GetForegroundWindow()
    return _window_program(hwnd, _Processes()) if hwnd else ""


def running() -> list[str]:
    """Имена exe программ с настоящим окном, по алфавиту и без повторов."""
    processes = _Processes()
    names = {name.lower(): name for name in (_window_program(hwnd, processes) for hwnd in _top_windows() if _is_real(hwnd)) if name}
    return [names[key] for key in sorted(names)]
