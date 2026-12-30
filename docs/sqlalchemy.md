# SQLAlchemy Dialect

`nzpy_extended` ships a synchronous SQLAlchemy 2.0 dialect named `netezza`.
SQLAlchemy is an optional dependency; importing the driver does not import it.

The dialect covers SQLAlchemy Core, `Inspector` reflection, ORM, and a native
asyncio implementation. The live facts behind the design are recorded in the
[Phase 0](sqlalchemy_dialect_phase0.md) and
[Phase 2](sqlalchemy_dialect_phase2.md) findings. Dedicated guides cover
[ORM](sqlalchemy_orm.md), [native asyncio](sqlalchemy_async.md),
[Alembic migrations](sqlalchemy_alembic.md), and [pandas and NumPy](pandas.md).

## Install

```shell
pip install "nzpy_extended[sqlalchemy]"
```

From a source checkout:

```shell
pip install -e ".[sqlalchemy]"
```

The extra requires SQLAlchemy **2.0.30 or newer** (`>=2.0.30,<2.2`); the
async connector uses the `AsyncAdapt_dbapi_*` API introduced in 2.0.30. The
dialect is tested against SQLAlchemy 2.0.30, 2.0.59, and 2.1.10, on Python
3.11–3.15.

The package registers two synchronous SQLAlchemy entry points, both resolving
to `NetezzaDialect`:

- `netezza+nzpy_extended://` (explicit driver name)
- `netezza://` (short name)

The async entry points are `netezza+nzpy_extended_async://` and
`netezza+async://`.

## Connect

```python
from sqlalchemy import create_engine, text

engine = create_engine(
    "netezza+nzpy_extended://user:password@host:5480/JUST_DATA",
    pool_pre_ping=True,
)

with engine.connect() as conn:
    print(conn.execute(text("SELECT 1")).scalar())
```

The dialect turns the driver's `autocommit` off for each DB-API connection, so
SQLAlchemy owns transaction boundaries. Use `engine.begin()` or call
`Connection.commit()` / `Connection.rollback()` explicitly. The driver starts
the server transaction lazily on the first statement.

Connection options can be passed in the URL query string:

| URL option | Driver argument | Type |
|---|---|---|
| `application_name` | `application_name` | text |
| `char_varchar_encoding` | `char_varchar_encoding` | text |
| `client_encoding` | `client_encoding` | text |
| `connect_timeout` | `connect_timeout` | seconds |
| `datestyle` | `datestyle` | text |
| `loglevel` | `logLevel` | integer |
| `max_prepared_statements` | `max_prepared_statements` | integer |
| `pgoptions` | `pgOptions` | text |
| `securitylevel` | `securityLevel` | integer |
| `send_client_os_user` | `send_client_os_user` | boolean |
| `ssl_target_host` | `ssl_target_host` | text |
| `ssl_verify` | `ssl_verify` | boolean |
| `tcp_keepalive` | `tcp_keepalive` | boolean |
| `timeout` | `timeout` | seconds |
| `unix_sock` | `unix_sock` | path |

Booleans accept `1`/`0`, `true`/`false`, `yes`/`no`, and `on`/`off`. Unknown
or repeated options are rejected so that typos do not silently fall back to
driver defaults. Use `sqlalchemy.engine.URL.create()` when the password
contains characters that need escaping.

## Core example

```python
from sqlalchemy import (
    BigInteger, Column, MetaData, Sequence, String, Table,
    create_engine, select,
)

engine = create_engine("netezza+nzpy_extended://user:password@host:5480/JUST_DATA")
metadata = MetaData()
users = Table(
    "users",
    metadata,
    Column("id", BigInteger, Sequence("users_id_seq"), primary_key=True),
    Column("name", String(100), nullable=False),
    netezza_distribute_on=["id"],
)
metadata.create_all(engine)

with engine.begin() as conn:
    conn.execute(users.insert(), [{"name": "alpha"}, {"name": "beta"}])

with engine.connect() as conn:
    rows = conn.execute(
        select(users.c.id, users.c.name).order_by(users.c.id)
    ).all()
    print(rows)  # [(1, 'alpha'), (2, 'beta')]
```

