#!/usr/bin/env python3
# history/init_db.py
"""
One-click MySQL setup for the analysis history storage.

Run this file once (and any time the schema needs to be recreated) to
automatically create the local MySQL database and the history table:

    python history/init_db.py

What it does:
  1. Reads the MySQL settings from the project '.env' file or from the
     command line options below.
  2. Creates the database (MYSQL_DATABASE, default 'autodataviz') and the
     history tables (history_records, datasets, chart_history,
     export_history) when they do not exist yet.
  3. If the password is missing or wrong, asks for it interactively and
     optionally saves it into '.env' so the web app can connect too.
  4. Imports any legacy JSON records from 'history/data/history.json'
     into MySQL. Existing ids are skipped, so it is safe to re-run.

Examples:
    python history/init_db.py
    python history/init_db.py --user root --password my_secret
    python history/init_db.py --database autodataviz --no-migrate

All comments and messages are in English.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Optional

# Make sure the project root is importable when run as a plain script
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pymysql
from pymysql.cursors import DictCursor

from database.db import (
    CHART_HISTORY_TABLE,
    DATASETS_TABLE,
    ENV_FILE,
    EXPORT_HISTORY_TABLE,
    HISTORY_TABLE,
    DatabaseConfig,
    describe_mysql_error,
    init_database,
    load_db_config,
)
from history.models import HistoryRecord
from history.store import COLUMNS, INSERT_IGNORE_SQL, record_to_row

# Legacy JSON history file written by older versions of the application
LEGACY_JSON_PATH = PROJECT_ROOT / "history" / "data" / "history.json"


# ----------------------------------------------------------------------
# .env helpers
# ----------------------------------------------------------------------

def _format_env_value(value: str) -> str:
    """Quote a value for '.env' when it contains characters needing quotes."""
    if any(ch in value for ch in ' #"\'\t'):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def save_env_value(key: str, value: str) -> None:
    """
    Write KEY=value into the project '.env' file and the current process.

    An existing line for the key is replaced; otherwise the pair is
    appended. All other lines are preserved unchanged.
    """
    lines: list[str] = []
    if ENV_FILE.exists():
        # utf-8-sig transparently strips a BOM if the file has one
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()

    new_line = f"{key}={_format_env_value(value)}"
    replaced = False
    for index, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[index] = new_line
            replaced = True
            break
    if not replaced:
        lines.append(new_line)

    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Keep the current process in sync so later reads see the new value
    os.environ[key] = value


def _confirm(question: str) -> bool:
    """Ask a yes/no question; pressing Enter means yes."""
    try:
        answer = input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("", "y", "yes")


# ----------------------------------------------------------------------
# Legacy JSON migration
# ----------------------------------------------------------------------

def migrate_json_history(config: DatabaseConfig) -> tuple[int, int]:
    """
    Import records from the legacy JSON history file into MySQL.

    Existing ids are skipped, so running the migration again is harmless.

    Returns:
        (imported_count, skipped_count)
    """
    if not LEGACY_JSON_PATH.exists():
        return 0, 0

    try:
        with LEGACY_JSON_PATH.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"  ! Could not read {LEGACY_JSON_PATH}: {exc}")
        return 0, 0

    if not isinstance(data, list):
        return 0, 0

    records: list[HistoryRecord] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            record = HistoryRecord.from_dict(item)
        except TypeError:
            continue
        if record.id:
            records.append(record)

    if not records:
        return 0, 0

    imported = 0
    conn = pymysql.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password,
        database=config.database,
        charset="utf8mb4",
        connect_timeout=5,
    )
    try:
        with conn.cursor(DictCursor) as cursor:
            for record in records:
                row = record_to_row(record)
                params = tuple(row[column] for column in COLUMNS)
                # INSERT IGNORE skips rows whose id is already present
                cursor.execute(INSERT_IGNORE_SQL, params)
                imported += cursor.rowcount
        conn.commit()
    finally:
        conn.close()

    return imported, len(records) - imported


# ----------------------------------------------------------------------
# Command line interface
# ----------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    """Build the command line argument parser."""
    parser = argparse.ArgumentParser(
        prog="init_db.py",
        description=(
            "Create the local MySQL database and tables used by the "
            "analysis history."
        ),
    )
    parser.add_argument(
        "--host",
        help="MySQL server host (default: MYSQL_HOST from .env, or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        help="MySQL server port (default: MYSQL_PORT from .env, or 3306)",
    )
    parser.add_argument(
        "--user",
        help="MySQL user name (default: MYSQL_USER from .env, or root)",
    )
    parser.add_argument(
        "--password",
        help=(
            "MySQL password (default: MYSQL_PASSWORD from .env). "
            "When missing, the script asks for it interactively."
        ),
    )
    parser.add_argument(
        "--database",
        help="Database name to create (default: MYSQL_DATABASE from .env, or autodataviz)",
    )
    parser.add_argument(
        "--no-migrate",
        action="store_true",
        help="Skip importing legacy records from history/data/history.json",
    )
    return parser


def _resolve_config(args: argparse.Namespace) -> DatabaseConfig:
    """Merge command line options over the environment-based config."""
    base = load_db_config()
    return DatabaseConfig(
        host=args.host or base.host,
        port=args.port if args.port is not None else base.port,
        user=args.user or base.user,
        password=args.password if args.password is not None else base.password,
        database=args.database or base.database,
    )


def _print_banner(config: DatabaseConfig) -> None:
    """Print the setup header with the resolved target settings."""
    print("=" * 62)
    print(" AutoDataViz - MySQL History Database Setup")
    print("=" * 62)
    print(f" Server   : {config.host}:{config.port}")
    print(f" User     : {config.user}")
    print(f" Database : {config.database}")
    print("-" * 62)


def main(argv: Optional[list[str]] = None) -> int:
    """Run the interactive setup and return a process exit code."""
    args = _build_parser().parse_args(argv)
    config = _resolve_config(args)
    _print_banner(config)

    # Step 1: create the database and tables. When MySQL rejects the
    # credentials and no password was supplied, ask for it once.
    try:
        init_database(config)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1
    except pymysql.MySQLError as exc:
        code = exc.args[0] if exc.args else None
        can_prompt = code == 1045 and args.password is None and sys.stdin.isatty()
        if not can_prompt:
            print(f"ERROR: {describe_mysql_error(exc, config)}")
            if code == 1045:
                print("Hint: run this script in a terminal so it can ask for the password,")
                print("      or set MYSQL_PASSWORD in the project '.env' file.")
            return 1

        # Access denied and no password given: ask the user and retry
        print(f"Access denied for user '{config.user}' at {config.host}:{config.port}.")
        try:
            password = getpass.getpass(f"MySQL password for '{config.user}': ")
        except (EOFError, KeyboardInterrupt):
            print("\nAborted.")
            return 1

        config = replace(config, password=password)
        try:
            init_database(config)
        except pymysql.MySQLError as retry_exc:
            print(f"ERROR: {describe_mysql_error(retry_exc, config)}")
            return 1

        # The credentials worked: offer to persist them for the web app
        if _confirm("Save the password to .env so the web app can connect? [Y/n] "):
            overrides = {
                "MYSQL_HOST": args.host,
                "MYSQL_PORT": str(args.port) if args.port is not None else None,
                "MYSQL_USER": args.user,
                "MYSQL_DATABASE": args.database,
            }
            for key, value in overrides.items():
                if value:
                    save_env_value(key, value)
            save_env_value("MYSQL_PASSWORD", password)
            print(f"[OK] Saved MySQL settings to {ENV_FILE}")
        else:
            print("[--] Password not saved. Set MYSQL_PASSWORD in the project '.env'")
            print("     file so the web app can connect to MySQL.")

    print(f"[OK] Database '{config.database}' is ready.")
    print(
        f"[OK] Tables are ready: {HISTORY_TABLE}, {DATASETS_TABLE}, "
        f"{CHART_HISTORY_TABLE}, {EXPORT_HISTORY_TABLE}"
    )

    # Step 2: import records from the legacy JSON history file
    if args.no_migrate:
        print("[--] Legacy JSON migration skipped (--no-migrate).")
    else:
        try:
            imported, skipped = migrate_json_history(config)
        except pymysql.MySQLError as exc:
            print(f"ERROR: {describe_mysql_error(exc, config)}")
            return 1

        if imported or skipped:
            print(
                f"[OK] Legacy JSON history: imported {imported} record(s), "
                f"skipped {skipped} already existing."
            )
            print(
                "     Original file kept as a backup: "
                f"{LEGACY_JSON_PATH.relative_to(PROJECT_ROOT)}"
            )
        else:
            print("[--] No legacy JSON history records to import.")

    print("-" * 62)
    print("Setup complete. Start the web app with:  python main.py")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
