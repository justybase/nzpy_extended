# SQLAlchemy Dialect — Phase 2 Findings

Live probes against the local development appliance, run with
`python tools/sqlalchemy_reflection_probe.py` (creates and drops its own
`SQLA_RFL_PROBE` schema). This document records the catalog facts behind the
`Inspector` implementation. Re-run the probe when targeting a different NPS
release.

Appliance: **Netezza Release 11.2.2.1 [Build 20]**, database `JUST_DATA`,
schema `ADMIN`.

## Object catalogs

| Catalog | Relevant behavior |
|---|---|
| `_v_schema` | One `schema` column. System schemas are `DEFINITION_SCHEMA` and `INFORMATION_SCHEMA`; `INZA` and `NZ_QUERY_HISTORY` are also reserved by the driver's metadata API. |
| `_v_table` | `objtype` values observed: `TABLE`, `EXTERNAL TABLE`, `TEMP TABLE`, `SYSTEM TABLE`, `MANAGEMENT TABLE`. `TABLENAME`, `SCHEMA`, `DESCRIPTION`, `RELKIND`. Tables and views live in separate catalogs. |
| `_v_view` | `objtype` values: `VIEW`, `MATERIALIZED VIEW`, `SYSTEM VIEW`, `MANAGEMENT VIEW`. `VIEWNAME`, `DEFINITION`, `DESCRIPTION`. `CREATE TEMP VIEW` is not supported. |
| `_v_sequence` | `SEQNAME`, `SCHEMA`, `OWNER`. |
| `_v_relation_column` | Covers tables, external tables, views, and materialized views. `NAME` is the object name, `ATTNAME` the column, ordered by `ATTNUM`. |
| `_v_relation_keydata` | One row per constrained column, ordered by `CONSEQ`. `CONTYPE` is `p` (primary key), `u` (unique), or `f` (foreign key); `NO ACTION` is the default update/delete action. |
| `_v_table_dist_map` | Distribution columns ordered by `DISTSEQNO`. Empty for `DISTRIBUTE ON RANDOM`. |
| `_v_table_organize_column` | Organize columns ordered by `ORGSEQNO`. |
| `_v_object_data` | `OBJNAME`, `OBJTYPE`, `DESCRIPTION`; table and view comments also appear in `_v_table.DESCRIPTION` / `_v_view.DESCRIPTION`. |

## Column metadata

`format_type` is the authoritative type spelling. Examples captured from one
table:

| Declared | `format_type` |
|---|---|
| `BOOLEAN` | `BOOLEAN` |
| `BYTEINT` | `BYTEINT` |
| `SMALLINT` / `INTEGER` / `BIGINT` | `SMALLINT` / `INTEGER` / `BIGINT` |
| `NUMERIC(10,2)` | `NUMERIC(10,2)` |
| `REAL` / `DOUBLE PRECISION` | `REAL` / `DOUBLE PRECISION` |
| `CHAR(10)` | `CHARACTER(10)` |
| `VARCHAR(10)` | `CHARACTER VARYING(10)` |
| `NCHAR(10)` | `NATIONAL CHARACTER(10)` |
| `NVARCHAR(10)` | `NATIONAL CHARACTER VARYING(10)` |
| `DATE` / `TIME` / `TIMESTAMP` | same |
| `TIMETZ` | `TIME WITH TIME ZONE` |
| `INTERVAL` | `INTERVAL` |
| `VARBINARY(10)` | `BINARY VARYING(10)` |
| `ST_GEOMETRY(10)` | `ST_GEOMETRY(10)` |

`CHAR` and `NCHAR` without a length report length 1. The dialect parses these
names into SQLAlchemy type objects; an unknown spelling becomes `NullType` with
an `SAWarning`.

## Defaults

`COLDEFAULT` is server-normalized SQL text:

| Declaration | Reflected text |
|---|---|
| `INTEGER DEFAULT 42` | `42` |
| `VARCHAR(10) DEFAULT 'hello'` | `'hello'::"NVARCHAR"` |
| `NUMERIC(10,2) DEFAULT 1.5` | `'1.5'::NUMERIC(2,1)` |
| `DATE DEFAULT CURRENT_DATE` | `DATE('now(0)'::"VARCHAR")` |
| `TIMESTAMP DEFAULT CURRENT_TIMESTAMP` | `"TIMESTAMP"('now(0)'::"VARCHAR")` |

The texts round-trip through `CREATE TABLE` on NPS 11.2.2.1, so the dialect
returns them unchanged. A sequence default is not possible: the server rejects
`DEFAULT NEXT VALUE FOR ...` outside a target list.

## Constraints and indexes

- Primary keys, unique constraints, and foreign keys are available from
  `_v_relation_keydata`; names and column order are preserved.
