"""Фоны экрана блокировки: место под текстом чистое, тёплый свет только на перерыве, на тесном экране фон ровный."""

import pytest

from app import backdrop, config, ui_lock

SCENES = tuple(backdrop.DRAW)
# Размер монитора, масштаб Windows и измеренное место под виджеты: перерыв и ночь (ночью на низких экранах — сжатый вид).
SCREENS = [
    (1366, 768, 1.0, (765, 433), (796, 628)),
    (1920, 1080, 1.5, (1104, 640), (1148, 881)),
    (1920, 1200, 1.25, (961, 504), (1047, 1013)),
    (3440, 1440, 1.0, (765, 433), (835, 872)),
    (1080, 1920, 1.0, (765, 433), (835, 872)),
]
CASES = [(name, mode, w, h, scale, zones[mode == "night"]) for name in SCENES for w, h, scale, *zones in SCREENS for mode in ("break", "night")]


def colours(image):
    return {colour for _, colour in image.getcolors(image.width * image.height)}


def test_every_background_of_the_settings_has_a_scene():
    assert ("plain", *SCENES) == config.BACKGROUNDS
    assert set(backdrop.PALETTES) == set(SCENES)


def test_colours_come_from_the_lock_window():
    assert "#%02x%02x%02x" % backdrop.BG == ui_lock.BG
    assert "#%02x%02x%02x" % backdrop.LIGHT == ui_lock.WARN


@pytest.mark.parametrize("name, mode, w, h, scale, zone", CASES)
def test_drawing_stays_out_of_the_text(name, mode, w, h, scale, zone):
    """Смотрим рисунок до страховки в render: она закрасила бы любой заход под текст, и проверка ничего бы не ловила."""
    scene = backdrop.Scene(name, mode, w, h, scale, zone)
    backdrop.DRAW[name](scene)
    raw = scene.image()
    assert colours(raw.crop(scene.zone_box())) == {backdrop.BG}
    assert len(colours(raw)) > 10  # сцена действительно нарисована


@pytest.mark.parametrize("name, mode, w, h, scale, zone", CASES)
def test_render_fits_the_monitor_and_keeps_the_sky_flat(name, mode, w, h, scale, zone):
    image = backdrop.render(name, mode, w, h, scale, zone)
    assert (image.size, image.mode) == ((w, h), "RGB")
    assert len(colours(image.crop((0, h * 3 // 4, w, h)))) > 10  # земля внизу
    assert colours(image.crop((0, 0, w // 2, h // 3))) == {backdrop.BG}  # небо ровно цвета окна; луна — справа


@pytest.mark.parametrize("name", SCENES)
def test_warm_light_is_on_only_during_a_break(name):
    def warm(mode):
        image = backdrop.render(name, mode, 1920, 1200, 1.25, (1047, 700))
        return [c for c in colours(image) if c[0] > 150 and c[0] > c[2] + 50]

    assert warm("break")
    assert not warm("night")


@pytest.mark.parametrize("name", SCENES)
def test_night_is_darker_than_a_break(name):
    def light(mode):
        image = backdrop.render(name, mode, 1920, 1200, 1.25, (1047, 700))
        return sum(count * sum(colour) for count, colour in image.getcolors(image.width * image.height))

    assert light("night") < light("break")


@pytest.mark.parametrize("name", SCENES)
def test_no_room_under_the_text_gives_a_flat_background(name):
    for zone in ((1100, 1180), (5000, 5000)):
        assert colours(backdrop.render(name, "night", 1920, 1200, 1.25, zone)) == {backdrop.BG}


def test_plain_is_flat():
    image = backdrop.render("plain", "break", 640, 400, 1.0, (100, 100))
    assert image.size == (640, 400) and colours(image) == {backdrop.BG}


@pytest.mark.parametrize("name", SCENES)
def test_odd_sizes_do_not_break_the_drawing(name):
    for w, h, zone in ((200, 150, (40, 30)), (801, 601, (1, 1)), (640, 480, (0, 0)), (5120, 720, (400, 300)), (1, 1, (1, 1))):
        assert backdrop.render(name, "break", w, h, 1.0, zone).size == (w, h)


@pytest.mark.parametrize("name", SCENES)
def test_picture_is_the_same_every_time(name):
    args = (name, "break", 800, 600, 1.0, (300, 200))
    assert backdrop.render(*args).tobytes() == backdrop.render(*args).tobytes()


@pytest.mark.parametrize("w, h, scale, zone", [(1366, 768, 1.0, (765, 433)), (1920, 1200, 1.25, (961, 504))])
def test_no_thin_strip_of_a_house_at_the_edge(w, h, scale, zone):
    """На этих размерах из-за правого края торчала полоска дома намного выше соседнего."""
    image = backdrop.render("yard", "break", w, h, scale, zone)

    def roof(x):
        return next(y for y in range(h) if image.getpixel((x, y)) != backdrop.BG)

    unit = h / 1200
    assert roof(w - 1) > roof(w - round(50 * unit)) - 40 * unit  # y растёт вниз: край не выше соседа
