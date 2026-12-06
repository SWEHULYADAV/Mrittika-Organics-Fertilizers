from __future__ import annotations

import argparse
import os

from sqlalchemy import MetaData, create_engine, func, select, text


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Copy local SQLite data into an empty Supabase PostgreSQL schema.")
    parser.add_argument("--source", default="sqlite:///./organic.db", help="Source SQLite SQLAlchemy URL")
    parser.add_argument(
        "--target",
        default=os.environ.get("SUPABASE_DATABASE_URL", ""),
        help="Target Supabase SQLAlchemy URL (or set SUPABASE_DATABASE_URL)",
    )
    parser.add_argument("--allow-nonempty", action="store_true", help="Allow inserts when target tables contain rows")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.source.startswith("sqlite"):
        raise SystemExit("Source must be a SQLite SQLAlchemy URL")
    if not args.target.startswith(("postgresql", "postgres")):
        raise SystemExit("Set --target or SUPABASE_DATABASE_URL to a Supabase PostgreSQL URL")

    source_engine = create_engine(args.source)
    target_engine = create_engine(
        args.target,
        pool_pre_ping=True,
        connect_args={"sslmode": "require", **({"prepare_threshold": None} if ":6543/" in args.target else {})},
    )
    source_meta, target_meta = MetaData(), MetaData()
    source_meta.reflect(bind=source_engine)
    target_meta.reflect(bind=target_engine)
    if "alembic_version" not in target_meta.tables:
        raise SystemExit("Target schema is missing. Run Alembic against Supabase before copying data.")
    missing = sorted(set(source_meta.tables) - set(target_meta.tables) - {"sqlite_sequence"})
    if missing:
        raise SystemExit(f"Target schema is missing tables: {', '.join(missing)}")

    common = [table for table in source_meta.sorted_tables if table.name in target_meta.tables]
    copied: dict[str, int] = {}
    with source_engine.connect() as source, target_engine.begin() as target:
        occupied = {}
        for table in common:
            if table.name != "alembic_version":
                occupied[table.name] = (
                    target.scalar(select(func.count()).select_from(target_meta.tables[table.name])) or 0
                )
        nonempty = {name: count for name, count in occupied.items() if count}
        if nonempty and not args.allow_nonempty:
            summary = ", ".join(f"{name}={count}" for name, count in sorted(nonempty.items()))
            raise SystemExit(f"Target is not empty ({summary}); refusing to create duplicate business records.")

        for source_table in common:
            if source_table.name == "alembic_version":
                continue
            rows = [dict(row) for row in source.execute(select(source_table)).mappings()]
            if rows:
                target.execute(target_meta.tables[source_table.name].insert(), rows)
            copied[source_table.name] = len(rows)

        for table in common:
            if table.name == "alembic_version" or "id" not in table.c:
                continue
            sequence = target.scalar(
                text("SELECT pg_get_serial_sequence(:table_name, 'id')"), {"table_name": table.name}
            )
            if sequence:
                quoted_table = table.name.replace('"', '""')
                target.execute(
                    text(
                        f"SELECT setval(CAST(:sequence AS regclass), "
                        f'COALESCE((SELECT MAX(id) FROM "{quoted_table}"), 1), '
                        f'EXISTS (SELECT 1 FROM "{quoted_table}"))'
                    ),
                    {"sequence": sequence},
                )

    print(f"Copied {sum(copied.values())} rows across {len(copied)} tables to Supabase PostgreSQL.")
    for name, count in copied.items():
        print(f"  {name}: {count}")


if __name__ == "__main__":
    main()
