# SQLAlchemy async example

Native asyncio SQLAlchemy 2.0 against Netezza
(`netezza+nzpy_extended_async://`).

```shell
pip install "nzpy_extended[sqlalchemy]"
NZ_DEV_HOST=... NZ_DEV_PORT=5480 NZ_DEV_DATABASE=... NZ_DEV_USER=... NZ_DEV_PASSWORD=... \
  python examples/26_sqlalchemy_async/main.py
```

See `docs/sqlalchemy_async.md`.
