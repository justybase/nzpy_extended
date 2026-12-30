"""Alembic plugin entry point for the Netezza dialect.

When Alembic loads ``alembic.plugins`` entry points it calls
:func:`setup`; importing the implementation module registers
``NetezzaImpl`` for the ``netezza`` dialect name.
"""

from __future__ import annotations

from typing import Any


def setup(plugin: Any) -> None:
    # Side effect: registers NetezzaImpl with Alembic's DefaultImpl registry.
    import importlib

    importlib.import_module(".alembic_impl", __package__)


__all__ = ["setup"]
