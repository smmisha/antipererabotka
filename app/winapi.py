"""Windows через ctypes и реестр: простой, мониторы, клавиатурный хук, сон, гибернация, выключение, mutex, съёмные диски, звонок, медиа и процессы ИИ."""

from __future__ import annotations

import ctypes
import os
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from . import ai_watch

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
ntdll.NtQuerySystemInformation.restype = ctypes.c_long
ntdll.NtQuerySystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]

KEY_FILE = "antipererabotka.key"
CONSENT_STORE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
CALL_IGNORED_APPS = ("discord",)  # Дискорд звонком не считаем: голосовые каналы не срывают перерыв (имя раздела в журнале доступа)
DRIVE_REMOVABLE = 2
ERROR_ALREADY_EXISTS = 183
WH_KEYBOARD_LL = 13
WM_QUIT = 0x0012
TIME_ZONE_ID_INVALID = 0xFFFFFFFF
UI_LANGUAGES = {0x19: "ru", 0x22: "uk"}  # основной язык интерфейса Windows; для остальных английский
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
LLKHF_ALTDOWN = 0x20
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_F4 = 0x73
VK_CONTROL = 0x11
VK_LWIN = 0x5B
VK_RWIN = 0x5C

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
)

kernel32.GetTickCount64.restype = ctypes.c_ulonglong
kernel32.GetModuleHandleW.restype = wintypes.HANDLE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.GetDriveTypeW.restype = wintypes.UINT
kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD
kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.GetUserDefaultUILanguage.restype = wintypes.WORD
kernel32.GetVolumeInformationW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPWSTR, wintypes.DWORD
]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HANDLE, wintypes.DWORD]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
SPI_GETWORKAREA = 0x30
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WM_MOUSEACTIVATE = 0x21
WM_NCDESTROY = 0x82
MA_NOACTIVATE = 3
WDA_EXCLUDEFROMCAPTURE = 0x11
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
powrprof.IsPwrSuspendAllowed.restype = wintypes.BOOLEAN  # один байт: без restype в ответ попал бы мусор из старших
powrprof.IsPwrSuspendAllowed.argtypes = []
powrprof.SetSuspendState.restype = wintypes.BOOLEAN
powrprof.SetSuspendState.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
powrprof.IsPwrHibernateAllowed.restype = wintypes.BOOLEAN
powrprof.IsPwrHibernateAllowed.argtypes = []
kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.GetCurrentProcess.argtypes = []
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.SetProcessShutdownParameters.restype = wintypes.BOOL
kernel32.SetProcessShutdownParameters.argtypes = [wintypes.DWORD, wintypes.DWORD]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _TOKEN_PRIVILEGES(ctypes.Structure):  # TOKEN_PRIVILEGES с одной привилегией
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", _LUID), ("Attributes", wintypes.DWORD)]


advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
advapi32.AdjustTokenPrivileges.argtypes = [
    wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES), wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID
]
advapi32.InitiateShutdownW.restype = wintypes.DWORD
advapi32.InitiateShutdownW.argtypes = [wintypes.LPWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _SYSTEMTIME(ctypes.Structure):
    _fields_ = [(name, wintypes.WORD) for name in ("year", "month", "weekday", "day", "hour", "minute", "second", "ms")]


class _TIME_ZONE(ctypes.Structure):  # DYNAMIC_TIME_ZONE_INFORMATION
    _fields_ = [
        ("Bias", wintypes.LONG),
        ("StandardName", wintypes.WCHAR * 32),
        ("StandardDate", _SYSTEMTIME),
        ("StandardBias", wintypes.LONG),
        ("DaylightName", wintypes.WCHAR * 32),
        ("DaylightDate", _SYSTEMTIME),
        ("DaylightBias", wintypes.LONG),
        ("TimeZoneKeyName", wintypes.WCHAR * 128),
        ("DynamicDaylightTimeDisabled", ctypes.c_ubyte),
    ]


kernel32.GetDynamicTimeZoneInformation.restype = wintypes.DWORD
kernel32.GetDynamicTimeZoneInformation.argtypes = [ctypes.POINTER(_TIME_ZONE)]
kernel32.SystemTimeToTzSpecificLocalTimeEx.restype = wintypes.BOOL
kernel32.SystemTimeToTzSpecificLocalTimeEx.argtypes = [ctypes.POINTER(_TIME_ZONE), ctypes.POINTER(_SYSTEMTIME), ctypes.POINTER(_SYSTEMTIME)]

SEM_FAILCRITICALERRORS = 0x0001
SEM_NOOPENFILEERRORBOX = 0x8000
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
_awake = False


def keep_awake(on: bool) -> bool:
    """Пока идёт режим «ИИ» или выбрано «Не выключать», Windows сама не уходит в сон. Экран гасить не запрещаем: ES_DISPLAY_REQUIRED
    не ставим. False — Windows отказала: состояние не запоминаем, следующий вызов попробует снова. Запрет принадлежит потоку,
    поэтому включать и снимать его надо из одного потока."""
    global _awake
    if on == _awake:
        return True
    ctypes.set_last_error(0)  # иначе за код отказа приняли бы чужую старую ошибку
    if not kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)):
        return False
    _awake = on
    return True


