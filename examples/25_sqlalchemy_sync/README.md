# SQLAlchemy sync example

Synchronous SQLAlchemy 2.0 Core + ORM against Netezza.

```shell
pip install "nzpy_extended[sqlalchemy]"
NZ_DEV_HOST=... NZ_DEV_PORT=5480 NZ_DEV_DATABASE=... NZ_DEV_USER=... NZ_DEV_PASSWORD=... \
  python examples/25_sqlalchemy_sync/main.py
```

Without `NZ_DEV_*` variables the script prints the DDL it would run.
See `docs/sqlalchemy.md` and `docs/sqlalchemy_orm.md`.
