# SQLAlchemy Alembic Migrations

`nzpy_extended` ships an Alembic implementation for the `netezza` dialect.
Install the extra:

```shell
pip install "nzpy_extended[alembic]"
```

## Environment setup

Your Alembic `env.py` must import the implementation module once so Alembic
can find the `netezza` dialect implementation:

```python
import nzpy_extended.sqlalchemy_dialect.alembic_impl  # noqa: F401
```

The package also registers an `alembic.plugins` entry point, but the explicit
import is the reliable path in every Alembic version.

For synchronous migrations, configure the context with
`transactional_ddl=False` and run migrations from a plain
`engine.connect()` connection (not `engine.begin()`):

```python
with connectable.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
        transactional_ddl=False,
    )
    with context.begin_transaction():
        context.run_migrations()
```

For asynchronous migrations, use `create_async_engine()` with a
`netezza+nzpy_extended_async://` URL and drive the synchronous context through
`AsyncConnection.run_sync(...)`. A complete working pair of templates lives in
`examples/27_alembic/` (sync by default; set `NZPY_ALEMBIC_ASYNC=1` and an
async URL for the async path).

## What works

- `op.create_table(...)` / `op.drop_table(...)`, including
  `netezza_distribute_on` (including `"RANDOM"`) and `netezza_organize_on`.
- Sequences: create them with `op.execute("CREATE SEQUENCE ...")` and use
  `sa.Sequence(...)` defaults; `NEXT VALUE FOR` is used at insert time.
- Comments via `comment=` on tables/columns (the dialect emits
  `COMMENT ON ...`, which Netezza supports).
- `op.add_column(...)` and `op.drop_column(...)`: Netezza forbids these
  inside a transaction block, so the implementation commits any open
  transaction, switches the connection to the `AUTOCOMMIT` isolation level,
  runs the DDL, and restores `READ COMMITTED`. `DROP COLUMN` appends the
  `CASCADE` behaviour Netezza requires.
- `op.alter_column(..., type_=...)` uses Netezza's
  `ALTER TABLE ... MODIFY COLUMN ...` spelling.
- Autogenerate compares tables, columns (including types parsed from
  `format_type`), primary keys, unique constraints, foreign keys, comments,
  sequences, and `DISTRIBUTE ON` / `ORGANIZE ON` options. Reflection of these
  objects is batched (`get_multi_*`).

## Limitations

- Migrations using `ADD COLUMN` / `DROP COLUMN` are **not atomic**: the open
  transaction is committed before the DDL runs outside a transaction block.
- `op.create_index(...)` raises a clear `CommandError`: Netezza rejects
  `CREATE INDEX`. Model uniqueness with unique constraints instead.
- CHECK constraints can be created in DDL, but Netezza does not expose them
  in `_v_relation_keydata`, so reflection cannot see them. Exclude them from
  autogenerate with an `include_object` filter (the example env does this
  for both indexes and check constraints) or they will reappear as diffs.
- Changing column nullability is not supported by Netezza `ALTER TABLE`;
  the implementation raises a clear error. Recreate the table/column.
- Server defaults are compared as catalog text (for example
  `'1.5'::NUMERIC(2,1)`); prefer `compare_server_default=False` (the
  Alembic default) unless your defaults are written in catalog form.
- There is no `SAVEPOINT` on Netezza; do not wrap migrations in nested
  transactions.

## Tests

```shell
pytest tests/test_sqlalchemy_alembic_unit.py -m unit -v
pytest tests/test_sqlalchemy_alembic_live.py -m smoke -v
```

The live suite covers operations (create/add/alter/drop), autogenerate drift
detection in a dedicated schema, and a full script `upgrade head` /
`downgrade base` cycle on a disposable database.
