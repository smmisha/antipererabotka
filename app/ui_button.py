"""Скруглённые углы кнопок. Окно кнопки обрезается по скруглённому прямоугольнику (SetWindowRgn),
а сама кнопка остаётся tk.Button: команда, состояния, клавиши и фокус работают как раньше.
Углы показывают фон родителя. Края без сглаживания: маска окна один бит на точку."""

from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes
from typing import TypeVar

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32.SetWindowRgn.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wintypes.BOOL

RADIUS = 1  # радиус в пикселях при 96 DPI (100 %); при масштабе Windows растёт вместе со шрифтами


W = TypeVar("W", bound=tk.Widget)  # round_corners возвращает тот же тип виджета, что получил


def round_corners(widget: W, radius: int = RADIUS) -> W:
    """Скругляет углы кнопки. Вызывается сразу после создания. Область пересчитывается при каждом изменении размера (событие Configure); масштаб Windows читается в тот же момент."""
    last: tuple[int, int, int] | None = None  # ширина, высота и радиус, для которых область уже задана

    def apply(_event: tk.Event | None = None) -> None:
        nonlocal last
        width, height = widget.winfo_width(), widget.winfo_height()
        if min(width, height) < 2:  # ещё не нарисована
            return
        px = round(radius * float(widget.tk.call("tk", "scaling")) * 72 / 96)  # Tk: пикселей на пункт, то есть масштаб Windows
        key = (width, height, px)
        if key == last:
            return
        hwnd = widget.winfo_id()  # до создания области: исключение здесь не оставит регион без владельца
        # Правый и нижний край GDI не закрашивает: при (0, 0, width, height) последний столбец и строка выпадают из области.
        region = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, 2 * px, 2 * px)
        if not region:  # GDI не дал область: прямые углы, ключ не запоминаем, следующий Configure повторит попытку
            return
        if user32.SetWindowRgn(hwnd, region, True):
            last = key  # после успешного вызова область принадлежит системе: её не удаляем
        else:
            gdi32.DeleteObject(region)  # система её не приняла: удаляем сами

    widget.bind("<Configure>", apply, add="+")
    return widget
