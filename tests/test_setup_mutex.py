"""Установщик держит мьютекс приложения, пока меняет папку. Имя в packaging/portable/setup.cs должно совпадать с app/__main__.py, иначе запуск из Планировщика не будет блокироваться."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_installer_mutex_name_matches_app():
    setup = (ROOT / "packaging" / "portable" / "setup.cs").read_text(encoding="utf-8")
    main = (ROOT / "app" / "__main__.py").read_text(encoding="utf-8")
    installer = re.search(r'AppMutexName\s*=\s*@"([^"]+)"', setup)
    app = re.search(r'MUTEX_NORMAL\s*=\s*"((?:[^"\\]|\\.)*)"', main)
    assert installer and app
    # В строке Python обратный слэш записан дважды, в verbatim-строке C# — один раз.
    assert installer.group(1) == app.group(1).replace("\\\\", "\\")
    # Имя из выпущенных сборок. При другом имени новая сборка не увидит запущенную старую копию и запустит второй экземпляр.
    assert installer.group(1) == r"Local\antipererabotka-main"
