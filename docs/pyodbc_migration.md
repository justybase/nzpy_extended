# Migrating from pyodbc to nzpy_extended

This guide is for code that talks to Netezza through `pyodbc` and the vendor
`NetezzaSQL` ODBC driver, and wants to move to `nzpy_extended`.

Everything below was verified against a real appliance
(`Release 11.2.2.1 [Build 20]`, ODBC driver `11.2.3.3-IF1 [Build 21]`,
`pyodbc` 5.5.0, Python 3.11). The same claims are encoded as executable tests
in [`tests/test_pyodbc_comparison.py`](../tests/test_pyodbc_comparison.py), so
they cannot quietly rot.

**Short version:** for most queries you only change the connection call. The
values that come back are *better* than pyodbc's, and a few behavioral
differences need a one-line change each. The one thing to audit is code that
already works around the ODBC driver's bugs — those workarounds must be
removed, not ported.

## 0. What you need

| Requirement | Migrating the application | Running the comparison tests |
|---|---|---|
| `nzpy_extended` | required | required |
| Python | 3.11+ | 3.11+ |
| Netezza ODBC driver (`NetezzaSQL`) | **not needed** | required |
| `pyodbc` | **not needed** | required (`pip install -e ".[test,odbc]"`) |
| Rust toolchain | not needed (wheel ships the decoder) | not needed |
| Network access to the appliance | required | required |
| `NZ_DEV_*` environment variables | optional (pass keywords) | required |

The important consequence: **once the migration is done you can uninstall the
ODBC driver and `pyodbc` entirely.** The ODBC driver is only needed if you
want to run the differential comparison suite, which is a development-time
tool, not a runtime dependency.

---

## 1. Install

```shell
python -m pip install nzpy_extended
```

`nzpy_extended` is pure Python plus an optional Rust decoder wheel. **You no
longer need the Netezza ODBC driver, ODBC driver manager, or `pyodbc` at all.**
That removes the usual ODBC installation, DSN configuration, and the 32/64-bit
driver mismatch class of problems.

## 2. The connection call

pyodbc builds a connection string; `nzpy_extended` takes keyword arguments.

```python
# before — pyodbc
import pyodbc

conn = pyodbc.connect(
    "DRIVER={NetezzaSQL};SERVER=nzhost;PORT=5480;"
    "DATABASE=JUST_DATA;UID=admin;PWD=secret;",
    autocommit=True,
)
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM sales")
print(cur.fetchone()[0])
```

```python
# after — nzpy_extended (synchronous API, same shape as pyodbc)
import nzpy_extended.sync as nzpy

conn = nzpy.connect(
    user="admin",
    password="secret",
    host="nzhost",
    port=5480,
    database="JUST_DATA",
)
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM sales")
print(cur.fetchone()[0])
```

### Connection string → keyword mapping

