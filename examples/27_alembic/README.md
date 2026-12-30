# Alembic example for Netezza

```shell
pip install "nzpy_extended[alembic,sqlalchemy]"
export NZPY_ALEMBIC_URL="netezza+nzpy_extended://user:password@host:5480/JUST_DATA"
alembic -c examples/27_alembic/alembic.ini upgrade head
alembic -c examples/27_alembic/alembic.ini downgrade base
```

Async mode: use a `netezza+nzpy_extended_async://` URL and set
`NZPY_ALEMBIC_ASYNC=1`.

Notes:

- The environment imports
  `nzpy_extended.sqlalchemy_dialect.alembic_impl`, which registers the
  `netezza` dialect implementation with Alembic.
- `ADD COLUMN`/`DROP COLUMN` run outside a transaction block on Netezza, so
  migrations using them are not atomic.
- Indexes and CHECK constraints are excluded from autogenerate: Netezza has
  no `CREATE INDEX` and does not expose CHECK constraints in reflection.
- Changing a column type uses `MODIFY COLUMN`; changing nullability is not
  supported by `ALTER TABLE` on Netezza.

See `docs/sqlalchemy.md` (Alembic section) for details.