def set_error_mode() -> None:
    """Пустой картридер или флешка без носителя не должны открывать системное окно «Нет диска»."""
    kernel32.SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX)


def set_dpi_aware() -> None:
    """Иначе на мониторах с масштабированием окна блокировки ложатся криво."""
    try:
        shcore.SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        user32.SetProcessDPIAware()


APP_USER_MODEL_ID = "Antipererabotka.Overwork"  # по нему Windows группирует окна и берёт значок для панели задач
APPMODEL_ERROR_NO_PACKAGE = 15700  # GetCurrentPackageFullName: процесс запущен не из пакета MSIX


def is_packaged() -> bool:
    """Программа запущена из пакета MSIX: у пакета свои идентичность и папка данных."""
    length = wintypes.UINT(0)
    return kernel32.GetCurrentPackageFullName(ctypes.byref(length), None) != APPMODEL_ERROR_NO_PACKAGE


def set_app_id() -> None:
    """Свой AppUserModelID. Без него панель задач показывает значок pythonw.exe, даже если у окон свой значок.
    Из MSIX-пакета идентичность задаёт манифест, там ничего не меняем. Вызывать до создания первого окна."""
    if not is_packaged():
        shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)


def register_restart(args: list[str]) -> bool:
    """Просит Windows запускать программу снова после сбоя, зависания, обновления или перезагрузки. args — аргументы без имени программы,
    как у запущенного процесса: для exe-запуска это путь к exe, для `-m app` — `-m app`. Блокировку регистрация не сохраняет сама:
    она возвращает программу, а экран блокировки строится заново по журналу. True — Windows приняла регистрацию. В пакете MSIX не регистрируем: False."""
    try:
        if is_packaged():  # в MSIX перезапуск не проверен: как Windows запустит пакетный процесс снова, документация не говорит (RELEASE_CHECKLIST.md)
            return False
        command_line = subprocess.list2cmdline(args) or None  # None — без аргументов
        return kernel32.RegisterApplicationRestart(command_line, 0) == 0  # 0 — перезапуск во всех случаях, S_OK
    except (AttributeError, OSError):  # старая Windows без этой функции: программа работает и без перезапуска
        return False


def ui_language() -> str:
    """Язык интерфейса Windows: ru или uk как есть, любой другой — en."""
    return UI_LANGUAGES.get(kernel32.GetUserDefaultUILanguage() & 0x3FF, "en")


NO_DST_SUFFIX = " без перехода на летнее время"
_TZ_HOLD: dict = {}  # пока часы зафиксированы: прежнее значение TZ и смещение


def time_zone() -> str:
    """Выбранный в Windows часовой пояс. Переход на летнее время его не меняет. Пустая строка — узнать не удалось."""
    info = _TIME_ZONE()
    if kernel32.GetDynamicTimeZoneInformation(ctypes.byref(info)) == TIME_ZONE_ID_INVALID:
        return ""
    return info.TimeZoneKeyName + (NO_DST_SUFFIX if info.DynamicDaylightTimeDisabled else "")


