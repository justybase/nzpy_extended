"""Native asyncio SQLAlchemy example for nzpy_extended.

Run with NZ_DEV_* variables set.  Without them the script only prints the
async URL it would use.
"""

from __future__ import annotations

import asyncio
import os

from sqlalchemy import BigInteger, Sequence, String, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Item(Base):
    __tablename__ = "EXAMPLE_ASYNC_ITEMS"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("EXAMPLE_ASYNC_ITEMS_SEQ"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50))


def _url() -> str | None:
    keys = ("NZ_DEV_HOST", "NZ_DEV_PORT", "NZ_DEV_DATABASE", "NZ_DEV_USER", "NZ_DEV_PASSWORD")
    if any(not os.environ.get(key) for key in keys):
        return None
    return (
        "netezza+nzpy_extended_async://"
        f"{os.environ['NZ_DEV_USER']}:{os.environ['NZ_DEV_PASSWORD']}"
        f"@{os.environ['NZ_DEV_HOST']}:{os.environ['NZ_DEV_PORT']}"
        f"/{os.environ['NZ_DEV_DATABASE']}"
    )


async def main() -> None:
    url = _url()
    if url is None:
        print("Set NZ_DEV_* variables to run the async example live.")
        print("URL would be: netezza+nzpy_extended_async://user:password@host:5480/db")
        return

    engine = create_async_engine(url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        async with engine.connect() as conn:
            print("SELECT 1 ->", (await conn.execute(text("SELECT 1"))).scalar())

        async with factory() as session:
            session.add(Item(name="async-row"))
            await session.commit()

        async with factory() as session:
            item = (await session.scalars(select(Item))).one()
            print(item.id, item.name)
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
