"""Значки программ: путь к exe ищем от точного источника к менее точному, картинку берём у Windows."""

import os
import winreg
from pathlib import Path

import pytest

from app import icons, runtime, winapi
from app.icons import load  # до подмены из conftest

EXPLORER = os.path.join(os.environ["SystemRoot"], "explorer.exe")


@pytest.fixture
def sources(monkeypatch):
    """Источники путей под управлением теста. Файлы «существуют», если перечислены в files."""
    state = {"_running": [], "_registered": [], "_launched": [], "files": set(), "asked": []}

    def source(name):
        def read(wanted):
            state["asked"].append((name, set(wanted)))
            return iter(state[name])

        return read

    for name in ("_running", "_registered", "_launched"):
        monkeypatch.setattr(icons, name, source(name))
    monkeypatch.setattr(icons, "_usable", lambda path: path in state["files"])
    return state


def test_running_program_wins_and_the_registry_is_not_read(sources):
    sources["_running"] = [r"C:\new\Zoom.exe"]
    sources["_registered"] = [r"C:\old\Zoom.exe"]
    sources["files"] = {r"C:\new\Zoom.exe", r"C:\old\Zoom.exe"}
    assert icons._paths(["zoom.EXE"]) == {"zoom.exe": r"C:\new\Zoom.exe"}
    assert [name for name, _ in sources["asked"]] == ["_running"]


def test_missing_files_are_skipped_until_one_exists(sources):
    sources["_registered"] = [r"C:\gone\a.exe", r"C:\x\other.exe"]
    sources["_launched"] = [r"C:\v1\a.exe", r"C:\v2\a.exe", r"C:\v3\a.exe"]
    sources["files"] = {r"C:\v2\a.exe", r"C:\v3\a.exe", r"C:\x\other.exe"}
    assert icons._paths(["a.exe", "b.exe"]) == {"a.exe": r"C:\v2\a.exe"}


@pytest.mark.parametrize(
    "value, path",
    [
        (r'"C:\Program Files\Zoom, Inc\Zoom.exe",0', r"C:\Program Files\Zoom, Inc\Zoom.exe"),
        (r"C:\a\b.EXE,-101", r"C:\a\b.EXE"),
        (r"C:\a\b.exe", r"C:\a\b.exe"),
        (r"C:\a\app.ico", None),
        ("", None),
    ],
)
def test_icon_value_of_an_installed_program(value, path):
    match = icons._EXE_PATH.match(value)
    assert (match[1] if match else None) == path


def test_network_and_missing_paths_are_not_opened(monkeypatch):
    monkeypatch.setattr(icons.os.path, "isfile", lambda path: pytest.fail(f"открыт {path}"))
    monkeypatch.setattr(icons._kernel32, "GetDriveTypeW", lambda root: 4)  # DRIVE_REMOTE
    for path in (r"\\server\share\a.exe", r"Z:\a.exe", "a.exe", ""):
        assert not icons._usable(path)


def test_registry_branches_that_are_absent_give_nothing():
    assert list(icons._exe_values(winreg.HKEY_CURRENT_USER, r"Software\no-such-key-antipererabotka", "", winreg.KEY_WOW64_64KEY)) == []


def test_real_icon_has_its_size_and_transparency():
    image = icons._icon(EXPLORER, 0, 30)
    assert image.mode == "RGBA" and image.size == (30, 30)
    assert image.getchannel("A").getextrema() == (0, 255)
    assert len(image.getcolors(900)) > 10


def test_unknown_program_gets_the_ordinary_windows_icon(monkeypatch):
    monkeypatch.setattr(icons, "_paths", lambda names: {"explorer.exe": EXPLORER})
    found = load(["Explorer.exe", "no-such-program.exe"], 24)
    assert set(found) == {"Explorer.exe", "no-such-program.exe"}
    assert found["no-such-program.exe"].tobytes() == icons._stock(24).tobytes() != found["Explorer.exe"].tobytes()


def test_file_without_an_icon(tmp_path):
    empty = tmp_path / "empty.exe"
    empty.write_bytes(b"not a program")
    assert icons._icon(str(empty), 0, 24) is None


def test_drawing_does_not_leak_gdi_objects():
    count = lambda: icons._user32.GetGuiResources(wintypes_process(), 0) + icons._user32.GetGuiResources(wintypes_process(), 1)
    icons._icon(EXPLORER, 0, 24)
    before = count()
    for _ in range(20):
        icons._icon(EXPLORER, 0, 24)
    assert count() - before < 10


def wintypes_process():
    icons._kernel32.GetCurrentProcess.restype = icons.wintypes.HANDLE
    icons._user32.GetGuiResources.argtypes = [icons.wintypes.HANDLE, icons.wintypes.DWORD]
    return icons._kernel32.GetCurrentProcess()


def test_own_path_is_read():
    assert os.path.basename(winapi.process_path(os.getpid())).lower() == winapi.process_name(os.getpid()).lower()
    assert Path(winapi.process_path(os.getpid())).is_file()
    assert winapi.process_path(0) == ""


def test_find_gives_the_name_as_on_disk(sources):
    sources["_registered"] = [r"C:\x\Zoom.exe"]
    sources["files"] = {r"C:\x\Zoom.exe"}
    assert icons.find("zoom.EXE") == "Zoom.exe"
    assert icons.find("gbgbgr55.exe") == ""


def test_failed_search_does_not_refuse_the_name(monkeypatch):
    errors = []
    host = type("Host", (), {"_record_error": lambda self: errors.append(1)})()
    monkeypatch.setattr(icons, "_paths", lambda names: 1 / 0)
    assert runtime.Runtime._find_program(host, "Zoom.exe") is None
    assert errors == [1]


def test_icon_failure_leaves_names_and_is_recorded(monkeypatch):
    class Host:
        errors = 0

        def _record_error(self):
            self.errors += 1

    def broken(names, px):
        raise OSError("нет")

    monkeypatch.setattr(icons, "load", broken)
    host = Host()
    assert runtime.Runtime._program_icons(host, ["Zoom.exe"], 24) == {}
    assert host.errors == 1
