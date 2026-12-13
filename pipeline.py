"""Validate SQLite migrations on a separate copy without changing the input."""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

HISTORY = "_portfolio_migrations"
NAME = re.compile(r"([0-9]{3})_([a-z][a-z0-9_]+)\.sql")
MAX_MIGRATIONS = 200
MAX_SQL_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sha256: str
    sql: str

    def record(self):
        return self.version, self.name, self.sha256


def load_migrations(directory: Path) -> list[Migration]:
    paths = sorted(directory.glob("*.sql")) if directory.is_dir() else []
    if not 1 <= len(paths) <= MAX_MIGRATIONS:
        raise ValueError(f"Expected 1–{MAX_MIGRATIONS} SQL scripts in the migration directory")
    migrations = []
    for i, path in enumerate(paths, 1):
        match = NAME.fullmatch(path.name)
        if not match or int(match[1]) != i or path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a contiguous migration beginning {i:03d}_; found {path.name!r}")
        with path.open("rb") as handle:
            raw = handle.read(MAX_SQL_BYTES + 1)
        if len(raw) > MAX_SQL_BYTES or not raw.strip():
            raise ValueError(f"Empty or oversized migration: {path.name}")
        migrations.append(Migration(i, path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return migrations


def open_readonly(path: Path):
    source = path.resolve(strict=True)
    if not source.is_file():
        raise ValueError("Source database must be a file")
    return sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, isolation_level=None)


def pending(db: sqlite3.Connection, migrations: list[Migration]) -> list[Migration]:
    present = db.execute("SELECT type FROM sqlite_schema WHERE name = ?", (HISTORY,)).fetchone()
    if present is None:
        return migrations
    if present[0] != "table":
        raise ValueError("Migration history name is already used by a non-table object")
    rows = db.execute(f"SELECT version, name, sha256 FROM {HISTORY} ORDER BY version").fetchall()
    if rows != [item.record() for item in migrations[:len(rows)]]:
        raise ValueError("Applied migrations do not match the on-disk scripts; restore the original files")
    return migrations[len(rows):]


def statements(script: str):
    start = 0
    for i, ch in enumerate(script):
        if ch == ";" and sqlite3.complete_statement(script[start:i + 1]):
            yield script[start:i + 1]
            start = i + 1
    if script[start:].strip():
        yield script[start:]


def guard(action, one, two, schema, source):
    # Only the runner may manage SQL transaction boundaries or its history.
    if action in {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT,
                  sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA}:
        return sqlite3.SQLITE_DENY
    if any(isinstance(value, str) and value.casefold() == HISTORY for value in (one, two)):
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and two == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def run_all(db: sqlite3.Connection, migrations: list[Migration]) -> list[str]:
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA trusted_schema = OFF")
    remaining = pending(db, migrations)
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(f"CREATE TABLE IF NOT EXISTS {HISTORY} ("
                   "version INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL)")
        for item in remaining:
            db.set_authorizer(guard)
            try:
                for stmt in statements(item.sql):
                    db.execute(stmt)
            except sqlite3.Error as exc:
                raise ValueError(f"{item.name}: {exc}") from exc
            finally:
                db.set_authorizer(None)
            db.execute(f"INSERT INTO {HISTORY} VALUES (?, ?, ?)", item.record())
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Foreign key check failed")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite quick_check did not return ok")
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return [item.name for item in remaining]


def plan(source: Path, directory: Path) -> dict:
    migrations = load_migrations(directory)
    with closing(open_readonly(source)) as db:
        remaining = pending(db, migrations)
    return {"pending": [item.name for item in remaining],
            "already_applied": len(migrations) - len(remaining)}


def apply(source: Path, directory: Path, destination: Path) -> dict:
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Output already exists: {destination}")
    migrations = load_migrations(directory)
    # A file in the destination directory makes the final hard-link install atomic
    # without ever replacing a path created by a concurrent process.
    fd, name = tempfile.mkstemp(prefix=".migration-", suffix=".sqlite3", dir=destination.parent)
    os.close(fd)
    stage = Path(name)
    try:
        with closing(open_readonly(source)) as original, closing(sqlite3.connect(stage, isolation_level=None)) as copy:
            original.backup(copy)
            copy.execute("PRAGMA journal_mode = DELETE")
            applied = run_all(copy, migrations)
        os.link(stage, destination)
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(str(stage) + suffix).unlink(missing_ok=True)
    return {"applied": applied, "output": str(destination), "source_changed": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "apply"):
        p = cmd.add_parser(mode)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--migrations", type=Path, required=True)
        if mode == "apply":
            p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = (plan(args.source, args.migrations) if args.mode == "plan"
                  else apply(args.source, args.migrations, args.output))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"migration-pipeline: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
