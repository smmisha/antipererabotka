"""Используется ли программа: правило отдельно, Core Audio на поддельных таблицах COM, окна на поддельной user32."""

import ctypes
import os
import threading
import time
from ctypes import wintypes
from types import SimpleNamespace

import pytest

from app import programs, winapi
from app.programs import AudioSample, AudioWatch, Use, UseWatch, front_name, read_audio, running  # до подмен из conftest
from app.winapi import Process

OWN = os.getpid()

# --- Правило ------------------------------------------------------------------------------------------------------------

ZOOM = ("Zoom.exe",)


def heard(at: float, capture=(), playback=()) -> AudioSample:
    return AudioSample(frozenset(capture), frozenset(playback), at)


def look(watch: UseWatch, mono: float, sample, allowed=ZOOM, front="", idle=0.0, gap=60.0, locked=False) -> Use:
    return watch.observe(mono, allowed, sample, front, idle, gap, locked)


def test_nothing_happens_when_the_program_sits_in_the_tray():
    assert look(UseWatch(), 10, heard(10)) == Use("", "", True)


def test_microphone_counts_at_once_and_keeps_the_spelling_of_the_list():
    watch = UseWatch()
    look(watch, 9, heard(9))
    assert look(watch, 10, heard(10, capture=["ZOOM.EXE"])) == Use("Zoom.exe", "mic", True)


def test_sound_counts_after_five_seconds():
    watch = UseWatch()
    look(watch, 9, heard(9))
    seen = [look(watch, t, heard(t, playback=["zoom.exe"])).reason for t in (10, 14.9, 15, 16)]
    assert seen == ["", "", "sound", "sound"]


def test_interrupted_sound_starts_over():
    watch = UseWatch()
    look(watch, 9, heard(9))
    look(watch, 10, heard(10, playback=ZOOM))
    look(watch, 13, heard(13))
    assert look(watch, 14, heard(14, playback=ZOOM)).reason == ""
    assert look(watch, 18, heard(18, playback=ZOOM)).reason == ""
    assert look(watch, 19, heard(19, playback=ZOOM)).reason == "sound"


def test_one_sample_seen_twice_does_not_grow_older():
    """Образец обновляется реже опроса: время звука считается по образцам, а не по часам опроса."""
    watch = UseWatch()
    look(watch, 9, heard(9))
    sample = heard(10, playback=ZOOM)
    look(watch, 10, sample)
    assert look(watch, 15, sample).reason == ""


def test_sound_of_the_first_sample_counts_at_once():
    watch = UseWatch()
    assert look(watch, 9, None) == Use("", "", False)  # образца ещё не было: первым будет следующий
    assert look(watch, 10, heard(10, playback=ZOOM)) == Use("Zoom.exe", "sound", True)


def test_sound_is_timed_before_the_program_is_listed():
    watch = UseWatch()
    look(watch, 9, heard(9), allowed=())
    look(watch, 10, heard(10, playback=ZOOM), allowed=())
    assert look(watch, 16, heard(16, playback=ZOOM)).reason == "sound"


def test_window_counts_only_with_recent_input_and_without_a_lock():
    watch = UseWatch()
    assert look(watch, 10, heard(10), front="zoom.exe", idle=59.9) == Use("Zoom.exe", "window", True)
    assert look(watch, 10, heard(10), front="zoom.exe", idle=60).program == ""
    assert look(watch, 10, heard(10), front="zoom.exe", locked=True).program == ""
    assert look(watch, 10, heard(10), front="notepad.exe").program == ""
    assert look(watch, 10, heard(10, capture=ZOOM), locked=True).reason == "mic"  # микрофон под блокировкой по-прежнему считается


def test_strongest_signal_wins_over_the_order_of_the_list():
    sample = heard(10, capture=["b.exe"], playback=["a.exe"])
    assert look(UseWatch(), 10, sample, allowed=("A.exe", "B.exe"), front="a.exe") == Use("B.exe", "mic", True)
    assert look(UseWatch(), 10, sample, allowed=("A.exe",), front="a.exe").reason == "sound"


