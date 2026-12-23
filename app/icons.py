"""Программы этого компьютера для окна настроек: есть ли такая и какой у неё значок. Значки берём из самих exe.
В настройках хранится только имя файла, поэтому путь ищем при каждом открытии: у запущенного процесса, затем в записях Windows. Путь никуда не пишется."""

from __future__ import annotations

import ctypes
import os
import re
import winreg
from collections.abc import Iterator
from ctypes import wintypes

from PIL import Image, ImageChops

from . import winapi

_WINDOWS = r"Software\Microsoft\Windows\CurrentVersion"
_MUI_CACHE = r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"  # имена программ, которые запускали; старые пути там остаются
_EXE_PATH = re.compile(r'^\s*"?(.+?\.exe)"?\s*(,\s*-?\d+)?\s*$', re.IGNORECASE)  # «"C:\...\Zoom.exe",0»
_LOCAL_DRIVES = (2, 3)  # DRIVE_REMOVABLE, DRIVE_FIXED: сетевой диск может надолго задержать окно, а с ним и блокировку
_SIID_APPLICATION = 2
_SHGSI_ICONLOCATION = 0
_VALUE_CHARS = 1024  # длиннее путь к программе не бывает
_DIB_RGB_COLORS = 0
_DI_NORMAL = 3

_shell32 = ctypes.WinDLL("shell32")
_user32 = ctypes.WinDLL("user32")
_gdi32 = ctypes.WinDLL("gdi32")
_kernel32 = ctypes.WinDLL("kernel32")
_advapi32 = ctypes.WinDLL("advapi32")


class _SHSTOCKICONINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("iSysImageIndex", ctypes.c_int),
        ("iIcon", ctypes.c_int),
        ("szPath", wintypes.WCHAR * wintypes.MAX_PATH),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


_shell32.SHDefExtractIconW.restype = ctypes.c_long
_shell32.SHDefExtractIconW.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int, wintypes.UINT, ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE), wintypes.UINT,
]
_shell32.SHGetStockIconInfo.restype = ctypes.c_long
_shell32.SHGetStockIconInfo.argtypes = [ctypes.c_int, wintypes.UINT, ctypes.POINTER(_SHSTOCKICONINFO)]
_user32.DrawIconEx.restype = wintypes.BOOL
_user32.DrawIconEx.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE, ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HANDLE, wintypes.UINT,
]
_user32.DestroyIcon.argtypes = [wintypes.HANDLE]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateDIBSection.restype = wintypes.HANDLE
_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
_gdi32.SelectObject.restype = wintypes.HANDLE
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
_gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.GdiFlush.argtypes = []
_advapi32.RegEnumValueW.restype = wintypes.LONG
_advapi32.RegEnumValueW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
]
_kernel32.GetDriveTypeW.restype = wintypes.UINT
_kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]


def load(names: list[str], px: int) -> dict[str, Image.Image]:
    """Значки по именам exe, px на px. Своего значка нет или файл не найден — обычный значок программы Windows."""
    paths = _paths(names)
    found = {name: _icon(paths[name.lower()], 0, px) if name.lower() in paths else None for name in names}
    if None in found.values() and (stock := _stock(px)) is not None:
        found = {name: image or stock for name, image in found.items()}
    return {name: image for name, image in found.items() if image is not None}


def find(name: str) -> str:
    """Имя exe так, как оно записано на диске. Пусто — на этом компьютере такой программы не нашли."""
    return os.path.basename(_paths([name]).get(name.lower(), ""))


# --- Путь к exe ---------------------------------------------------------------------------------------------------------


def _paths(names: list[str]) -> dict[str, str]:
    """Имя в нижнем регистре → путь. Запущенная программа точнее всего, поэтому записи Windows читаем только для остальных."""
    wanted = {name.lower() for name in names}
    found: dict[str, str] = {}
    for source in (_running, _registered, _launched):
        for path in source(wanted):
            name = os.path.basename(path).lower()
            if name in wanted and _usable(path):
                found[name] = path
                wanted.discard(name)
        if not wanted:
            break
    return found


def _running(wanted: set[str]) -> Iterator[str]:
    for pid, process in winapi.processes().items():
        if process.name.lower() in wanted:
            yield winapi.process_path(pid)