def zone_offset_s(zone: str, at_utc: datetime) -> int | None:
    """Смещение пояса от UTC в момент at_utc (наивное UTC), в секундах, по правилам Windows. None — пояс неизвестен,
    имя слишком длинное или пояс без перехода на летнее время: API его флаг не учитывает, такое смещение не считаем."""
    if not zone or len(zone) > 127 or zone.endswith(NO_DST_SUFFIX):
        return None
    at_utc = at_utc.replace(microsecond=0)  # SYSTEMTIME хранит целые секунды; дробная часть съедала бы секунду смещения
    info = _TIME_ZONE()
    utc = _SYSTEMTIME(at_utc.year, at_utc.month, at_utc.isoweekday() % 7, at_utc.day, at_utc.hour, at_utc.minute, at_utc.second)
    local = _SYSTEMTIME()
    try:
        info.TimeZoneKeyName = zone
        ok = kernel32.SystemTimeToTzSpecificLocalTimeEx(ctypes.byref(info), ctypes.byref(utc), ctypes.byref(local))
    except (TypeError, ValueError, ctypes.ArgumentError):
        return None
    if not ok:
        return None
    shown = datetime(local.year, local.month, local.day, local.hour, local.minute, local.second)
    return round((shown - at_utc).total_seconds())


def _tzset() -> None:
    ctypes.CDLL("ucrtbase")._tzset()


def hold_time_zone(offset_s: int) -> None:
    """Фиксирует часы библиотеки C на смещении offset_s от UTC: ночь идёт по прежнему поясу, пока Windows уже на новом.
    Повторный вызов переносит фиксацию на новое смещение. Снимает refresh_time_zone."""
    if not _TZ_HOLD:
        _TZ_HOLD["tz"] = os.environ.get("TZ")  # чужое значение TZ вернём при снятии
    _TZ_HOLD["offset"] = offset_s
    hours, rest = divmod(abs(offset_s), 3600)
    minutes, seconds = divmod(rest, 60)
    sign = "-" if offset_s >= 0 else "+"  # в записи POSIX знак обратный: UTC+2 — это XXX-2
    os.environ["TZ"] = f"XXX{sign}{hours}:{minutes:02d}:{seconds:02d}"  # только фиксированное смещение: правила перехода C не учитывает
    _tzset()


def held_time_zone() -> int | None:
    """Смещение, на котором сейчас зафиксированы часы, или None, если они идут по поясу Windows."""
    return _TZ_HOLD.get("offset")


def refresh_time_zone() -> None:
    """Python запоминает часовой пояс при запуске (его держит библиотека C). Заставляем прочитать пояс заново.
    Если часы были зафиксированы, возвращаем прежнее TZ, чтобы C прочитала пояс Windows, а не фиксацию."""
    if _TZ_HOLD:
        saved = _TZ_HOLD["tz"]
        _TZ_HOLD.clear()
        if saved is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = saved
    _tzset()


def tick_ms() -> int:
    """GetTickCount64 идёт и во время сна, от часов не зависит."""
    return int(kernel32.GetTickCount64())


_SYSTEM_PROCESS_INFORMATION = 5  # класс NtQuerySystemInformation: список процессов
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_SYSTEM_PID = 4  # процесс System: создаётся при загрузке
_FILETIME_2000 = 125911584000000000  # 1 января 2000 года в 100-нс от 1601 года: раньше значение не годится
_boot_marker: int | None = None


def boot_marker() -> int | None:
    """Метка загрузки Windows: время создания процесса System (PID 4), FILETIME в 100-нс. Задаётся при загрузке и от часов не зависит.
    None — прочитать не вышло: тогда перезагрузку по этой метке не проверить. Читается из списка процессов, прав администратора не нужно."""
    global _boot_marker
    if _boot_marker is None:
        _boot_marker = _read_system_created()
    return _boot_marker


def _process_records() -> tuple[bytes, int, list[int]] | None:
    """Список процессов как есть: байты, адрес буфера (от него отсчитываются указатели на имена) и начала записей."""
    size = 1 << 18
    for _ in range(3):
        buf = ctypes.create_string_buffer(size)
        need = wintypes.ULONG(0)
        status = ntdll.NtQuerySystemInformation(_SYSTEM_PROCESS_INFORMATION, buf, size, ctypes.byref(need))
        if (status & 0xFFFFFFFF) == _STATUS_INFO_LENGTH_MISMATCH:  # буфер мал: повторяем с размером, который назвала система
            size = max(size * 2, need.value + 4096)
            continue
        if status != 0:
            return None
        raw = buf.raw[: need.value]
        starts, off = [], 0
        while off + 0x60 <= len(raw):
            starts.append(off)
            nxt = int.from_bytes(raw[off : off + 4], "little")
            if nxt == 0:
                break
            off += nxt
        return raw, ctypes.addressof(buf), starts
    return None