| ODBC connection-string key | `nzpy_extended` argument | Notes |
|---|---|---|
| `DRIVER={NetezzaSQL}` | — | No ODBC driver involved anymore |
| `SERVER` | `host` | Same value |
| `PORT` | `port` | Default `5480` |
| `DATABASE` | `database` | |
| `UID` | `user` | |
| `PWD` | `password` | |
| `SecurityLevel` | `securityLevel` | `0` plain, `1` preferred, `2`/`3` required. See [TLS](#7-tls-and-securitylevel) |
| `SSLMode` | `ssl={"ssl_allow_fallback": ...}` | See [TLS](#7-tls-and-securitylevel) |
| `QueryTimeout` | `timeout` (on connection or cursor) | Seconds, per statement |
| `LoginTimeout` | `connect_timeout` | Seconds, TCP connect + handshake |
| `CharVarcharEncoding` | `char_varchar_encoding` | `"latin9"` (default, matches a LATIN9 database) or `"utf8"`; see [encoding](#6-text-encoding-and-unicode) |
| `ApplicationName` | `application_name` | |
| `ClientType` | — | Not exposed; Guardium clients should keep using pyodbc |

A helper that keeps the old connection string working:

```python
from urllib.parse import parse_qs

import nzpy_extended.sync as nzpy

_KEYS = {
    "SERVER": "host",
    "PORT": "port",
    "DATABASE": "database",
    "UID": "user",
    "PWD": "password",
    "ApplicationName": "application_name",
}


def connect_from_odbc_string(odbc_string: str):
    raw = {}
    for part in odbc_string.strip(";").split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            raw[key.strip().strip("{}")] = value.strip().strip("{}")
    kwargs = {
        target: raw[source]
        for source, target in _KEYS.items()
        if source in raw
    }
    kwargs["port"] = int(kwargs.get("port", 5480))
    return nzpy.connect(**kwargs)
```

> Passwords passed on a plain connection are sent unencrypted. The driver logs
> a warning; use `securityLevel=2` to enforce TLS.

## 3. Types: what comes back differently

This is the part that matters most, and it is mostly good news. Measured
cell-by-cell against the ODBC driver:

| SQL type | pyodbc (`NetezzaSQL` 11.2.3.3) | nzpy_extended | Verdict |
|---|---|---|---|
| `BOOLEAN` | `bool` | `bool` | same |
| `BYTEINT` / `SMALLINT` / `INTEGER` | `int` | `int` | same |
| **`BIGINT`** | **`int`, clamped to 32 bits** | `int`, exact 64-bit | **nzpy_extended fixes a data-loss bug** |
| `NUMERIC(p,s)` | `Decimal` | `Decimal` | same (exact) |
| `FLOAT` / `REAL` / `DOUBLE PRECISION` | `float` | `float` | same |
| `CHAR` / `NCHAR` | `str`, space-padded | `str`, space-padded | same |
| `VARCHAR` / `NVARCHAR` | `str` | `str` | same |
| **`DATE`** | **`DataError: Invalid datetime format (20)`** | `datetime.date` | **pyodbc fails; nzpy_extended works** |
| **`TIME`** | **`DataError: Invalid datetime format (20)`** | `datetime.time` | **pyodbc fails; nzpy_extended works** |
| `TIMESTAMP` | `datetime.datetime` | `datetime.datetime` | same (µs preserved) |
| `TIMETZ` | `str` | `str` | same |
| **`INTERVAL`** | **`HY106: ODBC SQL type 110 is not yet supported`** | `Interval` object | **pyodbc fails; nzpy_extended works** |
| **`BYTEA` / `VARBINARY`** | **`str`** (text, not bytes) | `bytes` | **nzpy_extended is correct** |
| `NULL` | `None` | `None` | same |

### The BIGINT trap (read this even if you skip the rest)

The ODBC driver truncates 64-bit integers to the 32-bit range **without any
error**:

```python
# pyodbc — silently wrong
cur.execute("SELECT 9223372036854775807::BIGINT")
cur.fetchone()[0]        # 2147483647        <-- clipped
```

```python
# nzpy_extended — exact
cur.execute("SELECT 9223372036854775807::BIGINT")
cur.fetchone()[0]        # 9223372036854775807
```

Measured boundaries: `2147483647` passes, `2147483648` reads back as
`2147483647`, and `-9223372036854775808` reads back as `-2147483648`.

**There is no client-side fix inside pyodbc.** Tested against
`NetezzaSQL 11.2.3.3` with pyodbc 5.5.0:

| Attempt | Result |
|---|---|
| `cursor.setinputsizes([SQL_BIGINT])` | still `2147483647` |
| `cursor.setinputsizes([SQL_INTEGER])` | still `2147483647` |
| `cursor.setinputsizes([SQL_VARCHAR])` | still `2147483647` |
| `cursor.description` | claims `int`, `internal_size=19` — misleading |
| `CAST(col AS VARCHAR(30))` then `int()` | correct, but pays a text conversion on every row |

The truncation happens inside the vendor driver's `SQLGetData`, below anything
pyodbc exposes. So on pyodbc you are left with two options: cast every `BIGINT`
column to text in SQL and convert in Python (slow, and loses the integer type
for downstream tooling), or move off pyodbc.

If your existing code casts BIGINT columns to `VARCHAR` to work around this,
**remove those casts** after migrating. They are no longer needed and they cost
you a real integer type.

Likewise, code that casts `DATE`/`TIME` to `VARCHAR` to avoid the ODBC
`DataError` can drop the cast: you now get real `datetime.date` and
`datetime.time` objects.

## 4. API differences that need a code change

These are small and mechanical. Each row is a one-line edit.

| Topic | pyodbc | nzpy_extended | Migration |
|---|---|---|---|
| Row object | `pyodbc.Row` (tuple-like, **not** a `tuple`) | plain `list` | Ordinal access `row[0]` is unchanged. Replace `isinstance(row, tuple)` with a sequence check, and replace `row.column_name` attribute access with index or `zip` |
| Row attribute access | `row.SOMECOL` (exact case from `description`) | not supported | Use `dict(zip([d[0] for d in cur.description], row))` |
| `cur.description[i][1]` | Python **type** (`int`, `str`, `Decimal`) | **PostgreSQL OID** (`23`, `1043`, `1700`) | See the [OID table](#8-column-metadata) |
| `arraysize` default | `1` | `100` | Leave it; 100 is faster. Set `cur.arraysize = 1` if you rely on per-row fetch timing |
| `fetchmany()` default | `arraysize` (1) | `arraysize` (100) | Explicitly pass a size if you depend on chunk size |
| `rowcount` after `SELECT` | rows in result | `-1` | Use `len(cur.fetchall())`, or rely on `-1` as "undetermined" per PEP 249 |
| `rowcount` after `executemany` | `-1` | sum of affected rows | Usually an improvement; do not assume `-1` |
| `autocommit` default | `False` | `True` | See [transactions](#5-transactions-and-autocommit) |
| `nextset()` | supported | supported | same |
| `conn.execute(sql)` | returns `Cursor` | returns `SyncCursor` | same pattern |
| `cur.timeout` | not available | `cur.timeout` / `conn.timeout` | New capability, not a porting issue |
| Errors | `pyodbc.Error` + SQLSTATE | PEP 249 subclasses, `sqlstate` is `None` | See [errors](#9-errors) |
| Iteration | `for row in cur` | `for row in cur` | same |
| Context managers | `with conn:` / `with cur:` | `with conn:` / `with cur:` | same |

### Keep the `?` placeholder style

`paramstyle` is `"qmark"` in both drivers, so every `?` stays as-is:

```python
cur.execute("SELECT * FROM t WHERE id = ?", (42,))
```

Parameters are rendered into the SQL text as escaped literals by the client
(this is also how the pyodbc path behaves on this protocol), so **identifiers
cannot be parameters** — the same restriction as before.

## 5. Transactions and autocommit

This is the difference most likely to bite in production.

| | pyodbc | nzpy_extended |
|---|---|---|
| Default | `autocommit = False` | `autocommit = True` |

Code that relied on pyodbc's implicit transaction must opt in explicitly.

```python
# after — explicit transaction block (recommended)
conn = nzpy.connect(...)
with conn.transaction():                     # BEGIN, commit on success, rollback on error
    with conn.cursor() as cur:
        cur.execute("INSERT INTO t VALUES (?)", (1,))
        cur.execute("UPDATE t SET x = ? WHERE id = ?", ("y", 1))
```

```python
# after — manual control, closest to the pyodbc mental model
conn.autocommit = False
try:
    with conn.cursor() as cur:
        cur.execute("INSERT INTO t VALUES (?)", (1,))
    conn.commit()
except Exception:
    conn.rollback()
    raise
```

Savepoints are not implemented (neither are they used by typical Netezza
code); nested `transaction()` blocks raise `NotSupportedError` rather than
silently flattening.

## 6. Text encoding and Unicode

pyodbc's `CharVarcharEncoding` maps to `char_varchar_encoding`:

| Scenario | Setting |
|---|---|
| Database `DB_CHARSET` is `LATIN9` (the Netezza default) | `char_varchar_encoding="latin9"` — **this is the default** |
| Database `DB_CHARSET` is `UTF8` | `char_varchar_encoding="utf8"` |

```python
conn = nzpy.connect(..., char_varchar_encoding="latin9")   # the default
```

> **Changed in 0.9.5.** The default used to be `"latin"`, which Python resolves
> to ISO-8859-1, while Netezza's LATIN9 database charset is ISO-8859-15. The two
> codecs differ in eight positions and neither raises on the other's bytes, so
> those characters were returned wrong instead of failing:
>
> | Stored byte | LATIN9 (correct) | ISO-8859-1 (was returned) |
> |---|---|---|
> | `0xA4` | `€` | `¤` |
> | `0xA6` | `Š` | `¦` |
> | `0xA8` | `š` | `¨` |
> | `0xB4` | `Ž` | `´` |
> | `0xB8` | `ž` | `¸` |
> | `0xBC` | `Œ` | `¼` |
> | `0xBD` | `œ` | `½` |
> | `0xBE` | `Ÿ` | `¾` |
>
> Measured on an appliance whose `_V_DATABASE.DB_CHARSET` is `LATIN9`: `ASCII(v)`
> of a stored `€` is `164`, i.e. `0xA4`, and pyodbc returns `'€'` with its
> default connection string. Before the fix `nzpy_extended` returned `'¤'`.
> ASCII and the rest of Latin-1 decode identically under both codecs, so the
> change is invisible for that text.

`NVARCHAR` / `NCHAR` were already Unicode in both drivers and are decoded with
the connection's `client_encoding`, so no change is required for those.

### What a `LATIN9` database cannot store

`VARCHAR` on a `LATIN9` database can hold only Latin-9 characters. Text outside
it (Polish `ą`/`ł`, Cyrillic, Greek, CJK, emoji) is **not rejected**: the server
substitutes `?` and the row is inserted successfully. Measured:

| Text | `VARCHAR` | `NVARCHAR` |
|---|---|---|
| `Süßes Café` (Latin-1) | stored | stored |
| `Zażółć gęślą jaźń` (Latin-2) | `Za?ó?? g??l? ja??` | stored |
| `€ 100` (Latin-9) | stored | stored |
| `Привет`, `中文`, `ok 👍` | `?`-substituted | stored |

Use `NVARCHAR`/`NCHAR` for any text that is not guaranteed to be Latin-9. This
is a property of the database charset, not of the driver: raising
`char_varchar_encoding` to `utf8` does not change it, because the loss happens
when the server casts into a `VARCHAR` column.

> Measured: with the default `latin` setting against a UTF-8 database, plain
> `VARCHAR` containing Polish text (`Zażółć gęślą jaźń`) comes back mangled
> (`Za?ó?? g??l? ja??`) - **exactly the same way pyodbc mangles it** with its
> default. If your data contains non-ASCII text, set the encoding explicitly
> and verify with a round-trip test.

## 6a. Reporting the client OS account (`CLIENT_OS_USERNAME`)

`_V_SESSION.CLIENT_OS_USERNAME` names the operating-system account behind a
connection. It is useful for auditing who connected, but it is also a disclosure
of the local account name - so the two drivers default differently.

| Driver | Default | Where the setting lives |
|---|---|---|
| `JustyBase.NetezzaDriver` (C#) | **on** (historical behaviour) | `SendClientOsUser=true/false` in the connection string |
| `nzpy_extended` (Python) | **off** | `send_client_os_user=True/False` argument |

```python
conn = nz.connect(..., send_client_os_user=True)   # opt in
```

**How it works.** Netezza has no handshake field for this value. The server
copies the text after `OS Username: ` out of the *text* of a statement into the
column. When the option is on, the driver sends the same startup statement the
vendor ODBC driver and the C# driver send:

```sql
select version(), 'ODBC Client Version: ...', '64-bit',
       'OS Platform: ...', 'OS Username: dusko'
```

The row is read and discarded, so the connection is left idle rather than
mid-result. That costs one extra round trip, and only when the option is on.

**Caveats worth knowing.**

- This depends on server behaviour that is not part of any published protocol.
  It is the same mechanism the ODBC and C# drivers rely on, so it is likely to
  stay, but it is a scrape and could change.
- The account comes from `getpass.getuser()`, falling back to `USERNAME`/`USER`
  when no login record exists (containers, service accounts). If neither
  resolves, the statement is skipped rather than sent with a blank value.
- The scrape is gated on the session's client type: the server only parses the
  marker for types it maps to a SQL client. `nzpy_extended` sends `13`
  (`sql-python`), which is parsed. Types the server maps to `unknown` - notably
  `15`, the Node.js driver's default - are skipped, so the column stays empty
  even though the statement succeeds.
- Set `send_client_os_user=False` (the default) where the local account name
  must not leave the host.

## 7. TLS and SecurityLevel

```python
# pyodbc
"DRIVER={NetezzaSQL};...;SecurityLevel=2;"

# nzpy_extended — TLS required, certificate verified
conn = nzpy.connect(..., securityLevel=2, ssl_verify=True)

# verify against a private CA
conn = nzpy.connect(
    ...,
    securityLevel=2,
    ssl={"ca_certs": "/etc/ssl/certs/nz-ca.pem"},
)
```

`ssl_verify` defaults to `True` and `ssl_allow_fallback` defaults to `False`,
so a failed TLS negotiation raises instead of silently downgrading to
plaintext. Legacy `SecurityLevel=1` behavior (prefer TLS, allow plaintext) can
be reproduced explicitly:

```python
conn = nzpy.connect(..., securityLevel=1, ssl={"ssl_allow_fallback": True})
```

`securityLevel` accepts `0` and `1` out of the box; both connect successfully
against a plaintext appliance. Levels `2` and `3` **require a server that
offers TLS**. If the appliance does not, the handshake fails with
`ProgrammingError: Error in handshake` — that is the fail-closed behavior
working as intended, not a driver defect. Verify against your own appliance
before switching a production connection to `securityLevel=2`.

## 8. Column metadata

`description` is a PEP 249 7-tuple in both drivers, but the type field has a
different vocabulary:

```python
# pyodbc
('I', <class 'int'>, None, 10, 10, 0, True)
# nzpy_extended
('I', 23, 4, 4, None, None, True)
```

Common OIDs (`description[i][1]`):

| OID | Type | OID | Type |
|---|---|---|---|
| `16` | `BOOLEAN` | `1042` | `CHAR` |
| `20` | `BIGINT` | `1043` | `VARCHAR` |
| `21` | `SMALLINT` | `1700` | `NUMERIC` |
| `23` | `INTEGER` | `1082` | `DATE` |
| `25` | `TEXT` | `1083` | `TIME` |
| `700` | `REAL` | `1114` | `TIMESTAMP` |
| `701` | `DOUBLE PRECISION` | `1184` | `TIMESTAMPTZ` |

Portable replacement for the pyodbc idiom
`type_map = {d[0]: d[1] for d in cur.description}` — this returns Python
types like pyodbc did, plus the OID in `ProviderType`:

```python
type_map = {col["ColumnName"]: col["DataType"] for col in cur.get_schema_table()}
# {'A': <class 'int'>, 'B': <class 'str'>, 'C': <class 'decimal.Decimal'>}
```

`get_schema_table()` returns a dict per column with `ColumnName`,
`ColumnOrdinal`, `ColumnSize`, `NumericPrecision`, `NumericScale`,
`DataType` (Python type), `ProviderType` (OID), `AllowDBNull`, `IsReadOnly`,
`IsLong`, `IsAutoIncrement` — the same role as pyodbc's cursor description,
without a second round-trip.

Note that `NumericPrecision` and `NumericScale` are `-1` for non-numeric
types, while `description` reports `None` in those slots.

## 9. Errors

pyodbc raises `pyodbc.Error` with a SQLSTATE tuple. `nzpy_extended` raises
PEP 249 subclasses; `error.sqlstate` is `None` because Netezza does not send a
SQLSTATE on this protocol path, and `error.diag` holds the parsed server
fields.

| Failure | pyodbc | nzpy_extended |
|---|---|---|
| `SELECT 1/0` | `Error` (`HY000`) | `DataError` |
| Syntax error | `ProgrammingError` (`42000`) | `ProgrammingError` |
| Missing relation | `ProgrammingError` (`42S02`) | `ProgrammingError` |
| NULL into NOT NULL | `IntegrityError` (`23000`) | `IntegrityError` |
| Timeout | `OperationalError` / `Error` | `OperationalError` |

A catch-all that keeps working across both:

```python
from nzpy_extended.exceptions import DatabaseError

try:
    cur.execute(sql)
except DatabaseError as exc:          # replaces: except pyodbc.Error as exc
    log.error("query failed: %s", exc)
    raise
```

`DataError` and `IntegrityError` are subclasses of `DatabaseError`, so this
single clause is usually a drop-in replacement for `except pyodbc.Error`.

## 10. Performance-related changes you get for free

| Area | pyodbc | nzpy_extended |
|---|---|---|
| Bulk insert | `executemany` (one round-trip per row) | `conn.load_data(...)` — external-table protocol |
| Iteration | `arraysize=1` | `arraysize=100` batched fetch |
| Decoding | ODBC driver | optional Rust decoder (`rust_ext`) |

`executemany` exists and works, but on Netezza it costs about one `INSERT`
per row. For bulk loads use:

```python
count = conn.load_data("staging_items", rows)          # rows = iterable of tuples
```

Measured on the reference appliance: 2,000 rows took ~87 s with
`executemany` and ~0.7 s with `load_data`. See
[load_data.md](load_data.md).

## 11. Async API (optional, new capability)

pyodbc is blocking only. `nzpy_extended` also has a native async API, which is
useful for FastAPI/asyncio services:

```python
import nzpy_extended as nzpy

async with await nzpy.connect(user="admin", password="secret", host="nzhost",
                              database="JUST_DATA") as conn:
    async with conn.cursor() as cur:
        await cur.execute("SELECT COUNT(*) FROM sales")
        print(await cur.fetchone())
```

If you are not migrating to async, ignore this section and use
`nzpy_extended.sync` exactly as shown above.

## 12. Migration checklist

1. [ ] `pip install nzpy_extended`; drop `pyodbc` and the ODBC driver requirement.
2. [ ] Replace the connection string with `nzpy.connect(...)` keyword arguments.
3. [ ] Set `char_varchar_encoding` to match the database if you store non-ASCII text in `VARCHAR`. The default `latin9` matches a LATIN9 database; use `utf8` for a UTF-8 one.
4. [ ] Decide the transaction model: keep `autocommit=True`, or wrap writes in `conn.transaction()`.
5. [ ] **Remove** `CAST(bigint_col AS VARCHAR)` workarounds.
6. [ ] **Remove** `CAST(date_col AS VARCHAR)` / `CAST(time_col AS VARCHAR)` workarounds.
7. [ ] Replace `except pyodbc.Error` with `except DatabaseError`.
8. [ ] Replace `row.column_name` attribute access with index access.
9. [ ] Replace `description[i][1]` type comparisons with `get_schema_table()` or the OID table.
10. [ ] Convert bulk `executemany` loops to `load_data(...)`.
11. [ ] Run the differential suite against your database (below).

## 13. Verifying your migration on a live database

The repository ships a differential test suite that runs the *same* SQL
through pyodbc and `nzpy_extended` and compares the decoded values:

```shell
python -m pip install -e ".[test,odbc]"
pytest tests/test_pyodbc_comparison.py -v -m full
```

Requirements:

- the `NetezzaSQL` ODBC driver installed (Windows or Linux);
- `NZ_DEV_HOST`, `NZ_DEV_PORT`, `NZ_DEV_DATABASE`, `NZ_DEV_USER`,
  `NZ_DEV_PASSWORD` set;
- optionally `NZ_ODBC_DRIVER` if your driver is registered under another name.

Without `pyodbc` or the driver the tests **skip** rather than fail, so the
suite stays usable on machines that only have `nzpy_extended`.

The suite has two halves:

- `test_matches_pyodbc` — both drivers must agree; a failure here is a real
  `nzpy_extended` regression.
- `test_pyodbc_known_limitation` — pins the documented ODBC defects (BIGINT
  clamping, unreadable `DATE`/`TIME`, unsupported `INTERVAL`, `BYTEA` as
  text). If the vendor driver is ever fixed, these tests fail and tell you to
  update this guide and move the case into the parity group.

## 14. Quick reference

```python
import nzpy_extended.sync as nzpy

conn = nzpy.connect(user=..., password=..., host=..., port=5480,
                    database=..., securityLevel=2, char_varchar_encoding="utf8")

with conn.transaction():
    with conn.cursor() as cur:
        cur.execute("INSERT INTO t (id, name) VALUES (?, ?)", (1, "Ala"))
        cur.execute("SELECT id, name FROM t WHERE id = ?", (1,))
        row = cur.fetchone()                 # ['?'] -> list, not pyodbc.Row
        print(row[0], row[1])
        for name, oid in ((d[0], d[1]) for d in cur.description):
            print(name, oid)                 # OID, not a Python type

conn.load_data("staging", bulk_rows)         # replaces slow executemany
```
