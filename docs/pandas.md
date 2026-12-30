# Pandas and NumPy

Pandas works with `nzpy_extended` through the SQLAlchemy dialect
(`netezza+nzpy_extended://`) and through the driver's external-table bulk
loader.  Pandas, numpy and PyArrow are optional dependencies; the `pandas`
extra installs pandas and PyArrow (used by pandas' `dtype_backend="pyarrow"`
extension dtypes):

```shell
pip install "nzpy_extended[pandas,sqlalchemy]"
```

The driver never imports pandas, numpy or PyArrow itself.  It recognizes numpy
and PyArrow scalar types and pandas missing markers (`NA`, `NaT`) by type
metadata, converting them to plain Python values or SQL `NULL` before
rendering literals or external-table rows.  Missing floats in `load_dataframe()`
are also sent as `NULL`, matching pandas semantics.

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

Pandas' PyArrow dtype backend works for reads as well:

```python
frame = pd.read_sql_query(query, engine, dtype_backend="pyarrow")
```

## Writing with `DataFrame.to_sql`

Pandas' default `to_sql()` method inserts rows one by one through
`executemany`.  For Netezza, the `nzpy_extended.to_sql()` wrapper sets the
external-table method and `index=False` by default:

```python
from sqlalchemy import BigInteger, String
import nzpy_extended

nzpy_extended.to_sql(
    frame,
    "ORDERS",
    engine,
    if_exists="replace",
    dtype={"ID": BigInteger(), "NAME": String(100)},
)
```

The wrapper accepts `schema`, `if_exists`, `index`, `index_label`, `chunksize`,
`dtype`, and `method`.  `if_exists` supports `fail`, `replace`, `append`, and
`delete_rows` through pandas; `MultiIndex` columns work with `index=True` and
`index_label`.

### Bulk writes through `load_data()`

Pass `method=to_sql_method()` explicitly to `DataFrame.to_sql()` when calling
pandas directly:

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
copying the whole DataFrame.  When the table is missing it derives the column
types from the pandas dtypes automatically:

```python
import nzpy_extended.sync as nzpy

connection = nzpy.connect(...)
count = nzpy.load_dataframe(connection, frame, "STAGING_ORDERS")
```

Asynchronous:

```python
import nzpy_extended as nzpy

connection = await nzpy.connect(...)
count = await nzpy.load_dataframe(connection, frame, "STAGING_ORDERS")
```

`columns` defaults to the DataFrame columns in order.  Use `columns` to select
or reorder columns; entries may be names (their types are inferred) or explicit
`(name, type)` pairs.  `dtype` applies explicit types without changing the
column list: either one type string for all selected columns or a
`{column: type}` mapping.  Precedence is explicit `(name, type)` entry, then
`dtype`, then inference from the pandas dtype.

```python
nzpy.load_dataframe(
    connection,
    frame,
    "STAGING_ORDERS",
    columns=["id", "name", "amount", "event_ts"],
    dtype={"id": "BIGINT", "name": "VARCHAR(100)"},
)
```

### Automatic type mapping

| pandas dtype | Netezza type |
|---|---|
| `Int8`, `UInt8`/`UInt16` | `BYTEINT` (signed), `SMALLINT`/`INTEGER` (unsigned) |
| `Int16`, `Int32`, `Int64` | `SMALLINT`, `INTEGER`, `BIGINT` |
| `UInt32`, `UInt64` | `BIGINT`, `NUMERIC(20,0)` |
| `Float32`, `Float64`/`float64` | `REAL`, `DOUBLE PRECISION` |
| `bool`/`boolean` | `BOOLEAN` |
| `datetime64` (naive) | `TIMESTAMP` |
| string/object columns | `VARCHAR(n)` or `NVARCHAR(n)` based on values and encoding |
| object columns with dates/decimals/numbers | corresponding `DATE`/`TIMESTAMP`/`NUMERIC`/integer type |
| `int*`/`uint*` `[pyarrow]` | same integer mapping as numpy dtypes |
| `float`/`halffloat`/`double` `[pyarrow]` | `REAL`, `DOUBLE PRECISION` |
| `bool` `[pyarrow]` | `BOOLEAN` |
| `decimal128(p,s)`/`decimal256(p,s)` | `NUMERIC(p,s)` (from the Arrow dtype; maximum 38 digits) |
| `date32`/`date64` `[pyarrow]` | `DATE` |
| `time32`/`time64` `[pyarrow]` | `TIME` |
| `timestamp` `[pyarrow]` (naive) | `TIMESTAMP`; timezone-aware is rejected |
| `dictionary<..., T>` `[pyarrow]` | inferred from the dictionary value type `T` |
| `string`/`large_string` `[pyarrow]` | `VARCHAR(n)` or `NVARCHAR(n)` from values/encoding |
| `null` `[pyarrow]` | `VARCHAR(255)` |

