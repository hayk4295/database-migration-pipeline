from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from pipeline import apply, plan, statements

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.db"
        self.output = self.root / "output.db"
        self.migrations = self.root / "migrations"
        self.migrations.mkdir()
        for sample in SAMPLES.glob("*.sql"):
            (self.migrations / sample.name).write_bytes(sample.read_bytes())
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
            db.execute("INSERT INTO items VALUES (1, 'demo')")

    def cli(self, mode, output=None):
        args = [sys.executable, str(ROOT / "pipeline.py"), mode, "--source",
                str(self.source), "--migrations", str(self.migrations)]
        if output is not None:
            args += ["--output", str(output)]
        return subprocess.run(args, capture_output=True, text=True, timeout=10)

    def test_cli_applies_real_schema_and_leaves_source_unchanged(self):
        before = self.source.read_bytes()
        result = self.cli("plan")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["pending"]), 2)
        result = self.cli("apply", self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["applied"]), 2)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(plan(self.output, self.migrations)["pending"], [])
        with closing(sqlite3.connect(self.output)) as db:
            self.assertEqual(db.execute("SELECT * FROM items").fetchall(), [(1, "demo")])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO items VALUES (2, NULL)")

    def test_legacy_null_row_blocks_migration_and_leaves_no_output(self):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE items SET name = NULL")
        before = self.source.read_bytes()
        result = self.cli("apply", self.output)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("002_require_item_name.sql", result.stderr)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse(list(self.root.glob(".migration-*")))

    def test_applied_script_change_is_rejected(self):
        apply(self.source, self.migrations, self.output)
        script = self.migrations / "001_initial_items.sql"
        script.write_text(script.read_text() + "\n-- edited\n")
        with self.assertRaisesRegex(ValueError, "do not match"):
            plan(self.output, self.migrations)

    def test_never_replaces_existing_output(self):
        self.output.write_bytes(b"unchanged")
        with self.assertRaises(FileExistsError):
            apply(self.source, self.migrations, self.output)
        self.assertEqual(self.output.read_bytes(), b"unchanged")

    def test_migrations_cannot_manage_the_outer_transaction(self):
        (self.migrations / "003_disallowed.sql").write_text("COMMIT;")
        with self.assertRaisesRegex(ValueError, "not authorized"):
            apply(self.source, self.migrations, self.output)
        self.assertFalse(self.output.exists())

    def test_parser_keeps_quoted_semicolons(self):
        sql = "CREATE TABLE x (t TEXT); INSERT INTO x VALUES ('a;b');"
        with closing(sqlite3.connect(":memory:")) as db:
            for statement in statements(sql):
                db.execute(statement)
            self.assertEqual(db.execute("SELECT t FROM x").fetchone(), ("a;b",))
