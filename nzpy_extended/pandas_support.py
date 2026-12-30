"""Optional helpers for pandas DataFrames.

Neither pandas nor numpy is imported by this module.  A DataFrame-like object
only needs ``columns``, ``dtypes`` through per-column ``dtype`` attributes, and
``itertuples``; the helpers normalize pandas/numpy scalars through
:mod:`nzpy_extended._scalars` and use the driver's existing external-table bulk
loader (``load_data``).
"""

from __future__ import annotations

import datetime
import math
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from . import _bulk
from ._scalars import coerce_scalar, is_missing_scalar
from .exceptions import DataError, ProgrammingError

_ToSqlMethod = Callable[[Any, Any, list[str], Iterable[Any]], int]
_MAX_VARCHAR_BYTES = 64_000
_MAX_NVARCHAR_CHARS = 16_000
_LATIN9 = "iso8859-15"
_UTF8 = "utf-8"


@dataclass(frozen=True)
class _TextStats:
    max_chars: int
    max_latin9: int
    max_utf8: int
    latin9_ok: bool


def _normalized_value(value: Any) -> Any:
    if is_missing_scalar(value):
        return None
    coerced = coerce_scalar(value)
    if coerced is None:
        return None
    # DataFrame.to_dict()/itertuples represent missing floats as NaN; for
    # DataFrame helpers that is pandas missing data, i.e. SQL NULL.
    if isinstance(coerced, float) and math.isnan(coerced):
        return None
    return coerced


def _parse_columns(
    columns: Sequence[Any] | None,
) -> list[tuple[str, str | None]] | None:
    if columns is None:
        return None
    out: list[tuple[str, str | None]] = []
    for item in columns:
        if isinstance(item, str):
            out.append((item, None))
        elif isinstance(item, (tuple, list)):
            pair = list(cast("Sequence[Any]", item))
            if (
                len(pair) != 2
                or not isinstance(pair[0], str)
                or not isinstance(pair[1], str)
            ):
                raise ProgrammingError(
                    "columns must be names or (name, type) pairs"
                )
            out.append((pair[0], pair[1]))
        else:
            raise ProgrammingError(
                "columns must be names or (name, type) pairs"
            )
    if not out:
        raise ProgrammingError("columns must not be empty")
    names = [name for name, _ in out]
    if len(set(names)) != len(names):
        raise ProgrammingError("duplicate column name in columns")
    return out


def _frame_labels(frame: Any) -> list[str]:
    try:
        raw_columns = list(frame.columns)
    except (AttributeError, TypeError) as exc:
        raise ProgrammingError("expected a pandas DataFrame-like object") from exc
    labels = [str(name) for name in raw_columns]
    if len(set(labels)) != len(labels):
        raise ProgrammingError(
            "DataFrame has duplicate column names; rename them before loading"
        )
    if not labels:
        raise ProgrammingError("DataFrame has no columns")
    return labels


def _dtype_overrides(
    dtype: Mapping[str, str] | str | None,
    names: Sequence[str],
) -> dict[str, str]:
    if dtype is None:
        return {}
    if isinstance(dtype, str):
        return {name: dtype for name in names}
    if not isinstance(dtype, Mapping):
        raise ProgrammingError(
            "dtype must be a type string or a mapping of column name to type"
        )
    overrides: dict[str, str] = {}
    for raw_name, raw_type in dtype.items():
        if not isinstance(raw_name, str) or not isinstance(raw_type, str):
            raise ProgrammingError(
                "dtype mapping keys and values must be strings"
            )
        if raw_name not in names:
            raise ProgrammingError(
                f"dtype column {raw_name!r} is not in the selected columns"
            )
        overrides[raw_name] = raw_type
    return overrides


def _is_national_type(sql_type: str) -> bool:
    normalized = sql_type.strip().upper()
    return normalized.startswith(
        ("NVARCHAR", "NCHAR", "NATIONAL CHARACTER", "NATIONAL CHAR")
    )


