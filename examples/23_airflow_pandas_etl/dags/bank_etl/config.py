"""Environment-driven configuration for the banking ETL example.

The example deliberately keeps configuration in environment variables so it can
be used from Airflow, Docker Compose and the local runner without changing code.
In a production deployment the Netezza credentials would normally come from an
Airflow Connection or a secrets backend instead.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

EXAMPLE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = EXAMPLE_ROOT / "data"

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_RUN_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class ConfigurationError(RuntimeError):
    """Raised when an environment setting is missing or invalid."""


@dataclass(frozen=True)
class NetezzaSettings:
    """Connection settings for the Netezza appliance."""

    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    schema: str = "PUBLIC"
    ssl: bool = False
    connect_timeout: float = 15.0
    command_timeout: float | None = None
    application_name: str = "banking-airflow-etl"

    @classmethod
    def from_env(cls) -> NetezzaSettings:
        return cls(
            host=os.getenv("NZ_HOST", "").strip(),
            port=_env_int("NZ_PORT", 5480),
            database=os.getenv("NZ_DATABASE", "").strip(),
            user=os.getenv("NZ_USER", "").strip(),
            password=os.getenv("NZ_PASSWORD", ""),
            schema=os.getenv("NZ_SCHEMA", "PUBLIC").strip() or "PUBLIC",
            ssl=_env_bool("NZ_SSL", False),
            connect_timeout=_env_float("NZ_CONNECT_TIMEOUT", 15.0),
            command_timeout=_optional_float("NZ_COMMAND_TIMEOUT"),
        )

    def validate(self) -> None:
        missing = [
            name
            for name, value in (
                ("NZ_HOST", self.host),
                ("NZ_DATABASE", self.database),
                ("NZ_USER", self.user),
                ("NZ_PASSWORD", self.password),
            )
            if not value
        ]
        if missing:
            raise ConfigurationError(
                "Missing Netezza settings: " + ", ".join(missing)
            )
        if not 1 <= self.port <= 65535:
            raise ConfigurationError(f"NZ_PORT must be between 1 and 65535, got {self.port}")
        validate_identifier(self.schema, "NZ_SCHEMA")
        if self.connect_timeout <= 0:
            raise ConfigurationError("NZ_CONNECT_TIMEOUT must be greater than zero")
        if self.command_timeout is not None and self.command_timeout <= 0:
            raise ConfigurationError("NZ_COMMAND_TIMEOUT must be greater than zero")


@dataclass(frozen=True)
class Settings:
    """Paths and limits shared by all ETL steps."""

    data_dir: Path
    max_reject_rate: float
    netezza: NetezzaSettings | None = None

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def reference_xlsx(self) -> Path:
        override = os.getenv("ETL_REFERENCE_XLSX")
        if override:
            return Path(override).expanduser().resolve()
        return self.raw_dir / "reference" / "bank_reference.xlsx"

    @property
    def transactions_dir(self) -> Path:
        return self.raw_dir / "transactions"

    @property
    def transactions_csv_override(self) -> Path | None:
        override = os.getenv("ETL_TRANSACTIONS_CSV")
        if not override:
            return None
        return Path(override).expanduser().resolve()

    def work_dir(self, run_id: str) -> Path:
        return self.data_dir / "work" / sanitize_run_id(run_id)

    def ensure_work_dir(self, run_id: str) -> Path:
        path = self.work_dir(run_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def netezza_or_raise(self) -> NetezzaSettings:
        if self.netezza is None:
            raise ConfigurationError(
                "Netezza is not configured. Set NZ_HOST, NZ_PORT, NZ_DATABASE, "
                "NZ_USER and NZ_PASSWORD, or run the dry-run mode without --load."
            )
        return self.netezza


def load_settings(require_database: bool = False) -> Settings:
    """Build settings from the process environment.

    ``require_database`` is used by the load and verify steps. The extract and
    transform steps do not need Netezza, so the local dry-run works without a
    database.
    """

    data_dir = Path(os.getenv("ETL_DATA_DIR", str(DEFAULT_DATA_DIR))).expanduser().resolve()
    max_reject_rate = _env_float("ETL_MAX_REJECT_RATE", 0.05)
    if not 0 <= max_reject_rate <= 1:
        raise ConfigurationError("ETL_MAX_REJECT_RATE must be between 0 and 1")

    netezza: NetezzaSettings | None = None
    if require_database:
        netezza = NetezzaSettings.from_env()
        netezza.validate()

    return Settings(
        data_dir=data_dir,
        max_reject_rate=max_reject_rate,
        netezza=netezza,
    )


def sanitize_run_id(value: str) -> str:
    """Return a filesystem- and SQL-safe run identifier.

    The function is intentionally idempotent: the same Airflow ``run_id`` is
    passed to every task and must resolve to the same work directory.
    """

    raw = str(value).strip() or "manual"
    safe = _RUN_ID_RE.sub("_", raw).strip("._-")
    safe = (safe or "manual")[:100]
    if safe == raw:
        # Already safe; this also makes repeated calls idempotent.
        return safe
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{safe[:90]}-{digest}"


def validate_identifier(value: str, label: str = "identifier") -> str:
    """Validate a Netezza schema/table name used in generated SQL."""

    if not _IDENTIFIER_RE.match(value):
        raise ConfigurationError(
            f"{label} must match {_IDENTIFIER_RE.pattern!r}, got {value!r}"
        )
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean, got {raw!r}")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc


def _optional_float(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc
