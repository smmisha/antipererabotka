"""Иконка в трее: подсказка с временем до перерыва и меню статистики и настроек. Тот же значок ставится на окна."""

from __future__ import annotations

import base64
import io
import tkinter as tk
from collections.abc import Callable

import pystray
from PIL import Image, ImageDraw

WINDOW_ICON_SIZES = (16, 20, 24, 32, 40, 48, 64)  # заголовок окна и панель задач при масштабе от 100 до 200 %


class Tray:
    def __init__(
        self,
        *,
        title: str,
        stats_label: Callable[[], str],
        settings_label: Callable[[], str],
        on_stats: Callable[[], None],
        on_settings: Callable[[], None],
    ) -> None:
        """Подписи меню — функции: после смены языка refresh_menu() берёт их заново."""
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: stats_label(), lambda _icon, _item: on_stats(), default=True),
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
    """Значок приложения: белая капля в синем круге. Рисуется крупнее и уменьшается, чтобы края были гладкими."""
    scale = size * 4 / 64
    image = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse([v * scale for v in (4, 4, 60, 60)], fill=(58, 123, 213, 255))
    drop = ((32, 12), (46, 34), (40, 46), (24, 46), (18, 34))
    draw.polygon([(x * scale, y * scale) for x, y in drop], fill=(255, 255, 255, 255))
    return image.resize((size, size), Image.LANCZOS)


def set_window_icon(root: tk.Tk) -> None:
    """Капля вместо пера Tk в заголовке окон. Для панели задач нужен ещё winapi.set_app_id(). Окна, созданные после вызова, получают значок."""
    photos = []
    for size in WINDOW_ICON_SIZES:
        png = io.BytesIO()
        icon_image(size).save(png, "PNG")
        photos.append(tk.PhotoImage(master=root, data=base64.b64encode(png.getvalue()).decode("ascii")))
    root.iconphoto(True, *photos)