For string/object columns, the helper scans the non-null values to choose a
length and charset: latin-9-compatible text uses `VARCHAR(n)` (byte length) and
text requiring characters outside latin-9 uses `NVARCHAR(n)` (character
length, maximum 16 000).  When a DataFrame mixes both, `load_data()` selects
the `INTERNAL` external-table encoding automatically.  An explicit `encoding`
(`UTF8`, `LATIN9`, `INTERNAL`) is honoured: with `UTF8` all text columns become
`NVARCHAR(n)`; with `LATIN9`, text outside latin-9 raises `DataError`.  Values
exceeding `VARCHAR(64000)`/`NVARCHAR(16000)` raise `DataError` before any DDL
is sent.  Object columns are inspected in full for inference; pass explicit
`columns` with `(name, type)` pairs to skip value scanning for large frames.

Timezone-aware datetime columns (and timezone-aware values inside object
columns) are rejected with `DataError` because Netezza `TIMESTAMP` is naive;
convert to UTC and drop `tzinfo` first.  Pandas `timedelta64` columns are also
rejected for automatic `load_dataframe()` schema creation; convert them to a
numeric representation (for example seconds or integer nanoseconds) and pass an
explicit type if needed.

Column names must be valid Netezza identifiers; quote names that need special
characters as described in the [bulk loading guide](load_data.md).  Empty
DataFrames create the table from their dtypes when missing and load zero rows.

`load_dataframe()` is also available as `nzpy_extended.load_dataframe` for the
async API and `nzpy_extended.sync.load_dataframe` for the sync API.

### PyArrow-backed pandas columns

DataFrames created with `dtype_backend="pyarrow"` (or individual
`pd.ArrowDtype(...)` columns) work with `load_dataframe()`, `nzpy_extended.to_sql()`,
`to_sql_method()`, and PyArrow scalars work in parameters and `load_data()`
rows.  The driver reads the Arrow dtype metadata from pandas without importing
PyArrow itself; it maps scalar and dictionary Arrow types as shown in the
table above.  Arrow decimal precision/scale is taken from the Arrow dtype, not
from the sampled values.

`binary`, `duration`, nested types (`list`, `struct`, `map`, unions), and
timezone-aware timestamps are rejected with `DataError` for automatic
`load_dataframe()` schema creation; convert them to a supported text/numeric
representation (or pass explicit columns only where the target can store the
converted values) first.  Direct `pyarrow.Table` objects are not accepted; pass
a pandas DataFrame.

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

- `to_sql_method()` and `to_sql()` are synchronous only; pandas has no async
  `to_sql`.  Use `load_dataframe()` with an async connection for bulk writes.
- Netezza `CHAR`/`NCHAR` columns are blank-padded by the server; pandas returns
  the padded strings.
- `DataFrame.to_sql()` maps pandas `timedelta64` columns to integer
  nanoseconds (with a pandas warning), matching pandas' generic SQLAlchemy
  behavior.  `load_dataframe()` rejects timedelta columns during automatic
  schema creation.
- `TIMESTAMP(timezone=True)` is rendered as plain `TIMESTAMP` by the SQLAlchemy
  dialect because Netezza rejects `TIMESTAMPTZ` as a column type;
  `load_dataframe()` rejects timezone-aware datetime columns instead of
  silently dropping the zone.
- Automatic `load_dataframe()` typing scans object/string columns to determine
  their length and encoding.  Supply explicit `(name, type)` columns to skip
  that scan.
- PyArrow-backed binary, duration, nested, and timezone-aware columns are
  rejected during automatic schema inference; direct `pyarrow.Table` input is
  not supported.

## Benchmark

Compare the three write paths on a live appliance:

```shell
python tools/pandas_benchmark.py --rows 2000 --iterations 5
```

The script measures `DataFrame.to_sql()` (row-by-row `executemany`),
`nzpy_extended.to_sql()` (external-table bulk insert), and
`nzpy_extended.sync.load_dataframe()`, and prints JSON plus a summary table.
Results depend on row count, network, and appliance load.

## Tests

```shell
pytest tests/test_pandas_support_unit.py -m unit -v
pytest tests/test_pandas_support_live.py -m smoke -v
```

The live tests require `NZ_DEV_HOST`, `NZ_DEV_PORT`, `NZ_DEV_DATABASE`,
`NZ_DEV_USER`, and `NZ_DEV_PASSWORD` and create/drop their own tables; the
PyArrow tests additionally require `pyarrow` (included in the `pandas` and
`test` extras). The runnable example is in `examples/28_pandas_sqlalchemy/`.