def _dtype_tz(dtype: Any) -> Any:
    tz = getattr(dtype, "tz", None)
    if tz is not None:
        return tz
    arrow_dtype = getattr(dtype, "pyarrow_dtype", None)
    if arrow_dtype is not None:
        return getattr(arrow_dtype, "tz", None)
    return None


def _arrow_text_plan(series: Any, name: str) -> str | _TextStats:
    values = [_normalized_value(value) for value in series]
    non_null = [value for value in values if value is not None]
    if not non_null:
        return "VARCHAR(255)"
    if not all(isinstance(value, str) for value in non_null):
        raise DataError(
            f"column {name!r} has a PyArrow string dtype but contains "
            "non-string values"
        )
    return _scan_text(cast("list[str]", non_null))


def _arrow_type_plan(
    pa_type: Any, series: Any, name: str
) -> str | _TextStats:
    pa_module = sys.modules.get("pyarrow")
    types = getattr(pa_module, "types", None)
    if types is None:
        raise DataError(
            f"column {name!r} uses a pandas PyArrow dtype but pyarrow is not loaded"
        )

    def is_(predicate: str) -> bool:
        fn = getattr(types, predicate, None)
        if not callable(fn):
            return False
        try:
            return bool(fn(pa_type))
        except (TypeError, ValueError):
            return False

    def bit_width(default: int) -> int:
        value = getattr(pa_type, "bit_width", default)
        return int(value) if isinstance(value, int) else default

    if is_("is_dictionary"):
        value_type = getattr(pa_type, "value_type", None)
        if value_type is None:
            raise DataError(
                f"column {name!r} has a PyArrow dictionary dtype without a "
                "value type"
            )
        return _arrow_type_plan(value_type, series, name)
    if is_("is_integer"):
        width = bit_width(64)
        if is_("is_unsigned_integer"):
            return {
                8: "SMALLINT",
                16: "INTEGER",
                32: "BIGINT",
                64: "NUMERIC(20,0)",
            }.get(width, "NUMERIC(20,0)")
        return {
            8: "BYTEINT",
            16: "SMALLINT",
            32: "INTEGER",
            64: "BIGINT",
        }.get(width, "BIGINT")
    if is_("is_floating"):
        return "REAL" if bit_width(64) <= 32 else "DOUBLE PRECISION"
    if is_("is_boolean"):
        return "BOOLEAN"
    if is_("is_date"):
        return "DATE"
    if is_("is_timestamp"):
        if getattr(pa_type, "tz", None) is not None:
            raise DataError(
                f"column {name!r} is timezone-aware; Netezza TIMESTAMP is "
                "naive. Convert the column to UTC and drop tzinfo first"
            )
        return "TIMESTAMP"
    if is_("is_time"):
        return "TIME"
    if is_("is_decimal"):
        precision = getattr(pa_type, "precision", None)
        scale = getattr(pa_type, "scale", None)
        if not isinstance(precision, int) or not isinstance(scale, int):
            raise DataError(
                f"column {name!r} has a PyArrow decimal dtype without "
                "precision/scale"
            )
        if precision < 1 or precision > 38:
            raise DataError(
                f"column {name!r} PyArrow decimal precision {precision} "
                "exceeds the Netezza NUMERIC maximum of 38 digits"
            )
        if scale < 0 or scale > precision:
            raise DataError(
                f"column {name!r} PyArrow decimal scale {scale} is not "
                f"supported in NUMERIC({precision},{scale})"
            )
        return f"NUMERIC({precision},{scale})"
    if any(
        is_(predicate)
        for predicate in (
            "is_string",
            "is_large_string",
            "is_string_view",
            "is_unicode",
        )
    ):
        return _arrow_text_plan(series, name)
    if any(
        is_(predicate)
        for predicate in (
            "is_binary",
            "is_large_binary",
            "is_binary_view",
            "is_fixed_size_binary",
        )
    ):
        raise DataError(
            f"column {name!r} has a PyArrow binary dtype; load_dataframe() "
            "does not store binary values; encode them as text or hex first"
        )
    if is_("is_duration"):
        raise DataError(
            f"column {name!r} has a PyArrow duration dtype; convert it to "
            "seconds/integers or pass an explicit dtype"
        )
    if is_("is_null"):
        return "VARCHAR(255)"
    raise DataError(
        f"column {name!r} has an unsupported PyArrow dtype {pa_type!r}; "
        "only scalar and dictionary types are supported"
    )