def _read_system_created() -> int | None:
    records = _process_records()
    if records is None:
        return None
    raw, _, starts = records
    for off in starts:  # запись процесса, x64: CreateTime на 0x20, UniqueProcessId на 0x50
        if int.from_bytes(raw[off + 0x50 : off + 0x58], "little") == _SYSTEM_PID:
            created = int.from_bytes(raw[off + 0x20 : off + 0x28], "little", signed=True)
            return created if created > _FILETIME_2000 else None
    return None


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_name(pid: int) -> str:
    """Имя exe-файла одного процесса. Пусто — процесса нет или Windows не дала его открыть."""
    return os.path.basename(process_path(pid))


def process_path(pid: int) -> str:
    """Полный путь к exe-файлу процесса. Пусто — как у process_name."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        return path.value if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


class Process(NamedTuple):
    name: str  # имя exe-файла без пути
    parent: int
    created: int  # FILETIME: по нему видно, что номер родителя уже достался другому процессу


def processes() -> dict[int, Process]:
    """Все процессы по PID. Процессы не открываем, поэтому видны и защищённые, и запущенные от администратора.
    Список стоит около 16 мс: для одного процесса есть process_name."""
    records = _process_records()
    if records is None:
        raise OSError("NtQuerySystemInformation: список процессов не прочитан")
    raw, base, starts = records
    found: dict[int, Process] = {}
    for off in starts:  # x64: ImageName (длина в байтах и указатель) на 0x38, родитель на 0x58
        length = int.from_bytes(raw[off + 0x38 : off + 0x3A], "little")
        at = int.from_bytes(raw[off + 0x40 : off + 0x48], "little") - base
        name = raw[at : at + length].decode("utf-16-le", "replace") if length and 0 <= at <= len(raw) - length else ""
        pid, parent = (int.from_bytes(raw[off + field : off + field + 8], "little") for field in (0x50, 0x58))
        found[pid] = Process(name, parent, int.from_bytes(raw[off + 0x20 : off + 0x28], "little", signed=True))
    return found


def idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    now32 = kernel32.GetTickCount64() & 0xFFFFFFFF
    return ((now32 - info.dwTime) & 0xFFFFFFFF) / 1000


def monitor_rects() -> list[tuple[int, int, int, int]]:
    """Список (x, y, ширина, высота) для каждого монитора."""
    rects: list[tuple[int, int, int, int]] = []

    def collect(_monitor, _dc, rect, _data):
        r = rect.contents
        rects.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    proc = MONITORENUMPROC(collect)
    user32.EnumDisplayMonitors(None, None, proc, 0)
    return rects


def removable_roots(extra: list[str]) -> set[str]:
    """Корни съёмных дисков вида E:\\. extra — папки, которые считаются съёмными (только для --test)."""
    roots: set[str] = set()
    mask = kernel32.GetLogicalDrives()
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(ord('A') + i)}:\\"
            if kernel32.GetDriveTypeW(root) == DRIVE_REMOVABLE:
                roots.add(root)
    return roots | {os.path.join(folder, "") for folder in extra if os.path.isdir(folder)}


def volume_label(root: str) -> str | None:
    """Название диска. None — носителя нет (пустой картридер). Папка теста названия не имеет."""
    if len(root) != 3:
        return ""
    name = ctypes.create_unicode_buffer(261)
    if not kernel32.GetVolumeInformationW(root, name, len(name), None, None, None, None, 0):
        return None
    return name.value


def read_key(root: str) -> str | None:
    try:
        return (Path(root) / KEY_FILE).read_text(encoding="utf-8")
    except (OSError, ValueError):  # ValueError: чужой файл не в UTF-8 (UnicodeDecodeError) — это не ключ, а не причина падать
        return None


def write_key(root: str, secret: str) -> Path:
    """Пишет во временный файл и подменяет им прежний ключ: сбой записи не оставляет флешку без рабочего ключа."""
    path = Path(root) / KEY_FILE
    tmp = path.with_name(KEY_FILE + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(secret + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def sleep_supported() -> bool:
    """У компьютера есть обычный сон (S1, S2 или S3)."""
    return bool(powrprof.IsPwrSuspendAllowed())


def hibernate_allowed() -> bool:
    """Гибернация есть и включена в Windows."""
    return bool(powrprof.IsPwrHibernateAllowed())


ERROR_NOT_SUPPORTED = 50
ERROR_GEN_FAILURE = 31
SE_PRIVILEGE_ENABLED = 0x2
TOKEN_ADJUST_PRIVILEGES = 0x20
TOKEN_QUERY = 0x8
SHUTDOWN_POWEROFF = 0x8  # без флагов FORCE: программа с несохранённой работой вправе остановить выключение
SHTDN_REASON_FLAG_PLANNED = 0x80000000
SHUTDOWN_LEVEL_LAST = 0x100  # обычные программы на 0x280, система закрывает их от больших чисел к меньшим


def last_error() -> int:
    """Код ошибки после отказа. Ноль означал бы «принято», поэтому отказ без кода — общая ошибка."""
    return ctypes.get_last_error() or ERROR_GEN_FAILURE


def _enable_shutdown_privilege() -> int:
    """Включает SeShutdownPrivilege: без неё Windows не примет ни гибернацию, ни выключение. 0 — включена, иначе код Windows."""
    token = wintypes.HANDLE()
    ctypes.set_last_error(0)
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(token)):
        return last_error()
    try:
        state = _TOKEN_PRIVILEGES(PrivilegeCount=1, Attributes=SE_PRIVILEGE_ENABLED)
        if not advapi32.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(state.Luid)):
            return last_error()
        ctypes.set_last_error(0)
        if not advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(state), 0, None, None):
            return last_error()
        return ctypes.get_last_error()  # успех с кодом 1300: такой привилегии у процесса нет
    finally:
        kernel32.CloseHandle(token)


def hibernate() -> int:
    """Гибернация. 0 — Windows приняла команду, иначе её код. Вызов возвращается уже после пробуждения."""
    if not hibernate_allowed():
        return ERROR_NOT_SUPPORTED
    code = _enable_shutdown_privilege()
    if code:
        return code
    ctypes.set_last_error(0)
    return 0 if powrprof.SetSuspendState(1, 0, 0) else last_error()


def shut_down() -> int:
    """Полное выключение без принуждения. 0 — Windows приняла команду, но выключение ещё может остановить другая программа."""
    code = _enable_shutdown_privilege()
    if code:
        return code
    kernel32.SetProcessShutdownParameters(SHUTDOWN_LEVEL_LAST, 0)  # только порядок закрытия: отказ выключению не мешает
    return int(advapi32.InitiateShutdownW(None, None, 0, SHUTDOWN_POWEROFF, SHTDN_REASON_FLAG_PLANNED))


def suspend() -> bool:
    """Обычный сон (S1, S2 или S3). False — сна не было. Если такого сна у компьютера нет (Modern Standby), не вызываем ничего:
    SetSuspendState вместо сна включила бы гибернацию, после которой видеокарта может не запуститься.
    Код отказа — ctypes.get_last_error() сразу после вызова (0 — Windows его не назвала)."""
    if not sleep_supported():
        return False
    ctypes.set_last_error(0)
    return bool(powrprof.SetSuspendState(0, 0, 0))


def monitor_off(hwnd: int) -> None:
    """Гасит экран. hwnd — своё окно из этого же потока: рассылка всем окнам ждала бы ответа каждого, и одно зависшее остановило бы блокировку."""
    user32.DefWindowProcW(hwnd, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def in_use(start: int | None, stop: int | None) -> bool:
    """Приложение держит устройство, если его последний доступ начался позже конца предыдущего. Конца нет — доступ идёт."""
    return start is not None and (stop or 0) < start


def _filetime(key, name: str) -> int | None:
    try:
        return int(winreg.QueryValueEx(key, name)[0])
    except (OSError, TypeError, ValueError):
        return None


def _device_in_use(path: str, depth: int) -> bool:
    """Смотрит сам раздел устройства и его подразделы: NonPackaged для обычных программ, остальные — приложения из Store."""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        return False
    with key:
        if in_use(_filetime(key, "LastUsedTimeStart"), _filetime(key, "LastUsedTimeStop")):
            return True
        if depth == 0:
            return False
        i = 0
        while True:
            try:
                name = winreg.EnumKey(key, i)
            except OSError:  # подразделы кончились
                return False
            i += 1
            if any(app in name.lower() for app in CALL_IGNORED_APPS):
                continue
            if _device_in_use(f"{path}\\{name}", depth - 1):
                return True


def call_in_progress(webcam: bool = True) -> bool:
    """Микрофон или камера заняты приложением: идёт звонок. Windows ведёт журнал доступа по каждому приложению.
    webcam=False: камеру не смотрим, звонком считается только микрофон. Нужно, пока камеру включает само приложение."""
    devices = ("microphone", "webcam") if webcam else ("microphone",)
    return any(_device_in_use(f"{CONSENT_STORE}\\{device}", 2) for device in devices)


def ai_process_trees(names: tuple[str, ...]) -> list[ai_watch.Tree]:
    """Деревья процессов из ai_processes: CPU и IO каждого процесса. Сам блокировщик и его потомки не считаем.
    psutil импортируем здесь, чтобы тесты и запуск без него не падали. Недоступный процесс пропускаем."""
    import psutil

    wanted = {name.lower() for name in names}
    me = psutil.Process()
    own = {me.pid, *(child.pid for child in me.children(recursive=True))}

    def cmdline(proc) -> str:
        try:
            return " ".join(proc.cmdline())
        except psutil.Error:
            return ""

    def sample(proc) -> ai_watch.Proc | None:
        try:
            times = proc.cpu_times()
            io = proc.io_counters()
            return ai_watch.Proc((proc.pid, proc.create_time()), times.user + times.system, io.read_bytes + io.write_bytes)
        except psutil.Error:
            return None

    trees: list[ai_watch.Tree] = []
    for proc in psutil.process_iter(["name"]):
        name = proc.info.get("name") or ""
        if name.lower() not in wanted or proc.pid in own:
            continue
        try:
            if not ai_watch.counted_root(name, cmdline(proc)):
                continue
            key = (name.lower(), proc.pid, proc.create_time())
            members = [proc, *proc.children(recursive=True)]
        except psutil.Error:
            continue
        samples = (sample(member) for member in members if member.pid not in own)
        trees.append(ai_watch.Tree(key, name, tuple(s for s in samples if s is not None)))
    return trees


# Ставит на паузу то, что играет сейчас: браузер, Spotify, «Кино и ТВ». Это пауза, а не переключение, поэтому остановленное не запустится.
PAUSE_MEDIA_SCRIPT = """
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Wait-WinRt($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
$manager = Wait-WinRt ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$playing = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionPlaybackStatus]::Playing
$paused = 0
foreach ($session in $manager.GetSessions()) {
    if ($session.GetPlaybackInfo().PlaybackStatus -eq $playing -and (Wait-WinRt ($session.TryPauseAsync()) ([bool]))) { $paused++ }
}
$paused
"""


def pause_media() -> int | None:
    """Сколько медиасессий поставлено на паузу. None — не удалось: блокировка всё равно появится."""
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", PAUSE_MEDIA_SCRIPT],
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return _pause_count(done.stdout) if done.returncode == 0 else None


def _pause_count(output: str) -> int | None:
    """Последняя строка вывода — число. Предупреждения PowerShell выше не мешают."""
    lines = output.strip().splitlines()
    return int(lines[-1]) if lines and lines[-1].strip().isdigit() else None


def foreground(hwnd: int) -> None:
    user32.SetForegroundWindow(hwnd)


def work_area() -> tuple[int, int, int, int]:
    """(слева, сверху, справа, снизу) основного монитора без панели задач."""
    rect = wintypes.RECT()
    if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    return rect.left, rect.top, rect.right, rect.bottom


_SUBCLASSPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t
)
comctl32 = ctypes.WinDLL("comctl32")
comctl32.SetWindowSubclass.restype = comctl32.RemoveWindowSubclass.restype = wintypes.BOOL
comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]
comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, _SUBCLASSPROC, ctypes.c_size_t]
comctl32.DefSubclassProc.restype = ctypes.c_ssize_t
comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


@_SUBCLASSPROC
def _no_activate(hwnd, message, wparam, lparam, _id, _data):
    """Tk на щелчок сам делает окно активным, даже с WS_EX_NOACTIVATE. Отвечаем за него: щелчок принять, окно не активировать."""
    if message == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    if message == WM_NCDESTROY:
        comctl32.RemoveWindowSubclass(hwnd, _no_activate, 1)
    return comctl32.DefSubclassProc(hwnd, message, wparam, lparam)


def quiet_window(hwnd: int, shared: bool = True) -> None:
    """Окно не становится активным даже от щелчка. shared=False — ещё и не попадает в запись и трансляцию экрана
    (Windows 10 2004 и новее; отказ не важен). hwnd — любое окно внутри."""
    top = user32.GetAncestor(hwnd, GA_ROOT)
    style = user32.GetWindowLongPtrW(top, GWL_EXSTYLE)
    if style & WS_EX_NOACTIVATE:
        return
    user32.SetWindowLongPtrW(top, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)
    comctl32.SetWindowSubclass(top, _no_activate, 1, 0)
    if not shared:
        user32.SetWindowDisplayAffinity(top, WDA_EXCLUDEFROMCAPTURE)


def dark_title(hwnd: int) -> None:
    """Тёмный заголовок окна. Старая Windows 10 такого не умеет: заголовок остаётся светлым."""
    on = ctypes.c_int(1)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute(user32.GetAncestor(hwnd, GA_ROOT), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(on), ctypes.sizeof(on))
    except (OSError, AttributeError):
        pass


def single_instance(name: str):
    """Вернёт handle, который надо держать живым. None — уже запущен другой экземпляр."""
    ctypes.set_last_error(0)  # иначе устаревший код ошибки даст ложное «уже запущено»
    handle = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return None
    return handle


def _blocked(vk: int, flags: int) -> bool:
    if vk in (VK_LWIN, VK_RWIN):
        return True
    alt = bool(flags & LLKHF_ALTDOWN)
    ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
    if alt and vk in (VK_TAB, VK_F4, VK_ESCAPE):
        return True
    return ctrl and vk == VK_ESCAPE


class KeyboardGuard:
    """Блокирует Win, Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc. Работает в своём потоке с циклом сообщений."""

    RETRY_S = 10.0  # после неудачной установки хук пробуем снова не чаще раза в десять секунд

    def __init__(self) -> None:
        self._proc = HOOKPROC(self._hook)  # ссылку держим всё время, иначе хук упадёт
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._hooked = False  # SetWindowsHookExW вернул дескриптор
        self.failed = False  # последняя попытка не установила хук
        self._retry_at = 0.0

    @property
    def active(self) -> bool:
        """Хук клавиатуры установлен. Поток без хука ничего не перехватывает, поэтому его не считаем."""
        return self._thread is not None and self._hooked

    def start(self) -> bool:
        """True — хук установлен. False — не установлен или пробовать сейчас рано (после неудачи)."""
        if self.active:
            return True
        if self._thread is not None and self._thread.is_alive():
            return False  # поток ещё ставит хук (или ждёт сообщения без хука): второй не запускаем
        if self.failed and time.monotonic() < self._retry_at:
            return False
        self._ready.clear()
        self._hooked = False
        self._thread = threading.Thread(target=self._run, name="keyboard-guard", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        self.failed = not self._hooked
        if self.failed:
            self._retry_at = time.monotonic() + self.RETRY_S
        return self.active

    def stop(self) -> None:
        if self._thread is None:
            return
        user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self._thread.join(5)
        self._thread = None
        self._hooked = False

    def _hook(self, n_code, w_param, l_param):
        if n_code == 0:
            info = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
            if _blocked(info.vkCode, info.flags):
                return 1
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        self._hooked = bool(hook)
        self._ready.set()
        if not hook:
            return  # хук не установлен: цикл сообщений здесь ни к чему, поток завершается, active остаётся False
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if hook:
            user32.UnhookWindowsHookEx(hook)