@pytest.mark.parametrize("sample", [None, heard(4.9, capture=ZOOM)])
def test_missing_or_stale_sample_is_unknown_but_the_window_still_works(sample):
    assert look(UseWatch(), 10, sample) == Use("", "", False)
    assert look(UseWatch(), 10, sample, allowed=()) == Use("", "", False)
    assert look(UseWatch(), 10, sample, front="zoom.exe") == Use("Zoom.exe", "window", False)


def test_five_seconds_old_sample_is_still_known():
    assert look(UseWatch(), 10, heard(5, capture=ZOOM)) == Use("Zoom.exe", "mic", True)


def test_discord_counts_only_when_listed():
    sample = heard(10, capture=["Discord.exe"])
    assert look(UseWatch(), 10, sample).program == ""
    assert look(UseWatch(), 10, sample, allowed=("discord.exe",)) == Use("discord.exe", "mic", True)


# --- Core Audio на поддельных таблицах ----------------------------------------------------------------------------------

E_FAIL = 0x80004005
GONE = 0x88890004
NOT_RUNNING = 0x88890010


class Com:
    """Объекты COM со счётчиком ссылок. errors: имя шага — код, которым он ответит."""

    def __init__(self, capture=(), playback=(), errors=None) -> None:
        self.flows = {1: capture, 0: playback}  # поток: устройства, у каждого список (pid, состояние[, код GetProcessId])
        self.errors = errors or {}
        self.refs: list[int] = []
        self.keep = []  # таблицы и функции живут, пока жив тест
        self.steps: list[str] = []

    def make(self, methods: dict[int, object]) -> int:
        number = len(self.refs)
        self.refs.append(1)

        def release(_this):
            self.refs[number] -= 1
            return self.refs[number]

        table = (ctypes.c_void_p * 20)()
        for index, func in {2: release, **methods}.items():
            count = func.__code__.co_argcount - 1
            callback = ctypes.WINFUNCTYPE(ctypes.c_long, *[ctypes.c_void_p] * (count + 1))(func)
            self.keep.append(callback)
            table[index] = ctypes.cast(callback, ctypes.c_void_p).value
        this = ctypes.c_void_p(ctypes.addressof(table))
        self.keep += [table, this]
        return ctypes.addressof(this)

    def step(self, name: str) -> int:
        self.steps.append(name)
        code = self.errors.get(name, 0)
        return ctypes.c_long(code).value

    def give(self, name: str, out: int, methods) -> int:
        hr = self.step(name)
        if hr >= 0:
            ctypes.c_void_p.from_address(out).value = self.make(methods())
        return hr

    @staticmethod
    def put(kind, out: int, value: int) -> None:
        kind.from_address(out).value = value

    def count(self, name: str, out: int, value: int) -> int:
        self.put(ctypes.c_int, out, value)
        return self.step(name)

    def create(self, out) -> int:
        def endpoints(_this, flow, mask, out):
            assert mask == 1
            return self.give("endpoints", out, lambda: self.devices(self.flows[flow or 0]))

        return self.give("create", ctypes.addressof(out._obj), lambda: {3: endpoints})

    def devices(self, devices):
        def count(_this, out):
            return self.count("device_count", out, len(devices))

        def item(_this, i, out):
            return self.give("item", out, lambda: self.device(i or 0, devices[i or 0]))

        return {3: count, 4: item}

    def device(self, number, sessions):
        def activate(_this, iid, context, params, out):
            assert ctypes.string_at(iid, 16) == programs._IID_SESSION_MANAGER2.raw
            name = f"activate{number}" if f"activate{number}" in self.errors else "activate"
            return self.give(name, out, lambda: {5: enumerator})

        def enumerator(_this, out):
            return self.give("sessions", out, lambda: self.sessions(sessions))

        return {3: activate}

    def sessions(self, sessions):
        def count(_this, out):
            return self.count("session_count", out, len(sessions))

        def item(_this, i, out):
            return self.give("session", out, lambda: self.session(*sessions[i or 0]))

        return {3: count, 4: item}

    def session(self, pid, state, code=0):
        def get_state(_this, out):
            return self.count("state", out, state)

        def query(_this, iid, out):
            assert ctypes.string_at(iid, 16) == programs._IID_SESSION_CONTROL2.raw
            return self.give("query", out, lambda: {14: get_pid})

        def get_pid(_this, out):
            self.put(wintypes.DWORD, out, pid)
            return self.step("pid") or code

        return {0: query, 3: get_state}


TABLE = {
    10: Process("Zoom.exe", 1, 100),
    11: Process("chrome.exe", 10, 200),  # браузер, открытый из Zoom
    20: Process("ms-teams.exe", 1, 100),
    21: Process("msedgewebview2.exe", 20, 200),
    22: Process("msedgewebview2.exe", 21, 300),
    30: Process("msedgewebview2.exe", 10, 50),  # номер 10 достался Zoom уже после смерти настоящего родителя
    40: Process("secure.exe", 1, 100),  # открыть нельзя, имя видно только в списке
    OWN: Process("python.exe", 1, 100),
}


@pytest.fixture
def com(monkeypatch):
    def install(**kwargs) -> Com:
        fake = Com(**kwargs)
        monkeypatch.setattr(programs, "_create_enumerator", fake.create)
        return fake

    monkeypatch.setattr(winapi, "processes", lambda: TABLE)
    monkeypatch.setattr(winapi, "process_name", lambda pid: TABLE[pid].name if pid in TABLE and pid != 40 else "")
    return install


def test_only_active_sessions_count(com):
    fake = com(capture=[[(10, 1), (11, 0), (20, 2)]], playback=[[(11, 1)], [(10, 0)]])
    before = time.monotonic()
    sample = read_audio()
    assert (sample.capture, sample.playback) == ({"Zoom.exe"}, {"chrome.exe"})
    assert before <= sample.at <= time.monotonic()
    assert fake.refs and set(fake.refs) == {0}


def test_browser_opened_from_zoom_is_not_zoom(com):
    com(capture=[[(11, 1)]])
    assert read_audio().capture == {"chrome.exe"}


def test_webview_brings_its_parents_up_to_the_first_other_program(com):
    com(capture=[[(22, 1)]])
    assert read_audio().capture == {"msedgewebview2.exe", "ms-teams.exe"}


def test_reused_parent_number_is_not_the_parent(com):
    com(capture=[[(30, 1)]])
    assert read_audio().capture == {"msedgewebview2.exe"}


def test_own_process_and_system_sounds_do_not_count(com):
    com(capture=[[(OWN, 1)]], playback=[[(0, 1), (OWN, 1)]])
    sample = read_audio()
    assert (sample.capture, sample.playback) == (frozenset(), frozenset())


def test_process_that_cannot_be_opened_is_still_named(com):
    com(capture=[[(40, 1)]])
    assert read_audio().capture == {"secure.exe"}


def test_shared_session_of_a_finished_process_is_not_lost(com):
    com(capture=[[(999, 1, 0x0889000D)]], playback=[[(10, 1, 0x0889000D), (999, 1)]])
    sample = read_audio()
    assert sample.capture == {programs.UNKNOWN_NAME}  # запись идёт, хозяин неизвестен: микрофон занят
    assert sample.playback == {"Zoom.exe"}  # завершившийся процесс без общих потоков просто пропадает


def test_no_devices_is_silence(com):
    com()
    assert read_audio().capture == frozenset()


STEPS = ["create", "endpoints", "device_count", "item", "activate", "sessions", "session_count", "session", "state", "query", "pid"]


@pytest.mark.parametrize("step", STEPS)
def test_failure_at_any_step_is_an_error_and_releases_everything(com, step):
    fake = com(capture=[[(10, 1)]], errors={step: E_FAIL})
    with pytest.raises(programs.AudioError, match="0x80004005"):
        read_audio()
    assert fake.steps[-1] == step
    assert set(fake.refs) <= {0}


@pytest.mark.parametrize("step", ["create", "endpoints", "activate", "sessions"])
def test_stopped_audio_service_is_silence(com, step):
    fake = com(capture=[[(10, 1)]], playback=[[(10, 1)]], errors={step: NOT_RUNNING})
    sample = read_audio()
    assert (sample.capture, sample.playback) == (frozenset(), frozenset())
    assert set(fake.refs) <= {0}


def test_vanished_device_does_not_hide_the_others(com):
    fake = com(capture=[[(11, 1)], [(10, 1)]], errors={"activate0": GONE})
    assert read_audio().capture == {"Zoom.exe"}
    assert set(fake.refs) == {0}