def _registered(_wanted: set[str]) -> Iterator[str]:
    """App Paths и список установленных программ."""
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for branch, value in (("App Paths", ""), ("Uninstall", "DisplayIcon")):
                yield from _exe_values(root, rf"{_WINDOWS}\{branch}", value, view)


def _launched(_wanted: set[str]) -> Iterator[str]:
    """Программы, которые когда-то запускали: здесь есть и программы из Store. Записей больше тысячи, а winreg.EnumValue читает их секунды, поэтому берём только имена."""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MUI_CACHE)
    except OSError:  # раздела нет
        return
    with key:
        name = ctypes.create_unicode_buffer(_VALUE_CHARS)
        size = wintypes.DWORD(_VALUE_CHARS)
        index = 0
        while _advapi32.RegEnumValueW(key.handle, index, name, ctypes.byref(size), None, None, None, None) == 0:
            if name.value.lower().endswith(".exe.friendlyappname"):
                yield name.value.rpartition(".")[0]
            index += 1
            size.value = _VALUE_CHARS


def _exe_values(root: int, path: str, value: str, view: int) -> Iterator[str]:
    """Пути к exe из одного значения во всех подразделах."""
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | view) as key:
            children = [winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])]
    except OSError:
        return
    for child in children:
        try:
            with winreg.OpenKey(root, rf"{path}\{child}", 0, winreg.KEY_READ | view) as key:
                data = winreg.QueryValueEx(key, value)[0]
        except OSError:  # у записи нет этого значения
            continue
        match = _EXE_PATH.match(data) if isinstance(data, str) else None
        if match:
            yield os.path.expandvars(match[1])


def _usable(path: str) -> bool:
    drive = os.path.splitdrive(path)[0]
    return len(drive) == 2 and _kernel32.GetDriveTypeW(drive + "\\") in _LOCAL_DRIVES and os.path.isfile(path)


# --- Картинка -----------------------------------------------------------------------------------------------------------


def _icon(path: str, index: int, px: int) -> Image.Image | None:
    handle = wintypes.HANDLE()
    if _shell32.SHDefExtractIconW(path, index, 0, ctypes.byref(handle), None, px) != 0 or not handle.value:  # S_FALSE: значка в файле нет
        return None
    try:
        return _image(handle, px)
    finally:
        _user32.DestroyIcon(handle)


def _stock(px: int) -> Image.Image | None:
    info = _SHSTOCKICONINFO(cbSize=ctypes.sizeof(_SHSTOCKICONINFO))
    if _shell32.SHGetStockIconInfo(_SIID_APPLICATION, _SHGSI_ICONLOCATION, ctypes.byref(info)) != 0:
        return None
    return _icon(info.szPath, info.iIcon, px)


def _image(icon: wintypes.HANDLE, px: int) -> Image.Image | None:
    """Рисуем на чёрном и на белом: по разнице видна прозрачность, в том числе у старых значков с маской вместо альфа-канала."""
    black, white = _drawn(icon, px, 0x00), _drawn(icon, px, 0xFF)
    if black is None or white is None:
        return None
    alpha = ImageChops.invert(ImageChops.difference(white, black).convert("L"))
    pixels = black.convert("RGBa")  # цвет на чёрном уже умножен на прозрачность
    pixels.putalpha(alpha)
    return pixels.convert("RGBA")


def _drawn(icon: wintypes.HANDLE, px: int, background: int) -> Image.Image | None:
    header = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=px, biHeight=-px, biPlanes=1, biBitCount=32)
    bits = ctypes.c_void_p()
    dc = _gdi32.CreateCompatibleDC(None)
    if not dc:
        return None
    try:
        bitmap = _gdi32.CreateDIBSection(dc, ctypes.byref(header), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not bitmap:
            return None
        try:
            previous = _gdi32.SelectObject(dc, bitmap)
            ctypes.memset(bits, background, px * px * 4)
            drawn = _user32.DrawIconEx(dc, 0, 0, icon, px, px, 0, None, _DI_NORMAL)
            _gdi32.GdiFlush()
            data = ctypes.string_at(bits, px * px * 4)
            _gdi32.SelectObject(dc, previous)
        finally:
            _gdi32.DeleteObject(bitmap)
    finally:
        _gdi32.DeleteDC(dc)
    return Image.frombytes("RGB", (px, px), data, "raw", "BGRX") if drawn else None
