# Native asyncio SQLAlchemy Dialect

`nzpy_extended` provides a native asyncio SQLAlchemy 2.0 dialect. It does not
run the synchronous driver in a thread: SQLAlchemy's greenlet bridge calls the
driver's native async connection and cursor methods through
`AsyncAdapt_dbapi_*` adapters and an `AsyncAdaptedQueuePool`.

## Install

```shell
pip install "nzpy_extended[sqlalchemy]"
```

The `sqlalchemy` extra installs `SQLAlchemy[asyncio]` (2.0.30 or newer within
the 2.0.x series), which includes `greenlet`.

## Connect

The async dialect is registered under two names:

- `netezza+nzpy_extended_async://` (explicit)
- `netezza+async://` (short)

```python
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

engine = create_async_engine(
    "netezza+nzpy_extended_async://user:password@host:5480/JUST_DATA",
    pool_pre_ping=True,
)

async with engine.connect() as conn:
    print((await conn.execute(text("SELECT 1"))).scalar())
```

Use `async with engine.begin()` for a committed transaction, or call
`await conn.commit()` / `await conn.rollback()` explicitly. The dialect turns
the driver's autocommit off for every pooled connection.

## AsyncSession

```python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload

Session = async_sessionmaker(engine, expire_on_commit=False)

async with Session() as session:
    session.add(parent)
    await session.commit()

async with Session() as session:
    parent = (
        await session.scalars(
            select(Parent).options(selectinload(Parent.children))
        )
    ).one()
    print(parent.name, [child.name for child in parent.children])
```

ORM mappings and sequences are the same as for the synchronous engine. Because
lazy loading cannot perform I/O outside `await`, relationship access must use
eager loaders such as `selectinload()` or `joinedload()`.

## Reflection

Reflection methods are synchronous dialect methods, so use `run_sync()`:

```python
from sqlalchemy import MetaData, Table, inspect

async with engine.connect() as conn:
    columns = await conn.run_sync(
        lambda sync_conn: inspect(sync_conn).get_columns("USERS")
    )
    users = await conn.run_sync(
        lambda sync_conn: Table(
            "USERS", MetaData(), autoload_with=sync_conn
        )
    )
```

`AsyncConnection.run_sync()` can also create and drop metadata:

```python
async with engine.begin() as conn:
    await conn.run_sync(Base.metadata.create_all)
```

## Streaming

`AsyncConnection.stream()` / `stream_scalars()` are supported through a
server-side cursor (`supports_server_side_cursors = True`): rows are fetched
lazily from the driver cursor instead of being buffered whole.

```python
result = await conn.stream(select(table))
async for row in result:
    ...
```

## Native connection access

`get_driver_connection()` unwraps the adapter, so
`await conn.get_raw_connection()` returns a proxy whose `driver_connection`
is the native `nzpy_extended.Connection`.

## Pooling, errors and cancellation

The dialect uses `sqlalchemy.pool.AsyncAdaptedQueuePool`. `pool_pre_ping`
works through the adapted `do_ping()` path; a closed native connection is
invalidated and replaced on the next checkout. The pool reuses the same
native connection across ordinary checkouts. A failed statement (for example
a missing table) is rolled back on return to the pool and the engine stays
usable. Cancelling a running query with `asyncio.wait_for`/task cancellation
leaves the engine usable; the next checkout replaces the connection if the
wire was desynchronised.

## Limitations

- Netezza has no `SAVEPOINT`; `AsyncSession.begin_nested()` raises
  `InvalidRequestError`.
- No `RETURNING`, identity columns, multi-row `VALUES`, or server-side
  prepared statements. Async bulk inserts use `executemany`; for DataFrames use
  `nzpy_extended.load_dataframe()` (see [pandas and NumPy](pandas.md)).
- `AsyncAdapt_dbapi_cursor` buffers a statement's result rows for ordinary
  (non-streaming) execution; use `conn.stream()` for lazy fetching.
- Async ORM relationship access requires eager loading.
- Alembic async environments are supported through `run_sync`
  (see [Alembic migrations](sqlalchemy_alembic.md)).

## Tests

```shell
pytest tests/test_sqlalchemy_async_dialect_unit.py -m unit -v
pytest tests/test_sqlalchemy_async_dialect_live.py -m smoke -v
```

The live suite covers async Core CRUD, `executemany`, transactions, reflection
through `run_sync`, streaming, pool reuse/pre-ping, error recovery,
concurrent sessions, cancellation, `AsyncSession`, sequences, relationships,
and reflected mappings.
