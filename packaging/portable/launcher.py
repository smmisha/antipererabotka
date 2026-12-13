"""Запускающий код exe портативной сборки: Install.exe, Uninstall.exe и Test.exe. Один и тот же zip у всех трёх,
действие выбирает имя exe. Install и Uninstall запускают setup\\*.ps1 без окна консоли и показывают результат в окне Windows.
Test открывает консоль тестового режима: в приложении нет пункта «Выход», поэтому тест останавливают закрытием окна.
Собирается packaging/build_portable.py."""

import ctypes
import subprocess
import sys
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000
MB_ICONINFORMATION = 0x40
MB_ICONERROR = 0x10
MB_TOPMOST_FOREGROUND = 0x40000 | 0x10000
SCRIPTS = {"install": "Install.ps1", "uninstall": "Uninstall.ps1"}
TITLE = {"ru": "Антипереработка", "uk": "Антипереробка", "en": "Antipererabotka"}
DONE = {"ru": "Готово.", "uk": "Готово.", "en": "Done."}
TEST_LINES = {
    "ru": (
        "Тестовый режим: перерыв через 2 минуты, отчёт через 3, ночная блокировка с 4-й по 6-ю минуту.",
        "Выйти из блокировки: Ctrl+Shift+F12 (на ноутбуке, возможно, с Fn).",
        "Остановить тест: закрой это окно. Автозапуск не меняется.",
    ),
    "uk": (
        "Тестовий режим: перерва через 2 хвилини, звіт через 3, нічне блокування з 4-ї по 6-ту хвилину.",
        "Вийти з блокування: Ctrl+Shift+F12 (на ноутбуці, можливо, з Fn).",
        "Зупинити тест: закрий це вікно. Автозапуск не змінюється.",
    ),
    "en": (
        "Test mode: a break after 2 minutes, the report after 3, the night lock from minute 4 to 6.",
        "Leave a lock: Ctrl+Shift+F12 (on a laptop maybe with Fn).",
        "Stop the test: close this window. Autostart is not changed.",
    ),
}


def language() -> str:
    """Как у установщика и приложения: язык интерфейса Windows, ru или uk, иначе en."""
    lang = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    return {0x19: "ru", 0x22: "uk"}.get(lang, "en")


def show(title: str, text: str, icon: int) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, title, icon | MB_TOPMOST_FOREGROUND)


def run_setup(root: Path, script: str, args: list[str]) -> tuple[int, str]:
    """PowerShell без окна. Скрипты пишут UTF-8 (см. setup\\Common.ps1), поэтому декодируем как UTF-8."""
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / "setup" / script), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=CREATE_NO_WINDOW,
        cwd=str(root),
    )
    return done.returncode, done.stdout.decode("utf-8", errors="replace").strip()


def main(argv: list[str]) -> int:
    exe = Path(argv[0]).resolve()  # distlib передаёт путь к своему exe: по его имени выбираем действие
    root, action = exe.parent, exe.stem.lower()
    lang = language()
    if action == "test":
        for line in TEST_LINES[lang]:
            print(line)
        return subprocess.call([str(root / "python" / "python.exe"), "-m", "app", "--test"], cwd=str(root))
    try:
        code, text = run_setup(root, SCRIPTS[action], argv[1:])
    except Exception as exc:  # pythonw.exe молча роняет ошибки, поэтому показываем их сами
        show(TITLE[lang], str(exc), MB_ICONERROR)
        return 1
    if code == 0:
        show(TITLE[lang], text or DONE[lang], MB_ICONINFORMATION)
    else:
        show(TITLE[lang], text or str(code), MB_ICONERROR)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
