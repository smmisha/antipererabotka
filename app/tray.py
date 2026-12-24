"""Иконка в трее: подсказка с временем до перерыва и меню статистики и настроек. Тот же значок ставится на окна."""

from __future__ import annotations

import base64
import io
import tkinter as tk
from collections.abc import Callable

import pystray
from PIL import Image

from .ui_lock import _smooth_logo

WINDOW_ICON_SIZES = (16, 20, 24, 32, 40, 48, 64)  # заголовок окна и панель задач при масштабе от 100 до 200 %


class Tray:
    def __init__(
        self,
        *,
        title: str,
        stats_label: Callable[[], str],
        settings_label: Callable[[], str],
        break_label: Callable[[], str],
        break_enabled: Callable[[], bool],
        on_stats: Callable[[], None],
        on_break: Callable[[], None],
        on_settings: Callable[[], None],
    ) -> None:
        """Подписи и доступность пунктов — функции: refresh_menu() берёт их заново."""
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: stats_label(), lambda _icon, _item: on_stats(), default=True),
            pystray.MenuItem(lambda _item: break_label(), lambda _icon, _item: on_break(), enabled=lambda _item: break_enabled()),
            pystray.MenuItem(lambda _item: settings_label(), lambda _icon, _item: on_settings()),
        )
        self.icon = pystray.Icon("antipererabotka", icon_image(), title, menu)

    def start(self) -> None:
        self.icon.run_detached()

    def set_title(self, text: str) -> None:
        if self.icon.title != text:
            self.icon.title = text

    def refresh_menu(self) -> None:
        self.icon.update_menu()

    def stop(self) -> None:
        self.icon.stop()


def icon_image(size: int = 64) -> Image.Image:
    """Знак приложения: те же часы, что в окнах. Линии толще, чем у крупного знака: значок показывают в 16 — 32 пикселях."""
    return _smooth_logo(size, size * 0.06, max(2, round(size / 9)))


def set_window_icon(root: tk.Tk) -> None:
    """Часы вместо пера Tk в заголовке окон. Для панели задач нужен ещё winapi.set_app_id(). Окна, созданные после вызова, получают значок."""
    photos = []
    for size in WINDOW_ICON_SIZES:
        png = io.BytesIO()
        icon_image(size).save(png, "PNG")
        photos.append(tk.PhotoImage(master=root, data=base64.b64encode(png.getvalue()).decode("ascii")))
    root.iconphoto(True, *photos)