@pytest.mark.parametrize("step", ["item", "sessions", "session", "state", "pid"])
def test_device_can_vanish_at_any_moment(com, step):
    fake = com(capture=[[(10, 1)]], errors={step: GONE})
    assert read_audio().capture == frozenset()
    assert set(fake.refs) == {0}


def test_real_sample_can_be_taken():
    """Настоящий Core Audio, только чтение. Звук на компьютере может быть любым, важны типы и отсутствие ошибок."""
    result = []

    def work():
        assert programs._ole32.CoInitializeEx(None, 0) >= 0
        try:
            result.append(read_audio())
        finally:
            programs._ole32.CoUninitialize()

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(20)
    assert result and isinstance(result[0].capture, frozenset)


# --- Поток опроса -------------------------------------------------------------------------------------------------------


@pytest.fixture
def watch(monkeypatch):
    monkeypatch.setattr(programs, "SAMPLE_S", 0.01)
    made = AudioWatch()
    yield made
    made.stop()


def until(condition) -> bool:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


def test_watch_gives_samples_and_stops(watch):
    assert watch.latest() is None
    watch.start()
    watch.wait_first()
    first = watch.latest()
    assert first is not None and watch.error == ""
    assert until(lambda: watch.latest().at > first.at)
    thread = watch._thread
    assert thread.daemon
    watch.start()
    assert watch._thread is thread  # второй поток не нужен
    watch.stop()
    assert not thread.is_alive()
    assert watch.latest() is None


def test_watch_survives_errors_and_names_them(watch, monkeypatch):
    broken = threading.Event()
    broken.set()
    good = programs.read_audio

    def sample():
        if broken.is_set():
            raise programs.AudioError("Activate", E_FAIL - (1 << 32))
        return good()

    monkeypatch.setattr(programs, "read_audio", sample)
    watch.start()
    watch.wait_first()
    assert watch.latest() is None
    assert "Activate" in watch.error and "0x80004005" in watch.error
    broken.clear()
    assert until(lambda: watch.latest() is not None)
    assert watch.error == ""


def test_after_sleep_a_fresh_sample_is_awaited_but_not_forever(watch, monkeypatch):
    watch._sample = heard(time.monotonic() - 60)
    timer = threading.Timer(0.1, lambda: setattr(watch, "_sample", heard(time.monotonic())))
    timer.start()
    watch.wait_fresh()
    assert watch.latest() is not None
    timer.join()
    watch._sample = heard(time.monotonic() - 60)
    began = time.monotonic()
    watch.wait_fresh(0.1)
    assert watch.latest() is None and time.monotonic() - began < 2


