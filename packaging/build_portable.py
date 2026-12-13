"""Портативная сборка: dist\\antipererabotka_portable_<версия>_x64.zip, чтобы передать приложение другим людям.

В архиве одна папка antipererabotka: Python из установки, на которой сделана .venv, зависимости из .venv, код приложения,
Install.exe и Uninstall.exe (автозапуск, результат в окне Windows), Test.exe (тестовый режим в консоли), README.txt на трёх языках и папка setup со скриптами PowerShell. Ничего не скачивает
и не устанавливает. Запуск: .\\.venv\\Scripts\\python.exe packaging\\build_portable.py
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import re
import shutil
import sys
import zipfile
from datetime import date
from pathlib import Path

import build_layout as layout  # Python, пакеты и компиляция те же, что у MSIX-пакета

ROOT = layout.ROOT
sys.path.insert(0, str(ROOT))
from app import config  # noqa: E402  расписание из настроек по умолчанию попадает в тексты, и они не расходятся с приложением

OUT = ROOT / "build" / "portable"
DIST = ROOT / "dist"
TEMPLATES = layout.PACKAGING / "portable"
FOLDER = "antipererabotka"  # единственная папка в архиве
# UTF-8 с BOM, иначе Windows PowerShell 5.1 и Блокнот читают файл как ANSI.
FILES = (
    "README.txt",
    "setup/Common.ps1",
    "setup/Install.ps1",
    "setup/Uninstall.ps1",
)
# exe: заглушка distlib, zip с launcher.py и значок. Install и Uninstall открывают окно Windows; Test — консоль,
# закрытие окна останавливает тест (в приложении нет пункта «Выход»).
LAUNCHERS = (
    ("Install.exe", "w64.exe", "pythonw.exe"),
    ("Uninstall.exe", "w64.exe", "pythonw.exe"),
    ("Test.exe", "t64.exe", "python.exe"),
)
PERSONAL = ("config.json", "config.json.bak", "*.key", "*.sqlite3*", "error.log")  # чужим людям свои настройки и журнал не отдаём
WARN_PATH = 150  # Проводник не распаковывает пути длиннее 259 знаков, часть из них съедает папка, куда распаковали


def tokens(version: str) -> dict[str, str]:
    defaults = config.Settings()
    return {
        "VERSION": version,
        "DATE": date.today().isoformat(),
        "INTERVAL": f"{defaults.break_interval_min:g}",
        "BREAK_MIN": f"{defaults.break_min_lock_s / 60:g}",
        "REPORT": defaults.report_time,
        "NIGHT": defaults.night_time,
        "MORNING": defaults.morning_time,
    }


def render(name: str, values: dict[str, str]) -> bytes:
    text = (TEMPLATES / name).read_text(encoding="utf-8-sig")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    left = sorted(set(re.findall(r"\{\{[A-Z_]+\}\}", text)))
    if left:
        raise SystemExit(f"{name}: не подставлено {', '.join(left)}")
    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    return text.encode("utf-8-sig")


def build(target: Path, version: str) -> None:
    packages = layout.copy_runtime(target)
    launcher = (TEMPLATES / "launcher.py").read_text(encoding="utf-8")  # один и тот же __main__.py в каждом exe
    for name, stub, python in LAUNCHERS:
        layout.write_launcher(target / name, stub, python, launcher)
    values = tokens(version)
    for name in FILES:
        path = target / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(render(name, values))
    layout.compile_bytecode(target)
    print("Пакеты:", ", ".join(f"{d.metadata['Name']} {d.version}" for d in packages))


def check(source: Path) -> list[Path]:
    """Файлы для архива, если с ними всё в порядке."""
    files = sorted(p for p in source.rglob("*") if p.is_file())
    personal = [p for p in files if any(fnmatch.fnmatch(p.name.lower(), pattern) for pattern in PERSONAL)]
    if personal:
        raise SystemExit("В сборке личные файлы: " + ", ".join(str(p.relative_to(source)) for p in personal))
    names = [f"{FOLDER}/{p.relative_to(source).as_posix()}" for p in files]
    odd = [n for n in names if not n.isascii()]
    if odd:
        raise SystemExit("Имена не из ASCII (не у всех распаковщиков они читаются): " + ", ".join(odd[:5]))
    longest = max(names, key=len)
    note = f"длиннее {WARN_PATH}: на длинных путях распаковка в Проводнике может не пройти" if len(longest) > WARN_PATH else "ок"
    print(f"Файлов: {len(files)}. Самый длинный путь в архиве: {len(longest)} знаков ({note}): {longest}")
    return files


def make_zip(source: Path, files: list[Path], package: Path) -> None:
    package.parent.mkdir(parents=True, exist_ok=True)
    partial = package.with_name(package.name + ".part")
    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, f"{FOLDER}/{path.relative_to(source).as_posix()}")
    partial.replace(package)


def main() -> int:
    parser = argparse.ArgumentParser(description="Собрать портативную сборку: zip для передачи другим людям.")
    parser.add_argument("--version", default="1.0.0", help="три числа через точки, по умолчанию 1.0.0")
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error("версия: три числа через точки, например 1.0.0")
    source = OUT / FOLDER
    shutil.rmtree(source, ignore_errors=True)
    if source.exists():
        raise SystemExit(f"Не удалось убрать {source}: приложение запущено из этой папки? Останови его и повтори.")
    build(source, args.version)
    files = check(source)
    package = DIST / f"antipererabotka_portable_{args.version}_x64.zip"
    make_zip(source, files, package)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    print(f"Архив: {package} ({package.stat().st_size / 1024 / 1024:.0f} МБ)")
    print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
