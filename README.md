# SQLite Database Migration Pipeline

Run versioned SQLite migrations against a new copy, not against the source database. The CLI plans pending migrations, applies the entire batch transactionally, checks foreign keys and database integrity, and saves the output only if every check passes.

## Run a migration drill

Python 3.10+, no packages to install. Use fresh output names.

```text
python init_demo.py input.db
python pipeline.py plan --source input.db --migrations .
python pipeline.py apply --source input.db --migrations . --output reviewed.db
python pipeline.py plan --source reviewed.db --migrations .
```

The final plan has no pending migrations. The demo makes an existing item's name mandatory and preserves valid rows.

To see a real rollback, run the initializer with `--invalid-row` and a different database name, then try applying to a new output. The SQL copy rejects the null value. No output is installed and the input file stays unchanged.

## Design choices

- Use contiguous names such as `001_initial_items.sql`; tracked scripts cannot be edited after application without triggering a checksum mismatch.
- Open the source read-only and use SQLite's backup API. The proposed output must not already exist. A hard link installs the verified file atomically without replacement; use a local filesystem that supports hard links.
- Supply trusted migration SQL only; the runner owns transactions and does not allow SQL scripts to attach other databases or write the history table. This is a predeployment check, not a sandbox for untrusted SQL or an automatic production release system.
- The demo's table rebuild is deliberately small. Real migrations must preserve relevant triggers, indexes, views, and application constraints.

```text
python -m unittest discover -v
```
