import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import argparse

from sqlalchemy import select

from app.auth.models import AdminUser
from app.core.security import hash_password
from app.database.session import SessionLocal


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        if db.scalar(select(AdminUser).where(AdminUser.email == args.email.lower())):
            raise SystemExit("Admin already exists")
        db.add(AdminUser(email=args.email.lower(), password_hash=hash_password(args.password), role="super_admin"))
        db.commit()
        print(f"Created admin: {args.email.lower()}")


if __name__ == "__main__":
    main()
