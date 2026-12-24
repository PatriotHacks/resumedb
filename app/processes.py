"""Starting Python processes of our own (the document reader and a replacement matching engine)."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))         # where the package `app` is


def python() -> str:
    """The Python to start. sys.executable is the server itself where that embeds Python (uWSGI), so RESUMEDB_PYTHON can name
    it, and otherwise the one of this environment is used."""
    chosen = os.environ.get("RESUMEDB_PYTHON", "").strip()
    if chosen or os.path.basename(sys.executable or "").lower().startswith(("python", "pypy")):
        return chosen or sys.executable
    for name in (os.path.join("bin", "python3"), os.path.join("bin", "python"), "python.exe", os.path.join("Scripts", "python.exe")):
        found = os.path.join(sys.prefix, name)
        if os.path.exists(found):
            return found
    return sys.executable or "python3"
