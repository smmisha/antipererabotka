"""Содержимое MSIX-пакета в build\\msix\\layout: Python из установки, на которой сделана .venv, зависимости из .venv,
код приложения, запускающие exe, значки и манифест. Ничего не скачивает. Запускается из build_msix.ps1."""

from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw
from pip._vendor.packaging.requirements import Requirement  # pip уже стоит в .venv

PACKAGING = Path(__file__).resolve().parent
ROOT = PACKAGING.parent
OUT = ROOT / "build" / "msix"
LAYOUT = OUT / "layout"

BUILD_ONLY = {"pytest"}  # из requirements.txt в пакет не кладём
PYTHON_FILES = ("python.exe", "pythonw.exe", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")
LIB_SKIP = {"site-packages", "test", "idlelib", "turtledemo", "ensurepip"}
# Запускающие файлы: тот же механизм, что у exe от pip. Заглушка distlib + строка с интерпретатором + zip с __main__.py.
LAUNCHERS = (("antipererabotka.exe", "w64.exe", "pythonw.exe"),)
# Манифест запускающего exe с объявлением DPI-осведомлённости: WACK проверяет её в манифесте точки входа.
# Окна создаёт pythonw.exe, он выставляет DPI сам (app/winapi.py, set_dpi_aware).
LAUNCHER_MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security>
      <requestedPrivileges>
        <requestedExecutionLevel level="asInvoker" uiAccess="false"></requestedExecutionLevel>
      </requestedPrivileges>
    </security>
  </trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, PerMonitor</dpiAwareness>
    </windowsSettings>
  </application>
</assembly>
"""
MAIN_PY = "import sys\n\nfrom app.__main__ import main\n\nsys.exit(main())\n"
ACCENT = "#3a7bd5"  # как знак на окнах (ui_lock.ACCENT)
ASSETS = (("StoreLogo.png", 50, 1.0), ("Square44x44Logo.png", 44, 1.0), ("Square150x150Logo.png", 150, 0.6))


def runtime_distributions() -> list[metadata.Distribution]:
    """Пакеты из requirements.txt (без сборочных) вместе с их зависимостями, как они стоят в .venv."""
    queue = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        req = Requirement(line)
        if req.name.lower() in BUILD_ONLY:
            continue
        version = metadata.version(req.name)
        if not req.specifier.contains(version):
            raise SystemExit(f"{req.name}: в .venv стоит {version}, а в requirements.txt {req.specifier}")
        queue.append(req.name)
    found: dict[str, metadata.Distribution] = {}
    while queue:
        dist = metadata.distribution(queue.pop())
        name = dist.metadata["Name"].lower()
        if name in found:
            continue
        found[name] = dist
        for text in dist.requires or []:
            req = Requirement(text)
            if req.marker is None or req.marker.evaluate({"extra": ""}):
                queue.append(req.name)
    return [found[name] for name in sorted(found)]


def copy_python(target: Path) -> None:
    base = Path(sys.base_prefix)
    tag = f"{sys.version_info.major}{sys.version_info.minor}"
    target.mkdir(parents=True)
    for name in (*PYTHON_FILES, f"python{tag}.dll"):
        shutil.copy2(base / name, target / name)
    shutil.copytree(base / "DLLs", target / "DLLs", ignore=shutil.ignore_patterns("_test*", "_ctypes_test*", "*.ico"))
    shutil.copytree(base / "tcl", target / "tcl")

    def skip(folder: str, names: list[str]) -> list[str]:
        top = Path(folder) == base / "Lib"
        return [n for n in names if n == "__pycache__" or (top and n in LIB_SKIP)]

    shutil.copytree(base / "Lib", target / "Lib", ignore=skip)
    # Файл ._pth: пути берутся только отсюда, переменные окружения и реестр другой установки Python не влияют.
    (target / f"python{tag}._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\n", encoding="utf-8")


def copy_distribution(dist: metadata.Distribution, target: Path) -> None:
    site = Path(dist.locate_file(""))
    for entry in dist.files or []:
        if ".." in entry.parts or "__pycache__" in entry.parts or entry.suffix == ".pyc":
            continue  # скрипты вне site-packages и кэш в пакете не нужны
        destination = target / entry
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(site / entry, destination)


def find_mt() -> Path:
    """mt.exe из Windows SDK, которым записывается манифест. Тот же SDK, что нужен makeappx в build_msix.ps1."""
    kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "bin"
    found = sorted(kits.glob("10.*/x64/mt.exe"), key=lambda p: [int(part) for part in p.parent.parent.name.split(".")])
    if not found:
        raise SystemExit("Не найден mt.exe из Windows SDK.")
    return found[-1]


def write_launcher(path: Path, stub: str, python: str) -> None:
    stubs = Path(metadata.distribution("pip").locate_file("pip/_vendor/distlib"))
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("__main__.py", MAIN_PY)
    shebang = f"#!<launcher_dir>\\python\\{python}\r\n".encode()
    path.write_bytes((stubs / stub).read_bytes())
    # Манифест вписываем в PE до приписывания строки и zip: mt.exe перезаписывает файл и может отбросить хвост.
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "launcher.manifest"
        manifest.write_text(LAUNCHER_MANIFEST, encoding="utf-8")
        subprocess.run([str(find_mt()), "-nologo", "-manifest", str(manifest), f"-outputresource:{path};#1"], check=True)
    with path.open("ab") as launcher:
        launcher.write(shebang + payload.getvalue())


def logo(size: int, fill: float) -> Image.Image:
    """Знак приложения: часы со стрелками, как на окнах блокировки. fill — доля картинки под знак."""
    big = size * 8
    px = round(big * fill)
    offset = (big - px) / 2
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    hand = max(2, round(px / 12))
    mid = offset + px / 2
    inset = offset + px * 0.06
    draw.ellipse((inset, inset, big - inset, big - inset), outline=ACCENT, width=hand)
    for end in ((mid, offset + px * 0.24), (offset + px * 0.70, mid + px * 0.08)):
        draw.line((mid, mid, *end), fill=ACCENT, width=hand)
        draw.ellipse((end[0] - hand / 2, end[1] - hand / 2, end[0] + hand / 2, end[1] + hand / 2), fill=ACCENT)
    draw.ellipse((mid - hand, mid - hand, mid + hand, mid + hand), fill=ACCENT)
    return image.resize((size, size), Image.LANCZOS)


def copy_runtime(target: Path) -> list[metadata.Distribution]:
    """Python, зависимости из .venv и код приложения: всё, что нужно для запуска. Возвращает пакеты, попавшие в сборку.
    Общая часть MSIX-пакета и портативной сборки (build_portable.py)."""
    copy_python(target / "python")
    packages = runtime_distributions()
    for dist in packages:
        copy_distribution(dist, target / "python" / "Lib" / "site-packages")
    shutil.copytree(ROOT / "app", target / "app", ignore=shutil.ignore_patterns("__pycache__"))
    return packages


def compile_bytecode(target: Path) -> None:
    """Папка установленного пакета только для чтения: байт-код готовим заранее, чтобы запуск был быстрее."""
    subprocess.run(
        [str(target / "python" / "python.exe"), "-m", "compileall", "-q", "-j", "0",
         "--invalidation-mode", "unchecked-hash", str(target / "python" / "Lib"), str(target / "app")],
        check=True,
    )


def build(target: Path, version: str, publisher: str, identity_name: str, publisher_display: str) -> None:
    packages = copy_runtime(target)
    for name, stub, python in LAUNCHERS:
        write_launcher(target / name, stub, python)
    (target / "Assets").mkdir()
    for name, size, fill in ASSETS:
        logo(size, fill).save(target / "Assets" / name)
    manifest = (PACKAGING / "AppxManifest.xml").read_text(encoding="utf-8")
    manifest = (manifest.replace("{{VERSION}}", version).replace("{{NAME}}", escape(identity_name, {'"': "&quot;"}))
                .replace("{{PUBLISHER}}", escape(publisher, {'"': "&quot;"}))
                .replace("{{PUBLISHER_DISPLAY_NAME}}", escape(publisher_display)))
    (target / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
    compile_bytecode(target)
    print("Пакеты:", ", ".join(f"{d.metadata['Name']} {d.version}" for d in packages))


def replace_layout(fresh: Path) -> None:
    """Подменяем готовую папку целиком. Если из старой что-то запущено, Windows не даст её переименовать: тогда не трогаем."""
    old = OUT / "layout.old"
    shutil.rmtree(old, ignore_errors=True)
    if LAYOUT.exists():
        try:
            LAYOUT.rename(old)
        except OSError as exc:
            raise SystemExit(f"Не удалось заменить {LAYOUT}: приложение запущено из этой папки? Останови его и повтори. ({exc})")
    fresh.rename(LAYOUT)
    shutil.rmtree(old, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Собрать содержимое MSIX-пакета.")
    parser.add_argument("--version", required=True)
    parser.add_argument("--publisher", required=True)
    parser.add_argument("--name", default="antipererabotka")
    parser.add_argument("--publisher-display", default="antipererabotka")
    args = parser.parse_args()
    fresh = OUT / "layout.new"
    shutil.rmtree(fresh, ignore_errors=True)
    build(fresh, args.version, args.publisher, args.name, args.publisher_display)
    replace_layout(fresh)
    size = sum(f.stat().st_size for f in LAYOUT.rglob("*") if f.is_file())
    print(f"Папка пакета: {LAYOUT} ({size / 1024 / 1024:.0f} МБ)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
