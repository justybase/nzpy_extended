# Pandas + SQLAlchemy example

Reads and writes DataFrames against Netezza using the SQLAlchemy dialect and
the external-table bulk loader.

```shell
pip install "nzpy_extended[pandas,sqlalchemy]"
NZ_DEV_HOST=... NZ_DEV_PORT=5480 NZ_DEV_DATABASE=... NZ_DEV_USER=... NZ_DEV_PASSWORD=... \
  python examples/28_pandas_sqlalchemy/pandas_etl.py
```

Without `NZ_DEV_*` variables the script prints what it would do. See
`docs/pandas.md` and `docs/sqlalchemy.md`.
