"""Copy a current local tracker database to Turso and verify all stored values."""
import argparse
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3

from dotenv import load_dotenv

import database


TABLES = database.TRACKER_TABLES


def table_rows(connection, table, columns):
    fields = ", ".join(f'"{column}"' for column in columns)
    order = ", ".join(str(i) for i in range(1, len(columns) + 1))
    return [tuple(row[column] for column in columns) for row in connection.execute(
        f'SELECT {fields} FROM "{table}" ORDER BY {order}'
    )]


def migrate(source_path, verify_only=False):
    load_dotenv(Path(__file__).with_name(".env"))
    if database.turso_credentials() is None:
        raise RuntimeError("The migration requires Turso. Remove TRACKER_DB_MODE=sqlite.")
    with TemporaryDirectory() as directory, closing(sqlite3.connect(Path(directory) / "source.db")) as source:
        with closing(sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)) as original:
            original.backup(source)
        source.row_factory = sqlite3.Row
        source.execute("PRAGMA foreign_keys = ON")
        if verify_only and any(
            row["name"] == "id" and row["type"] == "INTEGER"
            for row in source.execute("PRAGMA table_info(accounts)")
        ):
            raise RuntimeError("--verify-only requires a SQLite snapshot already using UUID keys.")
        with source:
            database.initialize_schema(source)
        source.execute("BEGIN")
        integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok" or source.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Local database integrity check failed.")

        local_tables = {row["name"] for row in source.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if missing := set(TABLES) - local_tables:
            raise RuntimeError(f"Local tracker schema is missing tables: {', '.join(sorted(missing))}")

        if not verify_only:
            database.initialize()
        with database.connect() as target:
            if not verify_only:
                target.execute("BEGIN IMMEDIATE")
                for table in TABLES:
                    count = target.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                    if count:
                        raise RuntimeError(f"Turso table {table} already contains records. Copy cancelled.")
                for table in TABLES:
                    if table not in local_tables:
                        continue
                    columns = [row["name"] for row in source.execute(f'PRAGMA table_info("{table}")')]
                    fields = ", ".join(f'"{column}"' for column in columns)
                    rows = source.execute(f'SELECT {fields} FROM "{table}" ORDER BY rowid').fetchall()
                    placeholders = "(" + ", ".join("?" for _ in columns) + ")"
                    for offset in range(0, len(rows), 25):
                        chunk = rows[offset:offset + 25]
                        values = ", ".join([placeholders] * len(chunk))
                        target.execute(
                            f'INSERT INTO "{table}" ({fields}) VALUES {values}',
                            tuple(value for row in chunk for value in row),
                        )
                    print(f"[COPY] table={table} rows={len(rows)}", flush=True)

            for table in TABLES:
                if table not in local_tables:
                    continue
                columns = [row["name"] for row in source.execute(f'PRAGMA table_info("{table}")')]
                expected = table_rows(source, table, columns)
                if table_rows(target, table, columns) != expected:
                    raise RuntimeError(f"Verification failed for table {table}.")
                print(f"[VERIFY] table={table} matched={len(expected)}", flush=True)

            if target.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Turso foreign-key integrity check failed.")
    print("[PASS] Turso data verified." if verify_only else "[PASS] Migration committed.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    migrate(args.source, args.verify_only)
