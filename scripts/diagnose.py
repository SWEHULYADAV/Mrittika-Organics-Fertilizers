from __future__ import annotations

import importlib
import os
import platform
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def check_module(name: str) -> tuple[str, str]:
    try:
        module = importlib.import_module(name)
        return "OK", str(getattr(module, "__version__", "installed"))
    except Exception as exc:
        return "FAIL", str(exc)


def main() -> None:
    print("Organic Commerce Platform diagnostics")
    print("=" * 48)
    print("Python:", sys.version.replace("\n", " "))
    print("Executable:", sys.executable)
    print("OS:", platform.platform())
    print("Project:", ROOT)
    print("Working directory:", Path.cwd())
    for name in ("fastapi", "uvicorn", "sqlalchemy", "alembic", "jinja2", "argon2"):
        state, detail = check_module(name)
        print(f"{name:12} {state:4} {detail}")
    env_file = ROOT / ".env"
    print(".env:", "present" if env_file.exists() else "missing (main.py will create it)")
    database = ROOT / "organic.db"
    print("SQLite DB:", database if database.exists() else "not created yet")
    if database.exists():
        try:
            with sqlite3.connect(database) as connection:
                tables = [
                    row[0]
                    for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                ]
            print("Database tables:", len(tables))
            print("site_settings:", "present" if "site_settings" in tables else "MISSING")
            print("alembic_version:", "present" if "alembic_version" in tables else "MISSING")
        except Exception as exc:
            print("Database check failed:", exc)


if __name__ == "__main__":
    main()
