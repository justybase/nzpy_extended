"""Optional numpy/pandas scalar normalization without importing them.

Pandas and numpy are optional dependencies.  Values that originate from them
still reach the driver through ``executemany`` or ``load_data`` (for example
from ``DataFrame.to_dict(orient="records")``).  Detecting those values by
their type module keeps the driver dependency-free while making sure numpy
scalars become plain Python values and pandas missing markers become SQL NULL.
"""

from __future__ import annotations

import datetime
from typing import Any, cast

_MISSING_TYPE_NAMES = frozenset({"NAType", "NaTType"})


def _is_numpy_type(module: str) -> bool:
    return module == "numpy" or module.startswith("numpy.")


def _is_pandas_type(module: str) -> bool:
    return module == "pandas" or module.startswith("pandas.")


def is_missing_scalar(value: object) -> bool:
    """Return True for ``None``, pandas ``NA``/``NaT`` and numpy ``NaT``."""
    if value is None:
        return True
    cls = type(value)
    module = cls.__module__
    name = cls.__name__
    if _is_pandas_type(module) and name in _MISSING_TYPE_NAMES:
        return True
    if _is_numpy_type(module) and name in ("datetime64", "timedelta64"):
        return str(value).strip() == "NaT"
    return False


def _coerce_numpy(value: object, name: str) -> object:
    if name == "datetime64":
        try:
            raw = cast(Any, value).item()
        except (TypeError, ValueError, OverflowError):
            raw = None
        if isinstance(raw, datetime.datetime):
            return raw
        if isinstance(raw, datetime.date):
            return raw
        try:
            converted = cast(Any, value).astype("datetime64[us]").item()
        except (TypeError, ValueError, OverflowError):
            return value
        if isinstance(converted, (datetime.date, datetime.datetime)):
            return converted
        return value
    if name == "timedelta64":
        try:
            converted = cast(Any, value).astype("timedelta64[us]").item()
        except (TypeError, ValueError, OverflowError):
            return value
        if isinstance(converted, datetime.timedelta):
            return converted
        return value

    item = getattr(value, "item", None)
    if callable(item):
        try:
            converted = item()
        except (TypeError, ValueError, OverflowError):
            return value
        if isinstance(converted, (bool, int, float, str, bytes)):
            return converted
    return value


def coerce_scalar(value: object) -> object:
    """Normalize numpy/pandas scalars to Python values or ``None``.

    ``None`` is returned for missing markers.  Regular Python objects are
    returned unchanged, including Naive ``datetime`` and ``Decimal`` values.
    """
    if is_missing_scalar(value):
        return None
    cls = type(value)
    module = cls.__module__
    if _is_numpy_type(module):
        return _coerce_numpy(value, cls.__name__)
    return value


__all__ = ["coerce_scalar", "is_missing_scalar"]
