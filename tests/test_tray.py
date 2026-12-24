"""Значок приложения: одни и те же часы в трее, в заголовке окон и на панели задач."""

from app import tray, winapi


def test_clock_is_drawn_in_every_window_size():
    for size in tray.WINDOW_ICON_SIZES:
        image = tray.icon_image(size)
        assert image.size == (size, size)
        assert max(abs(a - b) for a, b in zip(image.getpixel((size // 2, size // 2)), (58, 123, 213, 255))) <= 2  # ось стрелок, цвет знака
        assert image.getpixel((0, 0))[3] == 0  # вокруг часов прозрачно
        assert image.getpixel((size // 4, size * 5 // 8))[3] < 255  # и внутри: это часы, а не залитый круг


def test_window_icon_is_accepted_by_tk(root):
    tray.set_window_icon(root)


class _Kernel:
    def __init__(self, code):
        self.code = code

    def GetCurrentPackageFullName(self, length, name):  # noqa: N802 — имя как в WinAPI
        return self.code


class _Shell:
    def __init__(self):
        self.ids = []

    def SetCurrentProcessExplicitAppUserModelID(self, value):  # noqa: N802
        self.ids.append(value)


def test_app_id_is_set_only_outside_the_msix_package(monkeypatch):
    shell = _Shell()
    monkeypatch.setattr(winapi, "shell32", shell)
    monkeypatch.setattr(winapi, "kernel32", _Kernel(winapi.APPMODEL_ERROR_NO_PACKAGE))
    winapi.set_app_id()
    assert shell.ids == [winapi.APP_USER_MODEL_ID]
    monkeypatch.setattr(winapi, "kernel32", _Kernel(122))  # ERROR_INSUFFICIENT_BUFFER: процесс из пакета, не трогаем
    winapi.set_app_id()
    assert shell.ids == [winapi.APP_USER_MODEL_ID]
