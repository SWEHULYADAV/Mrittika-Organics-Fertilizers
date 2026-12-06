"""Simple local launcher.

Usage:
    python main.py

The first run creates a local .env file when absent, applies migrations,
adds clearly labelled demo data and creates a random local admin password.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def ensure_local_env() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        return
    secret = secrets.token_urlsafe(48)
    env_file.write_text(
        "\n".join(
            [
                "APP_ENV=development",
                "APP_DEBUG=false",
                f"SECRET_KEY={secret}",
                "DATABASE_URL=sqlite:///./organic.db",
                "PUBLIC_BASE_URL=http://127.0.0.1:8000",
                "ALLOWED_HOSTS=localhost,127.0.0.1,testserver",
                "SESSION_HTTPS_ONLY=false",
                "AI_ASSISTANT_ENABLED=false",
                "LOCAL_DEMO_MODE=true",
                "FIRST_RUN_ADMIN_EMAIL=admin",
                "FIRST_RUN_ADMIN_PASSWORD=admin#pass",
                "",
            ]
        ),
        encoding="utf-8",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the organic commerce platform locally")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-demo", action="store_true", help="Do not add demo products on first run")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    parser.add_argument("--reload", action="store_true", help="Enable developer auto-reload")
    parser.add_argument(
        "--prepare-only", action="store_true", help="Prepare database and exit without starting the server"
    )
    return parser.parse_args()


def main() -> None:
    ensure_local_env()
    from app.bootstrap import prepare_database, print_first_run_summary

    args = parse_args()
    try:
        result = prepare_database(include_demo=not args.no_demo, create_admin=True)
    except Exception as exc:
        print("\nStartup failed while preparing the database.")
        print(f"Reason: {exc}")
        print("Run `python scripts/diagnose.py` for a detailed environment report.")
        raise SystemExit(1) from exc

    print_first_run_summary(result, host=args.host, port=args.port)
    if args.prepare_only:
        print("Preparation completed. Run `python main.py` to start the website.")
        return
    url = f"http://{args.host}:{args.port}/en/"
    if not args.no_browser:
        import threading
        import time

        def open_browser() -> None:
            time.sleep(1.2)
            webbrowser.open(url)

        threading.Thread(target=open_browser, daemon=True).start()

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
