"""Pandas + SQLAlchemy example for nzpy_extended.

Run with NZ_DEV_* variables set; without them the script only describes the
operations.  The live path creates and drops its own example tables.
"""

from __future__ import annotations

import os

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Numeric,
    String,
    create_engine,
)
from sqlalchemy.engine import URL


def _url() -> URL | None:
    keys = (
        "NZ_DEV_HOST",
        "NZ_DEV_PORT",
        "NZ_DEV_DATABASE",
        "NZ_DEV_USER",
        "NZ_DEV_PASSWORD",
    )
    if any(not os.environ.get(key) for key in keys):
        return None
    return URL.create(
        "netezza+nzpy_extended",
        username=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )


def main() -> None:
    try:
        import pandas as pd
    except ImportError:
        print('Install pandas first: pip install "nzpy_extended[pandas,sqlalchemy]"')
        return

    from nzpy_extended import to_sql_method
    import nzpy_extended.sync as nzpy_sync

    url = _url()
    if url is None:
        print("Set NZ_DEV_HOST/NZ_DEV_PORT/NZ_DEV_DATABASE/NZ_DEV_USER/NZ_DEV_PASSWORD to run live.")
        return

    frame = pd.DataFrame(
        {
            "id": pd.array([1, 2, 3], dtype="Int64"),
            "name": ["alpha", None, "gamma"],
            "amount": [12.5, None, -3.25],
            "flag": pd.array([True, pd.NA, False], dtype="boolean"),
            "event_ts": pd.to_datetime(
                ["2024-01-01 10:00:00", None, "2024-03-04 05:06:07"]
            ),
        }
    )
    table = "NZPY_PANDAS_EXAMPLE"
    typed_columns = [
        ("id", "BIGINT"),
        ("name", "VARCHAR(50)"),
        ("amount", "NUMERIC(12,2)"),
        ("flag", "BOOLEAN"),
        ("event_ts", "TIMESTAMP"),
    ]
    engine = create_engine(url, pool_pre_ping=True)
    connection = nzpy_sync.connect(
        user=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )
    try:
        # 1. Bulk-load a DataFrame through the external-table protocol.
        loaded = nzpy_sync.load_dataframe(
            connection,
            frame,
            table,
            columns=typed_columns,
            create_if_missing=True,
            temporary=False,
        )
        print(f"load_dataframe loaded {loaded} rows")

        # 2. Read back with pandas; numeric columns stay Decimal by default
        # with coerce_float=False.
        result = pd.read_sql_query(
            f'SELECT "ID", "NAME", "AMOUNT", "FLAG", "EVENT_TS" '
            f'FROM "{table}" ORDER BY "ID"',
            engine,
            coerce_float=False,
        )
        print(result)

        # 3. to_sql with the external-table insert method (pandas creates the
        # target table; index=False avoids an extra index column).
        frame.to_sql(
            "NZPY_PANDAS_TO_SQL",
            engine,
            if_exists="replace",
            index=False,
            dtype={
                "id": BigInteger(),
                "name": String(50),
                "amount": Numeric(12, 2),
                "flag": Boolean(),
                "event_ts": DateTime(),
            },
            method=to_sql_method(),
        )

        # 4. Stream large reads in chunks with a server-side cursor.
        with engine.connect().execution_options(stream_results=True) as conn:
            chunks = list(
                pd.read_sql_query(
                    f'SELECT "ID", "NAME" FROM "{table}" ORDER BY "ID"',
                    conn,
                    chunksize=2,
                )
            )
        print("chunk sizes:", [len(chunk) for chunk in chunks])
    finally:
        connection.close()
        with engine.begin() as conn:
            conn.exec_driver_sql(f'DROP TABLE "{table}" IF EXISTS')
            conn.exec_driver_sql('DROP TABLE "NZPY_PANDAS_TO_SQL" IF EXISTS')
        engine.dispose()


if __name__ == "__main__":
    main()