def test_old_sample_is_not_given(watch, monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(programs, "read_audio", lambda: heard(now - 6))
    watch.start()
    watch.wait_first()
    assert watch._sample is not None
    assert watch.latest() is None


def test_hung_call_blocks_neither_the_caller_nor_the_next_start(watch, monkeypatch):
    monkeypatch.setattr(programs, "JOIN_S", 0.05)
    release = threading.Event()

    def hang():
        release.wait(10)
        return heard(time.monotonic(), capture=["old.exe"])

    good = programs.read_audio
    monkeypatch.setattr(programs, "read_audio", hang)
    watch.start()
    started = time.monotonic()
    watch.wait_first(0.05)
    assert watch.latest() is None
    old = watch._thread
    watch.stop()
    assert time.monotonic() - started < 2
    monkeypatch.setattr(programs, "read_audio", good)
    watch.start()
    watch.wait_first()
    release.set()
    old.join(5)
    assert not old.is_alive()
    assert watch.latest().capture == frozenset()  # очнувшийся поток ничего не записал


@pytest.mark.parametrize(("code", "closed"), [(0, 1), (1, 1), (-2147417850, 0)])  # S_OK, S_FALSE, RPC_E_CHANGED_MODE
def test_com_is_closed_only_when_it_was_opened(watch, monkeypatch, code, closed):
    calls = []
    fake = SimpleNamespace(CoInitializeEx=lambda *args: code, CoUninitialize=lambda: calls.append(threading.current_thread().name))
    monkeypatch.setattr(programs, "_ole32", fake)
    watch.start()
    watch.wait_first()
    assert (watch.latest() is not None) == bool(closed)
    watch.stop()
    assert calls == ["audio-watch"] * closed


# --- Окна ---------------------------------------------------------------------------------------------------------------


class Screen:
    """Подмена user32 и dwmapi. Окно: pid, размер и признаки."""

    def __init__(self, windows, front=0) -> None:
        self.windows, self.front = windows, front

    def GetForegroundWindow(self):
        return self.front or None

    def GetWindowThreadProcessId(self, hwnd, out):
        out._obj.value = self.windows[hwnd]["pid"]
        return 1

    def EnumWindows(self, callback, _):
        for hwnd in [h for h, w in self.windows.items() if "parent" not in w]:
            callback(hwnd, 0)

    def EnumChildWindows(self, parent, callback, _):
        for hwnd in [h for h, w in self.windows.items() if w.get("parent") == parent]:
            callback(hwnd, 0)

    def IsWindowVisible(self, hwnd):
        return self.windows[hwnd].get("visible", True)

    def GetWindowLongW(self, hwnd, index):
        assert index == -20
        return 0x80 if self.windows[hwnd].get("tool") else 0

    def IsIconic(self, hwnd):
        return self.windows[hwnd].get("minimised", False)

    def _size(self, rect, size):
        rect.left, rect.top, rect.right, rect.bottom = 50, 60, 50 + size[0], 60 + size[1]
        return 1

    def GetWindowRect(self, hwnd, out):
        window = self.windows[hwnd]
        return self._size(out._obj, (160, 28) if window.get("minimised") else window.get("size", (800, 600)))

    def GetWindowPlacement(self, hwnd, out):
        assert out._obj.length == 44
        return self._size(out._obj.rcNormalPosition, self.windows[hwnd].get("size", (800, 600)))

    def DwmGetWindowAttribute(self, hwnd, attribute, out, size):
        assert (attribute, size) == (14, 4)
        out._obj.value = self.windows[hwnd].get("cloaked", 0)
        return 0


WINDOW_TABLE = {**TABLE, 50: Process("ApplicationFrameHost.exe", 1, 100), 51: Process("Calculator.exe", 1, 100)}


@pytest.fixture
def screen(monkeypatch):
    monkeypatch.setattr(winapi, "processes", lambda: WINDOW_TABLE)
    monkeypatch.setattr(winapi, "process_name", lambda pid: WINDOW_TABLE[pid].name if pid in WINDOW_TABLE else "")

    def install(windows, front=0):
        fake = Screen(windows, front)
        monkeypatch.setattr(programs, "_user32", fake)
        monkeypatch.setattr(programs, "_dwmapi", fake)

    return install


@pytest.mark.parametrize(
    ("windows", "name"),
    [
        ({1: {"pid": 10}}, "Zoom.exe"),
        ({1: {"pid": OWN}}, ""),
        ({1: {"pid": 999}}, ""),
        ({1: {"pid": 22}}, "ms-teams.exe"),
        ({1: {"pid": 50}, 2: {"pid": 50, "parent": 1}, 3: {"pid": 51, "parent": 1}}, "Calculator.exe"),
        ({1: {"pid": 50}, 2: {"pid": 50, "parent": 1}}, ""),
    ],
)
def test_front_program(screen, windows, name):
    screen(windows, front=1)
    assert front_name() == name


def test_no_front_window(screen):
    screen({})
    assert front_name() == ""


def test_running_lists_only_real_windows(screen):
    screen(
        {
            1: {"pid": 10},
            2: {"pid": 10},
            3: {"pid": 11, "minimised": True},  # свёрнутое окно остаётся окном программы
            4: {"pid": 20, "visible": False},
            5: {"pid": 20, "tool": True},
            6: {"pid": 20, "cloaked": 2},
            7: {"pid": 20, "size": (199, 600)},
            8: {"pid": 20, "size": (800, 99)},
            9: {"pid": 20, "size": (0, 0), "minimised": True},
            10: {"pid": OWN},
            11: {"pid": 40, "size": (200, 100)},
        }
    )
    assert running() == ["chrome.exe", "secure.exe", "Zoom.exe"]


def test_real_windows_can_be_read():
    assert isinstance(front_name(), str)
    names = running()
    assert names == sorted(set(names), key=str.lower)