def _scan_text(values: Sequence[str]) -> _TextStats:
    max_chars = max(len(value) for value in values)
    max_latin9 = 0
    max_utf8 = 0
    latin9_ok = True
    for value in values:
        try:
            max_latin9 = max(max_latin9, len(value.encode(_LATIN9)))
        except UnicodeEncodeError:
            latin9_ok = False
        max_utf8 = max(max_utf8, len(value.encode(_UTF8)))
    return _TextStats(
        max_chars=max(1, max_chars),
        max_latin9=max(1, max_latin9),
        max_utf8=max(1, max_utf8),
        latin9_ok=latin9_ok,
    )


def _varchar_type(length: int, name: str) -> str:
    length = max(1, length)
    if length > _MAX_VARCHAR_BYTES:
        raise DataError(
            f"column {name!r} text is {length} bytes, exceeding "
            f"VARCHAR({_MAX_VARCHAR_BYTES}); pass an explicit dtype only if "
            "the values fit the Netezza column limit"
        )
    return f"VARCHAR({length})"


def _nvarchar_type(stats: _TextStats, name: str) -> str:
    length = max(1, stats.max_chars)
    if length > _MAX_NVARCHAR_CHARS:
        raise DataError(
            f"column {name!r} text is {length} characters, exceeding "
            f"NVARCHAR({_MAX_NVARCHAR_CHARS})"
        )
    return f"NVARCHAR({length})"


def _finalize_text_type(
    stats: _TextStats,
    name: str,
    encoding: str | None,
    any_national: bool,
) -> str:
    enc = encoding.upper() if encoding is not None else None
    if enc == "UTF8":
        return _nvarchar_type(stats, name)
    if enc == "LATIN9":
        if not stats.latin9_ok:
            raise DataError(
                f"column {name!r} contains characters that cannot be encoded "
                "with LATIN9; use encoding=None or UTF8/NVARCHAR"
            )
        return _varchar_type(stats.max_latin9, name)
    if enc == "INTERNAL":
        if stats.latin9_ok:
            return _varchar_type(stats.max_utf8, name)
        return _nvarchar_type(stats, name)
    if not stats.latin9_ok:
        return _nvarchar_type(stats, name)
    if any_national:
        return _varchar_type(stats.max_utf8, name)
    return _varchar_type(stats.max_latin9, name)


def _infer_series_plan(series: Any, name: str) -> str | _TextStats:
    dtype = getattr(series, "dtype", None)
    pa_type = getattr(dtype, "pyarrow_dtype", None)
    if pa_type is not None:
        return _arrow_type_plan(pa_type, series, name)
    kind = getattr(dtype, "kind", None)
    itemsize = getattr(dtype, "itemsize", None)
    width = int(itemsize) if isinstance(itemsize, int) else 8

    if kind == "i":
        return {1: "BYTEINT", 2: "SMALLINT", 4: "INTEGER", 8: "BIGINT"}.get(
            width, "BIGINT"
        )
    if kind == "u":
        return {
            1: "SMALLINT",
            2: "INTEGER",
            4: "BIGINT",
            8: "NUMERIC(20,0)",
        }.get(width, "NUMERIC(20,0)")
    if kind == "f":
        return "REAL" if width <= 4 else "DOUBLE PRECISION"
    if kind == "b":
        return "BOOLEAN"
    if kind == "M":
        if _dtype_tz(dtype) is not None:
            raise DataError(
                f"column {name!r} is timezone-aware; Netezza TIMESTAMP is "
                "naive. Convert the column to UTC and drop tzinfo first"
            )
        return "TIMESTAMP"
    if kind == "m":
        raise DataError(
            f"column {name!r} has pandas timedelta dtype; convert it to "
            "seconds/integers or pass an explicit dtype"
        )

    values = [_normalized_value(value) for value in series]
    non_null = [value for value in values if value is not None]
    if not non_null:
        return "VARCHAR(255)"
    for value in non_null:
        if isinstance(value, datetime.datetime) and value.tzinfo is not None:
            raise DataError(
                f"column {name!r} contains timezone-aware datetime values; "
                "Netezza TIMESTAMP is naive. Convert the values to UTC and "
                "drop tzinfo first"
            )
    if all(isinstance(value, str) for value in non_null):
        return _scan_text(cast("list[str]", non_null))
    return _bulk.infer_column_type(values, name).sql


