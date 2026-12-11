"""Make the example DAG and scripts importable from pytest."""

from __future__ import annotations

import sys
from pathlib import Path

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
for path in (EXAMPLE_ROOT / "dags", EXAMPLE_ROOT / "scripts"):
    value = str(path)
    if value not in sys.path:
        sys.path.insert(0, value)
