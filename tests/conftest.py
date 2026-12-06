import tkinter as tk

import pytest

from app import winapi


@pytest.fixture(scope="session")
def root():
    """Один Tk на весь прогон: каждый новый Tk заново читает файлы Tcl, а на Windows это иногда срывается."""
    winapi.set_dpi_aware()  # как в приложении: масштаб Windows доходит до Tk
    tk_root = tk.Tk()
    tk_root.withdraw()
    yield tk_root
    tk_root.destroy()