def _prepare_columns(
    frame: Any,
    columns: Sequence[Any] | None,
    dtype: Mapping[str, str] | str | None,
    encoding: str | None,
) -> tuple[list[Any], list[tuple[str, str]]]:
    frame_labels = _frame_labels(frame)
    by_name = {str(name): name for name in frame.columns}
    parsed = _parse_columns(columns)
    pairs: list[tuple[str, str | None]]
    if parsed is None:
        pairs = [(name, None) for name in frame_labels]
    else:
        pairs = parsed
        missing = [name for name, _ in pairs if name not in by_name]
        if missing:
            raise ProgrammingError(
                "columns not found in DataFrame: " + ", ".join(missing)
            )

    selected_names = [name for name, _ in pairs]
    overrides = _dtype_overrides(dtype, selected_names)
    labels_to_select = [by_name[name] for name in selected_names]
    selected = frame[labels_to_select]

    plans: list[str | _TextStats] = []
    any_national = False
    for index, (name, explicit_type) in enumerate(pairs):
        declared = (
            explicit_type if explicit_type is not None else overrides.get(name)
        )
        if declared is not None:
            plans.append(declared)
            if _is_national_type(declared):
                any_national = True
            continue
        inferred = _infer_series_plan(selected.iloc[:, index], name)
        plans.append(inferred)
        if isinstance(inferred, str):
            if _is_national_type(inferred):
                any_national = True
        elif not inferred.latin9_ok:
            any_national = True

    load_columns: list[tuple[str, str]] = []
    for name, plan in zip(selected_names, plans):
        if isinstance(plan, _TextStats):
            sql_type = _finalize_text_type(plan, name, encoding, any_national)
        else:
            sql_type = plan
        load_columns.append((name, sql_type))
    return labels_to_select, load_columns


def _iter_rows(
    frame: Any, labels: Sequence[Any]
) -> Iterator[tuple[Any, ...]]:
    if len(labels) == len(frame.columns) and all(
        left == right for left, right in zip(list(frame.columns), list(labels))
    ):
        selected = frame
    else:
        selected = frame[list(labels)]
    for row in selected.itertuples(index=False, name=None):
        yield tuple(_normalized_value(value) for value in row)


def _check_connection(connection: Any) -> None:
    if not hasattr(connection, "load_data"):
        raise ProgrammingError(
            "connection must provide load_data() (nzpy_extended sync or async connection)"
        )


def load_dataframe_sync(
    connection: Any,
    frame: Any,
    table_name: str,
    *,
    columns: Sequence[Any] | None = None,
    dtype: Mapping[str, str] | str | None = None,
    delimiter: str = "|",
    encoding: str | None = None,
    create_if_missing: bool = True,
    temporary: bool = False,
    distribute_on_random: bool = True,
    logdir: str | None = None,
    escape_char: str | None = "\\",
) -> int:
    """Bulk-load a pandas DataFrame through a synchronous connection.

    Columns behind ``columns``/``dtype`` use explicit types; every remaining
    column is typed from its pandas dtype (and, for object/string columns, from
    its values).  ``dtype`` may be a mapping or one type string for all
    selected columns; explicit ``(name, type)`` entries take precedence.
    """
    _check_connection(connection)
    labels, load_columns = _prepare_columns(frame, columns, dtype, encoding)
    rows = _iter_rows(frame, labels)
    return int(
        connection.load_data(
            table_name=table_name,
            rows=rows,
            columns=load_columns,
            delimiter=delimiter,
            encoding=encoding,
            create_if_missing=create_if_missing,
            temporary=temporary,
            distribute_on_random=distribute_on_random,
            logdir=logdir,
            escape_char=escape_char,
        )
    )


