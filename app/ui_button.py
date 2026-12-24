"""Чуть сглаженные углы кнопок: на каждом углу лежит точка цвета фона, рисует её сам Tk.
Кнопка остаётся tk.Button: команда, состояния, клавиши и фокус работают как раньше.
Обрезать окно кнопки (SetWindowRgn) нельзя: фон под срезом Windows не перерисовывает, и там остаются светлые точки."""

from __future__ import annotations

import tkinter as tk
from typing import TypeVar

RADIUS = 1  # радиус в пикселях при 96 DPI (100 %); при масштабе Windows растёт вместе со шрифтами

W = TypeVar("W", bound=tk.Widget)  # round_corners возвращает тот же тип виджета, что получил


def round_corners(widget: W, radius: int = RADIUS) -> W:
    """Скругляет углы кнопки. Вызывается сразу после создания; при изменении размера точки сами остаются на углах."""
    px = max(1, round(radius * float(widget.tk.call("tk", "scaling")) * 72 / 96))  # Tk: пикселей на пункт, то есть масштаб Windows
    for x, y, anchor in ((0, 0, "nw"), (1, 0, "ne"), (0, 1, "sw"), (1, 1, "se")):
        dot = tk.Frame(widget, bg=widget.master.cget("bg"), width=px, height=px)
        dot.place(relx=x, rely=y, anchor=anchor, bordermode="outside")
    return widget
