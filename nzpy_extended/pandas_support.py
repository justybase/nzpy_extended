"""Optional helpers for pandas DataFrames.

Neither pandas nor numpy is imported by this module.  A DataFrame-like object
only needs ``columns`` and ``itertuples``; the helpers normalize pandas/numpy
scalars through :mod:`nzpy_extended._scalars` and use the driver's existing
external-table bulk loader (``load_data``).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any, cast

from ._scalars import coerce_scalar, is_missing_scalar
from .exceptions import ProgrammingError

_ToSqlMethod = Callable[[Any, Any, list[str], Iterable[Any]], int]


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


def _requested_names(columns: Sequence[Any] | None) -> list[str] | None:
    if columns is None:
        return None
    names: list[str] = []
    for item in columns:
        if isinstance(item, str):
            name = item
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
            name = pair[0]
        else:
            raise ProgrammingError(
                "columns must be names or (name, type) pairs"
            )
        names.append(name)
    if not names:
        raise ProgrammingError("columns must not be empty")
    if len(set(names)) != len(names):
        raise ProgrammingError("duplicate column name in columns")
    return names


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


def _prepare_columns(
    frame: Any, columns: Sequence[Any] | None
) -> tuple[list[Any], list[Any]]:
    labels = _frame_labels(frame)
    by_name = {str(name): name for name in frame.columns}
    requested = _requested_names(columns)
    names = labels if requested is None else requested
    missing = [name for name in names if name not in by_name]
    if missing:
        raise ProgrammingError(
            "columns not found in DataFrame: " + ", ".join(missing)
        )
    labels_to_select = [by_name[name] for name in names]
    load_columns: list[Any] = names if columns is None else list(columns)
    return labels_to_select, load_columns


def _iter_rows(
    frame: Any, labels: Sequence[Any]
) -> Iterator[tuple[Any, ...]]:
    if list(frame.columns) == list(labels):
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
    delimiter: str = "|",
    encoding: str | None = None,
    create_if_missing: bool = True,
    temporary: bool = False,
    distribute_on_random: bool = True,
    logdir: str | None = None,
    escape_char: str | None = "\\",
) -> int:
    """Bulk-load a pandas DataFrame through a synchronous connection."""
    _check_connection(connection)
    labels, load_columns = _prepare_columns(frame, columns)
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
    labels, load_columns = _prepare_columns(frame, columns)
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


__all__ = [
    "load_dataframe_async",
    "load_dataframe_sync",
    "to_sql_method",
]
