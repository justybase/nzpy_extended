# Pandas and NumPy

Pandas works with `nzpy_extended` through the SQLAlchemy dialect
(`netezza+nzpy_extended://`) and through the driver's external-table bulk
loader.  Neither pandas nor numpy is a required dependency; install the
optional extra when needed:

```shell
pip install "nzpy_extended[pandas,sqlalchemy]"
```

The driver never imports pandas or numpy itself.  It recognizes numpy scalar
types and pandas missing markers (`NA`, `NaT`) by type metadata, converting
them to plain Python values or SQL `NULL` before rendering literals or
external-table rows.  Missing floats in `load_dataframe()` are also sent as
`NULL`, matching pandas semantics.

## Reading with `pandas.read_sql`

Use the synchronous SQLAlchemy engine:

```python
import pandas as pd
from sqlalchemy import create_engine

engine = create_engine(
    "netezza+nzpy_extended://user:password@host:5480/JUST_DATA"
)

frame = pd.read_sql_query(
    'SELECT "ID", "NAME", "AMOUNT" FROM "ORDERS" WHERE "ID" > 100',
    engine,
)

for chunk in pd.read_sql_query(
    'SELECT "ID", "NAME" FROM "ORDERS" ORDER BY "ID"',
    engine,
    chunksize=10_000,
):
    process(chunk)
```

`read_sql_query()` uses the driver's direct result decoding.  Numeric values
stay `Decimal` unless `coerce_float=True` (the pandas default), timestamps are
native datetimes, and `CHAR`/`VARCHAR` remain text.

For large results with `chunksize`, enable SQLAlchemy server-side streaming so
rows are fetched lazily by the driver instead of buffered by SQLAlchemy:

```python
with engine.connect().execution_options(stream_results=True) as connection:
    for chunk in pd.read_sql_query(query, connection, chunksize=10_000):
        process(chunk)
```

The synchronous and native asyncio dialects both support server-side cursors.
The async engine requires `run_sync` for pandas because pandas itself is
synchronous; for fully async pipelines use the asyncio connection API or
`load_dataframe()` with an async connection.

## Writing with `DataFrame.to_sql`

```python
from sqlalchemy import BigInteger, String

frame.to_sql(
    "ORDERS",
    engine,
    if_exists="replace",
    index=False,
    dtype={"ID": BigInteger(), "NAME": String(100)},
)
```

### Bulk writes through `load_data()`

Pandas' default `to_sql()` method inserts rows one by one through
`executemany`.  For Netezza, pass `method=to_sql_method()` to stream each chunk
through the external-table protocol instead:

```python
from nzpy_extended import to_sql_method

frame.to_sql(
    "ORDERS",
    engine,
    if_exists="append",
    index=False,
    chunksize=50_000,
    method=to_sql_method(),
)
```

`to_sql_method()` accepts the same bulk options as `load_data()`:
`delimiter`, `encoding`, `escape_char`, `temporary`, `distribute_on_random`,
and `logdir`.  It requires a synchronous SQLAlchemy engine
(`netezza+nzpy_extended://`).  The target table must already exist; pandas
creates it before inserting.

### Index handling

Netezza has no `CREATE INDEX`.  When SQLAlchemy DDL asks the dialect to create
or drop an index (for example `DataFrame.to_sql(index=True)`, which is pandas'
default), the dialect emits an `SAWarning` and skips the index statement
instead of failing.  Pass `index=False` to `to_sql()` to avoid the extra index
column and warning.  A `UniqueConstraint` declared on the table is still
created inline by `CREATE TABLE`; a standalone `Index(..., unique=True)` is
skipped like any other index.

## Loading DataFrames with `load_dataframe`

`load_dataframe()` is a thin wrapper around `load_data()` that selects the
requested DataFrame columns in order, normalizes numpy/pandas values, maps
pandas missing values (`NA`, `NaT`, `NaN`) to `NULL`, and streams rows without
copying the whole DataFrame.

Synchronous:

```python
import nzpy_extended.sync as nzpy

connection = nzpy.connect(...)
count = nzpy.load_dataframe(
    connection,
    frame,
    "STAGING_ORDERS",
    columns=[
        ("id", "BIGINT"),
        ("name", "VARCHAR(100)"),
        ("amount", "NUMERIC(18,2)"),
        ("event_ts", "TIMESTAMP"),
    ],
    temporary=True,
)
```

Asynchronous:

```python
import nzpy_extended as nzpy

connection = await nzpy.connect(...)
count = await nzpy.load_dataframe(
    connection,
    frame,
    "STAGING_ORDERS",
    columns=[("id", "BIGINT"), ("name", "VARCHAR(100)")],
)
```

`columns` defaults to the DataFrame columns (as names).  With explicit
`(name, type)` pairs the table is created when missing; with names only, the
existing table catalog supplies types or `load_data()` infers them from the
rows.  Column names must be valid Netezza identifiers; quote names that need
special characters as described in the [bulk loading guide](load_data.md).
Empty DataFrames follow `load_data()` rules: an explicit schema or an existing
table is required, otherwise inference raises `ProgrammingError`.

`load_dataframe()` is also available as `nzpy_extended.load_dataframe` for the
async API and `nzpy_extended.sync.load_dataframe` for the sync API.

## Type behavior

- Numpy integer, float, bool, string, datetime64, and timedelta64 scalars are
  converted to their Python equivalents.  `numpy.float64` is rendered as a
  number rather than `np.float64(...)`.
- `pandas.NA`, `pandas.NaT`, `numpy.datetime64("NaT")`, and
  `numpy.timedelta64("NaT")` become SQL `NULL`.
- `DataFrame` missing floats (`NaN`) become `NULL` in `load_dataframe()` and
  `to_sql_method()`.  Generic `load_data()` still rejects `float("nan")` as
  before because Netezza cannot store NaN; convert NaN to `None` when calling
  `load_data()` directly.
- `numpy`/`pandas` remain optional runtime dependencies.  The helpers can be
  imported without them; values are only inspected when passed to the driver.

## Limitations

- `to_sql_method()` is synchronous only; pandas has no async `to_sql`.
- Netezza `CHAR`/`NCHAR` columns are blank-padded by the server; pandas returns
  the padded strings.
- `DataFrame.to_sql()` maps pandas `timedelta64` columns to integer
  nanoseconds (with a pandas warning), matching pandas' generic SQLAlchemy
  behavior.
- `TIMESTAMP(timezone=True)` is rendered as plain `TIMESTAMP` because Netezza
  rejects `TIMESTAMPTZ` as a column type.
- Async engines can read/write through `load_dataframe()`; `to_sql_method()`
  requires the synchronous engine.

## Tests

```shell
pytest tests/test_pandas_support_unit.py -m unit -v
pytest tests/test_pandas_support_live.py -m smoke -v
```

The live tests require `NZ_DEV_HOST`, `NZ_DEV_PORT`, `NZ_DEV_DATABASE`,
`NZ_DEV_USER`, and `NZ_DEV_PASSWORD` and create/drop their own tables. The
runnable example is in `examples/28_pandas_sqlalchemy/`.