- `CHECK` constraints are parsed and can be created (including named ones via
  `ALTER TABLE`), but they do not appear in `_v_relation_keydata` and no separate
  check-constraint catalog view exists. `get_check_constraints()` returns `[]`.
- `CREATE INDEX` fails with `CREATE INDEX not supported in this release`.
  `_v_index` contains only system indexes and has no user-table rows, so
  `get_indexes()` returns `[]`. Zone maps are not SQL indexes.
- `_v_index` has index name/table metadata but no column list.

## Distribution and organization

- `_v_table_dist_map` reports the physical distribution key, including an
  implicit choice made by the server when `DISTRIBUTE ON` is omitted.
  `DISTRIBUTE ON RANDOM` produces no rows.
- `_v_table_organize_column` reports `ORGANIZE ON` columns.
- A materialized view cannot be created over a clustered (`ORGANIZE ON`) table;
  the server reports `Materialized views not permitted on clustered base
  tables`.
- Materialized views are dropped with `DROP VIEW`, not
  `DROP MATERIALIZED VIEW` (the latter fails to parse).

## Savepoints and CHAR padding

Netezza rejects both `SAVEPOINT` and `ROLLBACK TO SAVEPOINT` at parse time:

```text
SAVEPOINT sp1
error found "SAVEPOINT" ... expecting a keyword
```

The dialect therefore sets `supports_savepoints = False` and makes
`do_savepoint()` / `do_rollback_to_savepoint()` / `do_release_savepoint()`
raise `InvalidRequestError` before sending unsupported SQL.

`CHAR(n)` and `NCHAR(n)` are blank-padded by the server. Inserting `'a'` into
`CHAR(5)` and reading it back returns `'a    '` (length 5), so reflection and
tests preserve the padded value.

## Follow-up hardening (0.9.7)

- **Batched multi-reflection**: `get_multi_columns`, `get_multi_pk_constraint`,
  `get_multi_unique_constraints`, `get_multi_foreign_keys`,
  `get_multi_table_comment`, and `get_multi_table_options` use chunked
  `IN (...)` queries instead of one query per table.
- **`DISTRIBUTE ON RANDOM`**: `_v_table.RELDISTMETHOD` is `6004` for hashed
  distribution and `6005` for random. Reflection returns
  `netezza_distribute_on='RANDOM'` for `6005`, and the DDL compiler renders
  it back. Full reflection/round-trip across schemas is covered by live tests.
- **Zone maps**: there is no `_v_table_zone_map` catalog on NPS 11.2.2.1;
  the physical clustering of `ORGANIZE ON` tables is already reflected as
  `netezza_organize_on`. No separate zone-map option is exposed, and
  `get_indexes()` stays empty (zone maps are not SQL indexes).
- **Pool pre-ping transaction leak**: `do_ping()`'s `SELECT 1` lazily began a
  driver transaction invisible to SQLAlchemy (`SyncConnection` exposes no
  `in_transaction`), so pooled connections inherited it. `do_ping()` now
  rolls that transaction back through the native connection.
- **Isolation levels**: the dialect exposes `AUTOCOMMIT` and
  `READ COMMITTED`, mapped to the driver's autocommit flag. Alembic needs
  this for `ADD COLUMN`/`DROP COLUMN`, which Netezza forbids inside a
  transaction block.
- **Prepared statements (investigated, deferred)**: the driver protocol sends
  simple-query frames with values already rendered as SQL literals
  (`Connection.Prepare` → `render_prepared_statement`); there is no
  Parse/Bind path against the server. Enabling SQLAlchemy's statement cache
  (`supports_statement_cache = True`) would therefore need protocol-level
  prepared-statement support first, so it stays `False`.

## Reflection decisions

1. `get_schema_names()` hides `DEFINITION_SCHEMA`, `INFORMATION_SCHEMA`,
   `INZA`, and `NZ_QUERY_HISTORY`.
2. `get_table_names()` includes `TABLE` and `EXTERNAL TABLE`; `TEMP TABLE`
   objects appear only through `get_temp_table_names()`.
3. `get_view_names()` returns only `VIEW`; materialized views are returned by
   `get_materialized_view_names()`. `get_temp_view_names()` returns `[]`.
4. `get_columns()` maps `format_type`, `ATTNOTNULL`, `COLDEFAULT`, and
   `DESCRIPTION`; `AUTOINCREMENT` is `False` because Netezza has no identity
   columns.
5. `get_table_options()` returns `netezza_distribute_on` and
   `netezza_organize_on`, which SQLAlchemy attaches to the reflected `Table`.
6. Table/view comments come from `_v_table` / `_v_view`; column comments come
   from `_v_relation_column.DESCRIPTION`.
7. `get_view_definition()` returns `_v_view.DEFINITION` verbatim (including the
   trailing semicolon).
