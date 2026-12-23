"""Фоны экрана блокировки «Тихие места»: плоские силуэты, нарисованные кодом под размер монитора. Файлов-картинок нет.
Середина, где стоят виджеты tkinter, остаётся ровно цвета BG: подписи непрозрачные, на рисунке их было бы видно прямоугольниками.
На перерыве горит тёплый свет, ночью он погашен и сцена темнее."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from functools import lru_cache

from PIL import Image, ImageDraw

from . import ui_lock

Colour = tuple[int, int, int]
Point = tuple[float, float]


def _rgb(text: str) -> Colour:
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def _mix(a: Colour, b: Colour, t: float) -> Colour:
    return round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t), round(a[2] + (b[2] - a[2]) * t)


BG = _rgb(ui_lock.BG)
LIGHT = _rgb(ui_lock.WARN)
MOON = _mix(BG, (0xC9, 0xD2, 0xDC), 0.42)

OVERSAMPLE = 2  # рисуем вдвое крупнее и уменьшаем: края сглажены на любом размере

# Четыре цвета сцены; порядок свой у каждой, он виден в первой строке функции рисования.
PALETTES = {
    "ridge": {"break": ("#25323f", "#1d2935", "#14202a", "#0b1218"), "night": ("#1b222a", "#161c23", "#10151a", "#090c0f")},
    "lake": {"break": ("#22303a", "#1a2a38", "#35536b", "#0a1015"), "night": ("#1a2027", "#13191f", "#26343f", "#080b0e")},
    "yard": {"break": ("#262a33", "#1f232c", "#10131a", "#3a4150"), "night": ("#1c1f26", "#181b21", "#0b0d11", "#23272f")},
    "herbs": {"break": ("#25332f", "#34483f", "#0c1412", "#6f8a78"), "night": ("#1a211f", "#222d29", "#090d0c", "#33423b")},
}


def _wave(seed: int, step: float, smooth: bool = True) -> Callable[[float], float]:
    """Случайная кривая от 0 до 1 с шагом узлов step: плавная или ломаная. При том же seed всегда одна и та же."""

    @lru_cache(maxsize=None)
    def node(i: int) -> float:
        return random.Random(seed * 7919 + i).random()

    def value(x: float) -> float:
        i = math.floor(x / step)
        t = x / step - i
        t = t * t * (3 - 2 * t) if smooth else t
        return node(i) * (1 - t) + node(i + 1) * t

    return value


class Scene:
    """Кадр и «чаша»: насколько высоко рисунок может подняться в точке x, не заходя под текст.
    Координаты: x от левого края, y вверх от нижнего. u — одна точка макета, у которого меньшая сторона экрана 1200."""

    def __init__(self, name: str, mode: str, width: int, height: int, scale: float, zone: tuple[int, int]) -> None:
        self.w, self.h, self.night = width, height, mode == "night"
        self.u = min(width, height) / 1200
        self.cx = width / 2
        self.zone_w, self.zone_h = max(1, min(zone[0], width)), max(1, min(zone[1], height))
        self.floor = max(0.0, (height - self.zone_h) / 2 - 8 * scale)  # высота рисунка прямо под текстом
        self.side = (width - self.zone_w) / 2
        self.peak = self.floor + max(0.0, min(self.side, height * 0.5 - self.floor))  # высота у краёв экрана
        self.ramp = max(1.0, min(self.side, 620 * self.u))
        self.wide = self.side > 170 * self.u  # есть боковые поля
        self.right = self.cx + self.zone_w / 2 + min(self.side * 0.5, 330 * self.u) if self.wide else width * 0.80  # место главного предмета
        self.colours = [_rgb(c) for c in PALETTES[name][mode]]
        self.big = Image.new("RGB", (width * OVERSAMPLE, height * OVERSAMPLE), BG)
        self.draw = ImageDraw.Draw(self.big)

    def env(self, x: float) -> float:
        d = max(0.0, abs(x - self.cx) - self.zone_w / 2)
        t = min(1.0, d / self.ramp)
        return self.floor + (self.peak - self.floor) * t * t * (3 - 2 * t)

    def room(self, x: float, half: float) -> float:
        """Высота, до которой безопасно поднять предмет шириной 2 * half."""
        return self.env(self.cx + max(0.0, abs(x - self.cx) - half))

    def _pixel(self, x: float, y: float) -> Point:
        return x * OVERSAMPLE, (self.h - y) * OVERSAMPLE

    def poly(self, points: list[Point], fill: Colour) -> None:
        self.draw.polygon([self._pixel(*p) for p in points], fill=fill)

    def line(self, points: list[Point], fill: Colour, width: float) -> None:
        self.draw.line([self._pixel(*p) for p in points], fill=fill, width=max(1, round(width * OVERSAMPLE)), joint="curve")

    def rect(self, x0: float, y0: float, x1: float, y1: float, fill: Colour) -> None:
        left, top = self._pixel(min(x0, x1), max(y0, y1))
        right, bottom = self._pixel(max(x0, x1), min(y0, y1))
        self.draw.rectangle((left, top, max(left, right - 1), max(top, bottom - 1)), fill=fill)

    def disc(self, x: float, y: float, rx: float, fill: Colour, ry: float | None = None) -> None:
        ry = rx if ry is None else ry
        self.draw.ellipse((*self._pixel(x - rx, y + ry), *self._pixel(x + rx, y - ry)), fill=fill)

    def land(self, top: Callable[[float], float], fill: Colour) -> None:
        """Сплошная земля от нижнего края до кривой top."""
        step = max(2, round(3 * self.u))
        xs = [*range(0, self.w, step), self.w]
        self.poly([(0, -2), *((x, top(x)) for x in xs), (self.w, -2)], fill)

    def image(self) -> Image.Image:
        return self.big.reduce(OVERSAMPLE)

    def zone_box(self) -> tuple[int, int, int, int]:
        left, top = (self.w - self.zone_w) // 2, (self.h - self.zone_h) // 2
        return left, top, left + self.zone_w, top + self.zone_h


def _spruce(s: Scene, x: float, y: float, height: float, fill: Colour, rnd: random.Random) -> None:
    """Ель: ярусы с опущенными лапами, чуть неровная."""
    tiers = min(15, max(5, round(height / (11 * s.u))))
    left: list[Point] = []
    right: list[Point] = []
    for i in range(tiers):
        t = (i + 1) / tiers
        half = height * 0.17 * t**0.9 * rnd.uniform(0.82, 1.1)
        level = y + height * (1 - t * 0.90)
        for side, sign in ((left, -1), (right, 1)):
            side.append((x + sign * half * rnd.uniform(0.85, 1.12), level - height * 0.012))
            side.append((x + sign * half * 0.45, level + height * 0.018))
    s.poly([(x, y + height), *right, (x, y + height * 0.1), *reversed(left)], fill)
    s.rect(x - height * 0.014, y - 12 * s.u, x + height * 0.014, y + height * 0.1, fill)


def _ridge(s: Scene) -> None:
    far, mid, near, front = s.colours
    u = s.u
    if s.night and s.wide:
        x, y, r = s.right + 30 * u, s.h * 0.80, 25 * u
        s.disc(x, y, r, MOON)
        s.disc(x - r * 0.52, y + r * 0.2, r * 0.94, BG)
    for colour, high, low, step, seed in ((far, 0.98, 0.52, 190, 3), (mid, 0.70, 0.36, 230, 8), (near, 0.40, 0.24, 170, 15)):
        big, small, fine = _wave(seed, step * u, False), _wave(seed + 50, 52 * u, False), _wave(seed + 90, 14 * u, False)

        def top(x: float) -> float:
            k = big(x - s.cx) * 0.70 + small(x - s.cx) * 0.24 + fine(x - s.cx) * 0.06
            return s.env(x) * (low + (high - low) * k)

        s.land(top, colour)
    ground = _wave(31, 260 * u)

    def hill(x: float) -> float:
        return s.env(x) * (0.16 + 0.10 * ground(x - s.cx))

    # Хижина на склоне: единственный тёплый огонь.
    hx, hw = s.right, 36 * u
    hy = hill(hx) - 4 * u
    s.poly([(hx - hw * 1.35, hy + 26 * u), (hx - hw * 0.55, hy + 66 * u), (hx + hw * 0.55, hy + 66 * u), (hx + hw * 1.35, hy + 26 * u)], front)
    s.rect(hx - hw, hy - 10 * u, hx + hw, hy + 28 * u, front)
    s.rect(hx + hw * 0.30, hy + 60 * u, hx + hw * 0.52, hy + 80 * u, front)
    window = near if s.night else LIGHT
    s.rect(hx - 13 * u, hy + 9 * u, hx - 2 * u, hy + 22 * u, window)
    s.rect(hx + 2 * u, hy + 9 * u, hx + 13 * u, hy + 22 * u, window)
    s.land(hill, front)
    shape_rnd, place_rnd, groves = random.Random(5), random.Random(77), _wave(63, 135 * u)
    x = -20.0 * u
    while x < s.w + 20 * u:
        size, grove = place_rnd.uniform(0.25, 1.0) ** 1.3, groves(x - s.cx)
        limit = s.room(x, 34 * u) * 0.97 - hill(x)
        height = min(limit, (60 + 250 * size * grove) * u, s.env(x) * (0.10 + 0.72 * size * grove))
        if height > 18 * u and grove > 0.30 and abs(x - hx) > 84 * u:
            _spruce(s, x, hill(x) - 4 * u, height, front, shape_rnd)
        x += place_rnd.uniform(14, 34) * u * (1.6 - grove * 0.7)


def _blade(s: Scene, x: float, height: float, lean: float, fill: Colour, cattail: bool = False) -> None:
    """Лист камыша или травы: сужается кверху и клонится. cattail — с початком на конце."""
    n, width = 12, 6 * s.u
    spine = [(x + lean * (i / n) ** 2, height * i / n) for i in range(n + 1)]
    left = [(px - width * (1 - i / n) * 0.5 - 0.3, py) for i, (px, py) in enumerate(spine)]
    right = [(px + width * (1 - i / n) * 0.5 + 0.3, py) for i, (px, py) in enumerate(spine)]
    s.poly(left + right[::-1], fill)
    if not cattail:
        return
    (x0, y0), (x1, y1) = spine[-2], spine[-1]
    k = min(1.0, 44 * s.u / math.hypot(x1 - x0, y1 - y0))
    base = (x1 + (x0 - x1) * k, y1 + (y0 - y1) * k)
    s.line([base, (x1, y1)], fill, 8 * s.u)
    s.disc(*base, 4 * s.u, fill)
    s.disc(x1, y1, 4 * s.u, fill)
    s.line([(x1, y1), (x1 + lean * 0.05, y1 + 16 * s.u)], fill, 1.6 * s.u)


def _lake(s: Scene) -> None:
    shore, water, glint, front = s.colours
    u = s.u
    level = min(s.floor * (0.70 if s.floor > 60 * u else 0.6), 330 * u)
    line, fine = _wave(12, 190 * u), _wave(13, 24 * u)

    def bank(x: float) -> float:
        shape = 0.22 + 0.66 * line(x - s.cx) ** 1.6 + 0.10 * fine(x - s.cx)
        return level + shape * min(s.env(x) * 0.97 - level, 105 * u * (0.55 + 0.75 * min(1, abs(x - s.cx) / (s.w / 2))))

    s.land(bank, shore)
    s.rect(0, -2, s.w, level, water)
    s.rect(0, level - 2 * u, s.w, level, _mix(water, front, 0.55))
    # Блики на воде: штрихи длиннее и реже к зрителю.
    rnd, rows = random.Random(21), 15
    for row in range(rows):
        t = (row + 0.6) / rows
        y = level * (1 - t**1.35) - 4 * u
        x = -rnd.uniform(0, 200) * u
        while x < s.w:
            length = rnd.uniform(14, 60) * (0.5 + 1.9 * t) * u
            s.line([(x, y), (x + length, y)], _mix(water, glint, rnd.uniform(0.15, 0.9)), (1.2 + 1.5 * t) * u)
            x += length + rnd.uniform(60, 330) * u * (1.2 - 0.5 * t)
    # Мостки с фонарём справа.
    px = s.right - 60 * u
    deck = level * 0.52 + 12 * u
    s.rect(px - 40 * u, deck - 4 * u, s.w + 5, deck + 7 * u, front)
    x = px - 28 * u
    while x < s.w + 20 * u:
        s.rect(x - 4 * u, deck - 42 * u, x + 4 * u, deck + (22 if x < px else 7) * u, front)
        x += 78 * u
    lamp = min(s.room(px, 16 * u) - deck - 12 * u, 150 * u)
    if lamp > 60 * u:
        s.rect(px - 2.4 * u, deck, px + 2.4 * u, deck + lamp, front)
        lx, ly = px - 26 * u, deck + lamp
        s.line([(px, ly), (lx, ly)], front, 4 * u)
        s.poly([(lx - 11 * u, ly - 9 * u), (lx - 4 * u, ly + 3 * u), (lx + 4 * u, ly + 3 * u), (lx + 11 * u, ly - 9 * u)], front)
        if not s.night:
            s.disc(lx, ly - 12 * u, 5.5 * u, LIGHT)
            for i in range(6):
                y = deck - (30 + i * 13) * u
                if y > 4 * u:
                    half = (9 + 6 * ((i * 5) % 3)) * u
                    s.line([(lx - half, y), (lx + half, y)], _mix(water, LIGHT, 0.62 - i * 0.09), 2.4 * u)
    # Камыш по краям кадра.
    rnd = random.Random(9)
    for i in range(150):
        off = abs(rnd.gauss(0, 1)) * min(max(s.side * 0.42, 60 * u), 260 * u)
        for x, sign in ((off, 1), (s.w - off * 0.55, -1)):
            if i % 3 and sign < 0:  # справа реже: там мостки
                continue
            lean = sign * rnd.uniform(-14, 58) * u
            limit = min(s.room(x, abs(lean) + 10 * u), s.room(x + lean, 12 * u)) * 0.93 - 18 * u
            size = rnd.uniform(0.30, 1.0) * (1 - 0.35 * off / (260 * u))
            tall = max(12 * u, min(limit * max(0.15, size), 520 * u))
            _blade(s, x, tall, lean * min(1, tall / (260 * u)), front, rnd.random() < 0.16 and tall > 130 * u)


def _house(s: Scene, x0: float, x1: float, height: float, wall: Colour, pane: Colour, lit: set[tuple[int, int]], seed: int) -> None:
    """Панельный дом с окнами. lit — окна (этаж сверху, столбец), где на перерыве горит свет."""
    u = s.u
    s.rect(x0, -2, x1, height, wall)
    rnd = random.Random(seed)
    columns = max(1, int((x1 - x0 - 16 * u) // (31 * u)))
    gap = (x1 - x0 - 16 * u) / columns
    for row in range(int((height - 14 * u) // (40 * u)) + 1):
        for column in range(columns):
            x = x0 + 8 * u + gap * (column + 0.5)
            y = height - (26 + row * 40) * u
            half = (8.5 if (column + seed) % 4 else 5.5) * u
            tone = _mix(wall, pane, rnd.uniform(0.35, 0.9))
            on = not s.night and (row, column) in lit and y > 70 * u  # ниже окно закрыли бы кроны
            s.rect(x - half, y - 10 * u, x + half, y + 10 * u, LIGHT if on else tone)
            if half > 6 * u:
                s.rect(x - 0.9 * u, y - 10 * u, x + 0.9 * u, y + 10 * u, wall)


def _sliver(s: Scene, x0: float, x1: float) -> bool:
    """Из-за края экрана торчит только полоска дома: такой дом не рисуем."""
    return min(max(x0, x1), s.w) - max(min(x0, x1), 0) < 50 * s.u


def _antenna(s: Scene, x: float, y: float, height: float, fill: Colour) -> None:
    s.line([(x, y), (x, y + height)], fill, 2 * s.u)
    for k, half in ((0.95, 13), (0.80, 17), (0.65, 11)):
        s.line([(x - half * s.u, y + height * k), (x + half * s.u, y + height * k)], fill, 1.7 * s.u)


def _yard(s: Scene) -> None:
    far, wall, front, pane = s.colours
    u = s.u
    rnd = random.Random(14)
    for sign in (1, -1):  # дальний ряд домов, от середины к краям
        x, i = s.cx, 0
        while 0 < x < s.w:
            width = rnd.choice((120, 170, 230, 150)) * u
            end = x + sign * width
            limit = s.env(x)
            height = limit * rnd.uniform(0.42, 0.80)
            if height > 20 * u and not _sliver(s, x, end):
                _house(s, min(x, end), max(x, end) - 1, height, far, _mix(far, pane, 0.5), set(), 40 + i)
                if height + 46 * u < limit * 0.97 and rnd.random() < 0.7:
                    _antenna(s, x + sign * width * 0.6, height, 44 * u, far)
            x = end + sign * rnd.choice((0, 0, 26, 40)) * u
            i += 1
    # Ближний ряд: панельные дома по бокам, низкие крыши в середине.
    lit = ({(1, 2)}, {(2, 1), (4, 3)}, {(1, 3), (5, 0)}, {(3, 2)})
    for sign, shift in ((1, 0), (-1, 1)):
        x, i = s.cx + sign * (s.zone_w / 2 + 24 * u if s.wide else 130 * u), 0
        while 0 < x < s.w:
            width = (150, 232, 190, 262)[(i + shift) % 4] * u
            end = x + sign * width
            height = s.env(x + sign * width * 0.12) * (0.60 if i % 2 else 0.86) if s.wide else s.floor * 0.9
            if i == 0:
                height = min(height, s.env(x) * 0.95)
            if height > 24 * u and not _sliver(s, x, end):
                _house(s, min(x, end), max(x, end), height, wall, pane, lit[(i + shift * 2) % 4], 60 + i + shift * 9)
                s.rect(min(x, end) - 4 * u, height, max(x, end) + 4 * u, height + 5 * u, _mix(wall, front, 0.6))
                if height + 60 * u < s.env(x) * 0.98:
                    _antenna(s, x + sign * width * 0.3, height, 54 * u, wall)
                    s.rect(x + sign * width * 0.62, height, x + sign * width * 0.80, height + 24 * u, wall)
            x = end + sign * (36, 18)[i % 2] * u
            i += 1
    # Кроны деревьев на переднем плане.
    rnd = random.Random(73)
    low = min(1.0, s.floor / (150 * u))
    x = -30 * u
    while x < s.w + 30 * u:
        r = rnd.uniform(13, 34) * u * low
        for _ in range(5):
            s.disc(x + rnd.uniform(-1, 1) * r, r * rnd.uniform(0.35, 1.25), r * rnd.uniform(0.45, 0.8), front)
        x += r * rnd.uniform(0.9, 1.7) + 3 * u
    s.rect(0, -2, s.w, 14 * u * low, front)


def _stem(s: Scene, x: float, height: float, lean: float, fill: Colour, width: float) -> list[Point]:
    points = [(x + lean * (i / 16) ** 1.8, height * i / 16) for i in range(17)]
    s.line(points, fill, width * s.u)
    return points


def _umbel(s: Scene, x: float, height: float, lean: float, fill: Colour, head: Colour, size: float) -> None:
    """Зонтичное: лучи с мелкими цветками и лист посередине стебля."""
    points = _stem(s, x, height, lean, fill, 3.2 * size)
    tx, ty = points[-1]
    for i in range(11):
        a = math.radians(-66 + 13.2 * i) + lean / max(height, 1) * 1.5
        r = 62 * size * s.u * (0.80 + 0.2 * math.cos(a))
        ex, ey = tx + math.sin(a) * r, ty + math.cos(a) * r * 0.80
        s.line([(tx, ty), (tx + math.sin(a) * r * 0.55, ty + math.cos(a) * r * 0.36), (ex, ey)], fill, 1.5 * size * s.u)
        for k in range(7):
            b = math.radians(-75 + 25 * k) + a * 0.6
            q = 11 * size * s.u
            s.line([(ex, ey), (ex + math.sin(b) * q, ey + math.cos(b) * q)], fill, s.u)
            s.disc(ex + math.sin(b) * q, ey + math.cos(b) * q, 2.5 * size * s.u, head)
    nx, ny = points[8]
    for sign in (-1, 1):
        for k in range(4):
            a = math.radians(28 + 17 * k) * sign
            r = (52 - 7 * k) * size * s.u
            s.line([(nx, ny), (nx + math.sin(a) * r, ny + math.cos(a) * r * 0.8)], fill, 1.6 * s.u)


def _oat(s: Scene, x: float, height: float, lean: float, fill: Colour, head: Colour, size: float) -> None:
    points = _stem(s, x, height, lean, fill, 2.4 * size)
    for i in range(9, 17):
        px, py = points[i]
        sign = 1 if i % 2 else -1
        reach = (30 - (i - 9) * 2.6) * size * s.u
        ex, ey = px + sign * reach, py + 6 * size * s.u
        s.line([(px, py), (px + sign * reach * 0.6, py + 13 * size * s.u), (ex, ey)], fill, 1.1 * s.u)
        half, tall = 3.6 * size * s.u, size * s.u
        s.poly([(ex, ey), (ex + half, ey - 9 * tall), (ex + sign * 2 * s.u, ey - 24 * tall), (ex - half, ey - 9 * tall)], head)


def _plantain(s: Scene, x: float, height: float, lean: float, fill: Colour, head: Colour, size: float) -> None:
    points = _stem(s, x, height, lean, fill, 2.4 * size)
    s.line([points[-3], points[-1]], head, 9 * size * s.u)
    for end in (points[-3], points[-1]):
        s.disc(*end, 4.5 * size * s.u, head)


def _daisy(s: Scene, x: float, height: float, lean: float, fill: Colour, head: Colour, size: float) -> None:
    tx, ty = _stem(s, x, height, lean, fill, 2.6 * size)[-1]
    r = 23 * size * s.u
    if s.night:  # ночью цветок закрыт: лепестки сложены вверх
        for k in (-0.34, 0.0, 0.34):
            s.poly([(tx + k * r * 0.4, ty), (tx + k * r - r * 0.17, ty + r * 0.6), (tx + k * r * 0.7, ty + r * 1.25), (tx + k * r + r * 0.17, ty + r * 0.6)], head)
        return
    for k in range(9):  # вид сбоку: лепестки веером вниз и в стороны, сердцевина горкой
        a = math.radians(-172 + 164 * k / 8)
        c, n = math.cos(a) * r * 1.15, math.sin(a) * r * 0.62
        bx, by = tx + c * 0.65, ty + n * 0.65
        s.poly([(tx, ty + 2 * s.u), (bx - n * 0.15, by + c * 0.15), (tx + c, ty + n), (bx + n * 0.15, by - c * 0.15)], head)
    s.disc(tx, ty + 2.5 * s.u, r * 0.42, _mix(LIGHT, BG, 0.10), r * 0.30)


def _herbs(s: Scene) -> None:
    back, mid, front, head = s.colours
    u = s.u
    kinds = (_umbel, _oat, _plantain, _oat, _oat, _umbel, _plantain, _oat)
    above = {_umbel: 66, _oat: 6, _plantain: 6, _daisy: 34}  # сколько цветок занимает над концом стебля
    for colour, heads, count, seed, tall, size in (
        (back, _mix(back, head, 0.18), 46, 1, 1.0, 1.15),
        (mid, _mix(mid, head, 0.55), 34, 2, 0.86, 1.0),
    ):
        gap = 2600 * u / count
        k = math.ceil(s.w / 2 / gap)
        for i in sorted(range(-k, k + 1), key=lambda i: (i * 37) % 11):  # вперемешку: иначе соседи перекрываются лесенкой
            rnd = random.Random(seed * 1000 + i)
            x = s.cx + (i + rnd.uniform(-0.42, 0.42)) * gap
            kind = _daisy if seed == 2 and i % 8 == 5 else kinds[(i * 5 + seed * 3) % 8]
            lean = rnd.uniform(-46, 46) * u
            half = (66 * size + 6) * u
            limit = min(s.room(x, half), s.room(x + lean, half)) - (above[kind] * size + 10) * u
            height = min(limit, 640 * u * tall) * rnd.uniform(0.48, 1.0)
            if height > 34 * u:
                kind(s, x, height, lean, colour, heads, size * min(1, 0.45 + height / (330 * u)))
    # Передняя трава закрывает основания стеблей.
    s.land(lambda x: s.env(x) * 0.07 + 10 * u * min(1, s.floor / (40 * u)), front)
    blades, rnd = _wave(5, 120 * u), random.Random(3)
    x = -10 * u
    while x < s.w + 10 * u:
        lean = rnd.uniform(-30, 30) * u
        height = min(s.room(x, 34 * u) * 0.9, s.env(x) * 0.12 + (22 + 62 * blades(x - s.cx) * rnd.uniform(0.5, 1)) * u)
        _blade(s, x, height, lean, front)
        x += rnd.uniform(3.5, 9) * u


DRAW = {"ridge": _ridge, "lake": _lake, "yard": _yard, "herbs": _herbs}


def render(name: str, mode: str, w: int, h: int, scale: float, zone: tuple[int, int]) -> Image.Image:
    """Картинка name размером с монитор. mode — «break» или «night», scale — масштаб Windows (1.0 = 100 %),
    zone — ширина и высота места под виджеты в середине: оно остаётся одного цвета."""
    if name != "plain":
        scene = Scene(name, mode, w, h, scale, zone)
        if scene.peak >= 150 * scene.u and scene.floor >= 30 * scene.u:
            DRAW[name](scene)
            image = scene.image()
            image.paste(BG, scene.zone_box())  # страховка: на крошечных полях линия в 1 точку могла зайти под текст
            return image
    return Image.new("RGB", (w, h), BG)  # под текстом не осталось места для земли: ровный фон
