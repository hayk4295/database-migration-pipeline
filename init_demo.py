"""Create a new local example database or a separate incompatible variant."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("database", type=Path)
parser.add_argument("--invalid-row", action="store_true")
args = parser.parse_args()
with args.database.open("xb"):
    pass
with closing(sqlite3.connect(args.database)) as db, db:
    db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    db.execute("INSERT INTO items VALUES (1, ?)", (None if args.invalid_row else "Demo item",))