async def load_dataframe_async(
    connection: Any,
    frame: Any,
    table_name: str,
    *,
    columns: Sequence[Any] | None = None,
    dtype: Mapping[str, str] | str | None = None,
    delimiter: str = "|",
    encoding: str | None = None,
    create_if_missing: bool = True,
    temporary: bool = False,
    distribute_on_random: bool = True,
    logdir: str | None = None,
    escape_char: str | None = "\\",
) -> int:
    """Bulk-load a pandas DataFrame through an asynchronous connection."""
    _check_connection(connection)
    labels, load_columns = _prepare_columns(frame, columns, dtype, encoding)
    rows = _iter_rows(frame, labels)
    return int(
        await connection.load_data(
            table_name=table_name,
            rows=rows,
            columns=load_columns,
            delimiter=delimiter,
            encoding=encoding,
            create_if_missing=create_if_missing,
            temporary=temporary,
            distribute_on_random=distribute_on_random,
            logdir=logdir,
            escape_char=escape_char,
        )
    )


def _raw_sync_connection(conn: Any) -> Any:
    if getattr(getattr(conn, "dialect", None), "name", None) != "netezza":
        raise ProgrammingError(
            "to_sql_method requires a Netezza SQLAlchemy connection"
        )
    proxy = getattr(conn, "connection", None)
    raw = getattr(proxy, "driver_connection", proxy)
    if not hasattr(raw, "load_data"):
        raise ProgrammingError(
            "to_sql_method requires a synchronous Netezza SQLAlchemy engine "
            "(netezza+nzpy_extended://)"
        )
    return raw


def to_sql_method(
    *,
    delimiter: str = "|",
    encoding: str | None = None,
    temporary: bool = False,
    distribute_on_random: bool = True,
    logdir: str | None = None,
    escape_char: str | None = "\\",
) -> _ToSqlMethod:
    """Return a ``method=`` callable for ``DataFrame.to_sql`` using ``load_data``.

    The callable receives pandas' SQLAlchemy table and connection, and sends
    each chunk through the driver's external-table bulk loader instead of
    row-by-row ``executemany``.  It is intended for synchronous SQLAlchemy
    engines (``netezza+nzpy_extended://``).
    """

    def method(
        pd_table: Any,
        conn: Any,
        keys: list[str],
        data_iter: Iterable[Any],
    ) -> int:
        raw = _raw_sync_connection(conn)
        table = getattr(pd_table, "table", None)
        if table is None:
            raise ProgrammingError("pandas did not expose the SQLAlchemy table")
        table_name = conn.dialect.identifier_preparer.format_table(table)
        rows = (
            tuple(_normalized_value(value) for value in row)
            for row in data_iter
        )
        return int(
            raw.load_data(
                table_name=table_name,
                rows=rows,
                columns=list(keys),
                delimiter=delimiter,
                encoding=encoding,
                create_if_missing=False,
                temporary=temporary,
                distribute_on_random=distribute_on_random,
                logdir=logdir,
                escape_char=escape_char,
            )
        )

    return method


def to_sql(
    frame: Any,
    table_name: str,
    engine: Any,
    *,
    schema: str | None = None,
    if_exists: str = "fail",
    index: bool | str | list[str] = False,
    index_label: Any = None,
    chunksize: int | None = None,
    dtype: Any = None,
    method: _ToSqlMethod | str | None = None,
) -> int | None:
    """Write a DataFrame through the bulk ``to_sql`` defaults.

    Uses ``index=False`` and ``method=to_sql_method()`` unless overridden.
    """
    if method is None:
        method = to_sql_method()
    return cast(
        "int | None",
        frame.to_sql(
            table_name,
            engine,
            schema=schema,
            if_exists=if_exists,
            index=index,
            index_label=index_label,
            chunksize=chunksize,
            dtype=dtype,
            method=method,
        ),
    )


__all__ = [
    "load_dataframe_async",
    "load_dataframe_sync",
    "to_sql",
    "to_sql_method",
]