Netezza has no `RETURNING`, identity columns, or multi-row `VALUES`. SQLAlchemy
therefore uses DB-API `executemany` for multi-row inserts, and
`insertmanyvalues` is disabled. A client-side `Sequence` is the supported way
to generate primary keys; `Sequence.next_value()` compiles to
`NEXT VALUE FOR <sequence>`.

## Streaming

Both the synchronous and asyncio dialects set `supports_server_side_cursors`.
The driver already reads rows lazily from the protocol, so
`conn.execution_options(stream_results=True)`, `Connection.stream()`, and
`yield_per()` work without buffering the whole result set:

```python
with engine.connect().execution_options(stream_results=True) as conn:
    result = conn.exec_driver_sql("SELECT id, name FROM orders ORDER BY id")
    for id_, name in result.yield_per(5_000):
        process(id_, name)
```

`pandas.read_sql_query(..., chunksize=...)` uses a server-side cursor when the
connection has `stream_results=True`. See [pandas and NumPy](pandas.md).

## Reflection

`Inspector` and `Table(..., autoload_with=engine)` use the Netezza system
catalog:

```python
from sqlalchemy import MetaData, Table, inspect

inspector = inspect(engine)
print(inspector.get_table_names())
print(inspector.get_columns("USERS"))

metadata = MetaData()
users = Table("users", metadata, autoload_with=engine)
print(users.primary_key)
```

Reflection covers schemas, tables, external tables, views, materialized views,
columns, primary keys, unique constraints, foreign keys, table and column
comments, sequences, and `DISTRIBUTE ON` / `ORGANIZE ON` options:

```python
options = inspector.get_table_options("USERS")
# {'netezza_distribute_on': ['ID'], 'netezza_organize_on': ['CREATED_AT']}
```

Notes:

- `get_indexes()` returns `[]` because Netezza rejects `CREATE INDEX`; zone maps
  are not SQL indexes. If SQLAlchemy tries to create or drop an index (for
  example `DataFrame.to_sql()` with its default `index=True`), the dialect
  emits an `SAWarning` and skips the index DDL instead of sending a statement
  Netezza rejects. `get_check_constraints()` also returns `[]` because
  `CHECK` constraints are not exposed in `_v_relation_keydata`.
- Materialized views are listed by `get_materialized_view_names()`, not
  `get_view_names()`. They are dropped with `DROP VIEW` on Netezza.
- Temporary tables are listed by `get_temp_table_names()` on the connection that
  created them. `CREATE TEMP VIEW` is not supported.
- Server defaults are returned as catalog text (for example
  `'1.5'::NUMERIC(2,1)`), not as Python values.
- Unknown column types become `NullType` and emit an `SAWarning`.

## ORM

SQLAlchemy 2.0 ORM mappings work over the same dialect. Use a client-side
`Sequence` for generated primary keys:

```python
from sqlalchemy import BigInteger, Sequence, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("users_id_seq"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
```

`Session`, `select()`, relationships (including composite keys,
self-referential and many-to-many), eager loaders, `add_all()`, `merge()`,
bulk ORM update/delete, `with_loader_criteria`, optimistic-locking version
counters, rollback, and reflected-table mappings are covered by the live ORM
tests. See [SQLAlchemy ORM](sqlalchemy_orm.md) for examples and async-specific
loading rules.

## Alembic

Install `nzpy_extended[alembic]` and import
`nzpy_extended.sqlalchemy_dialect.alembic_impl` in your Alembic `env.py`.
The implementation supports create/drop table, sequences, comments,
`DISTRIBUTE ON` / `ORGANIZE ON`, add/drop column (outside a transaction
block, as Netezza requires), and type changes via `MODIFY COLUMN`, for both
sync and async environments. See [Alembic migrations](sqlalchemy_alembic.md)
and `examples/27_alembic/`.

## Native asyncio

The package registers the async dialect as
`netezza+nzpy_extended_async://` (short name `netezza+async://`). It uses the
driver's native async connection and SQLAlchemy's `AsyncAdaptedQueuePool`:

```python
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine(
    "netezza+nzpy_extended_async://user:password@host:5480/JUST_DATA"
)

async with engine.connect() as conn:
    print((await conn.execute(text("SELECT 1"))).scalar())
```

Reflection uses `run_sync`, and `AsyncSession` works with the usual SQLAlchemy
2.0 async patterns. See [Native asyncio](sqlalchemy_async.md).

## DDL options

`Table` accepts two Netezza-specific options:

```python
Table(
    "events",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("created_at", DateTime),
    netezza_distribute_on=["id"],
    netezza_organize_on=["created_at"],
)
```

They render as `DISTRIBUTE ON (...)` and `ORGANIZE ON (...)` after the column
list. Both accept a column name or a sequence of names.

## Type mapping

| SQLAlchemy type | Netezza DDL | Notes |
|---|---|---|
| `Integer`, `BigInteger`, `SmallInteger` | same | |
| `BYTEINT` | `BYTEINT` | signed 8-bit integer |
| `Numeric`, `Decimal` | `NUMERIC(p, s)` | results are `Decimal` |
| `Float`, `Double`, `REAL` | `DOUBLE PRECISION`, `REAL` | `FLOAT(p)` is not accepted by the server |
| `Boolean` | `BOOLEAN` | |
| `String`, `Unicode`, `Text`, `UnicodeText` | `VARCHAR(n)` | `TEXT` and missing lengths become `VARCHAR(64000)` |
| `CHAR` | `CHAR(n)` | missing length becomes `CHAR(1)` |
| `NCHAR`, `NVARCHAR` | `NATIONAL CHARACTER(n)` / `NATIONAL CHARACTER VARYING(n)` | maximum 16 000 |
| `LargeBinary`, `BINARY`, `VARBINARY` | `BINARY VARYING(n)` | maximum 64 000 |
| `ST_GEOMETRY` | `ST_GEOMETRY(n)` | results are raw `bytes` |
| `Date`, `Time`, `DateTime`, `TIMESTAMP` | `DATE`, `TIME`, `TIMESTAMP` | `TIMESTAMP` is naive |
| `TIMETZ` | `TIME WITH TIME ZONE` | results are `datetime.time` with `tzinfo` |
| `INTERVAL` | `INTERVAL` | results are `timedelta` |

`TIMESTAMP(timezone=True)` is still rendered as plain `TIMESTAMP`; Netezza
rejects `TIMESTAMPTZ` as a column type. `INTERVAL` values with a month
component are converted using 30 days per month because `timedelta` cannot
represent months.

## Current limitations

- No `RETURNING`, identity columns, or server-side prepared statements. Values
  are rendered as SQL literals, so `supports_statement_cache` is `False`.
- Netezza has no `SAVEPOINT`; `begin_nested()` raises `InvalidRequestError`.
  SQLAlchemy's `supports_savepoints` is `False`.
- Reflection cannot report indexes or check constraints because Netezza does
  not expose them (see above).
- `CHAR`/`NCHAR` values are blank-padded by the server; the driver returns the
  padded string.
- Async ORM relationship access must use eager loaders (`selectinload`,
  `joinedload`, ...); lazy loading cannot perform I/O outside `await`.
- Only the `AUTOCOMMIT` and `READ COMMITTED` isolation levels are exposed
  (mapped to the driver's autocommit flag); Netezza offers no
  `SET TRANSACTION ISOLATION LEVEL` through this driver.
- Plain `CHAR`/`VARCHAR` data is limited to the database charset (LATIN9 on
  the probe appliance): characters outside it are substituted by the server.
  `NCHAR`/`NVARCHAR` carry UTF-8 on the wire and round-trip full Unicode with
  the default connection settings.

## Tests

```shell
pytest tests/test_sqlalchemy_dialect_unit.py -m unit -v
pytest tests/test_sqlalchemy_reflection_unit.py -m unit -v
pytest tests/test_sqlalchemy_async_dialect_unit.py -m unit -v
pytest tests/test_sqlalchemy_dialect_live.py -m smoke -v
pytest tests/test_sqlalchemy_reflection_live.py -m smoke -v
pytest tests/test_sqlalchemy_orm_live.py -m smoke -v
pytest tests/test_sqlalchemy_async_dialect_live.py -m smoke -v
pytest tests/test_sqlalchemy_alembic_live.py -m smoke -v
```

Live tests require `NZ_DEV_HOST`, `NZ_DEV_PORT`, `NZ_DEV_DATABASE`,
`NZ_DEV_USER`, and `NZ_DEV_PASSWORD` and create/drop their own tables, views,
materialized view, and sequence. The Phase 2 catalog probe is rerunnable with
`python tools/sqlalchemy_reflection_probe.py`.
