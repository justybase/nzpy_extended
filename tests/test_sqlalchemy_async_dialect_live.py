"""Live native-asyncio SQLAlchemy coverage for the Netezza dialect."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

pytest.importorskip("sqlalchemy")
pytest.importorskip("greenlet")

from sqlalchemy import (
    BigInteger,
    Column,
    ForeignKey,
    Integer,
    MetaData,
    Sequence,
    String,
    Table,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import URL
from sqlalchemy.exc import InvalidRequestError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    selectinload,
)

registry.register(
    "netezza.nzpy_extended_async",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaAsyncDialect",
)
registry.register(
    "netezza.async",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaAsyncDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

TABLE = "NZPY_ASYNC_TEST"
PARENT = "NZPY_AORM_PARENT"
CHILD = "NZPY_AORM_CHILD"
PARENT_SEQ = "NZPY_AORM_PARENT_SEQ"
CHILD_SEQ = "NZPY_AORM_CHILD_SEQ"

_ENV_KEYS = (
    "NZ_DEV_HOST",
    "NZ_DEV_PORT",
    "NZ_DEV_DATABASE",
    "NZ_DEV_USER",
    "NZ_DEV_PASSWORD",
)


def _url() -> URL:
    missing = [key for key in _ENV_KEYS if not os.environ.get(key)]
    if missing:
        pytest.skip(f"live Netezza tests require {', '.join(missing)}")
    return URL.create(
        "netezza+nzpy_extended_async",
        username=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )


core_metadata = MetaData()
core_table = Table(
    TABLE,
    core_metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(20), nullable=False),
)


class Base(DeclarativeBase):
    pass


class Parent(Base):
    __tablename__ = PARENT

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(PARENT_SEQ), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(20))
    children: Mapped[list["Child"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )


class Child(Base):
    __tablename__ = CHILD

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(CHILD_SEQ), primary_key=True
    )
    parent_id: Mapped[int] = mapped_column(ForeignKey(f"{PARENT}.id"))
    name: Mapped[str] = mapped_column(String(20))
    parent: Mapped[Parent] = relationship(back_populates="children")


async def _drop_objects(engine: AsyncEngine) -> None:
    for statement in (
        f'DROP TABLE "{CHILD}"',
        f'DROP TABLE "{PARENT}"',
        f'DROP SEQUENCE "{CHILD_SEQ}"',
        f'DROP SEQUENCE "{PARENT_SEQ}"',
    ):
        try:
            async with engine.begin() as conn:
                await conn.exec_driver_sql(statement)
        except SQLAlchemyError:
            pass


@pytest_asyncio.fixture
async def async_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(_url(), pool_pre_ping=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def core_schema(async_engine: AsyncEngine) -> AsyncIterator[None]:
    async with async_engine.begin() as conn:
        await conn.run_sync(core_metadata.drop_all)
        await conn.run_sync(core_metadata.create_all)
    try:
        yield
    finally:
        async with async_engine.begin() as conn:
            await conn.run_sync(core_metadata.drop_all)


@pytest_asyncio.fixture
async def orm_schema(async_engine: AsyncEngine) -> AsyncIterator[None]:
    await _drop_objects(async_engine)
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield
    finally:
        await _drop_objects(async_engine)


async def test_async_engine_connects_and_reports_session(
    async_engine: AsyncEngine,
) -> None:
    assert async_engine.dialect.name == "netezza"
    assert async_engine.dialect.driver == "nzpy_extended_async"
    assert async_engine.dialect.is_async is True

    async with async_engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar() == 1
        raw = await conn.get_raw_connection()
        native = raw.driver_connection
        assert native.autocommit is False


async def test_async_text_parameters(async_engine: AsyncEngine) -> None:
    async with async_engine.connect() as conn:
        value = (
            await conn.execute(
                text("SELECT :left_value + :right_value"),
                {"left_value": 19, "right_value": 23},
            )
        ).scalar_one()

    assert value == 42


async def test_async_core_crud(
    core_schema: None, async_engine: AsyncEngine
) -> None:
    async with async_engine.begin() as conn:
        result = await conn.execute(
            core_table.insert(),
            [{"id": 1, "name": "one"}, {"id": 2, "name": "two"}],
        )
        assert result.rowcount == 2

    async with async_engine.connect() as conn:
        rows = (
            await conn.execute(
                select(core_table.c.id, core_table.c.name).order_by(
                    core_table.c.id
                )
            )
        ).all()
        assert rows == [(1, "one"), (2, "two")]

    async with async_engine.begin() as conn:
        result = await conn.execute(
            core_table.update()
            .where(core_table.c.id == 1)
            .values(name="updated")
        )
        assert result.rowcount == 1

    async with async_engine.begin() as conn:
        result = await conn.execute(
            core_table.delete().where(core_table.c.id == 2)
        )
        assert result.rowcount == 1

    async with async_engine.connect() as conn:
        rows = (
            await conn.execute(
                select(core_table.c.id, core_table.c.name)
            )
        ).all()
        assert rows == [(1, "updated")]


async def test_async_transaction_rollback(
    core_schema: None, async_engine: AsyncEngine
) -> None:
    with pytest.raises(RuntimeError, match="force rollback"):
        async with async_engine.begin() as conn:
            await conn.execute(
                core_table.insert(),
                [{"id": 1, "name": "rolled back"}],
            )
            raise RuntimeError("force rollback")

    async with async_engine.connect() as conn:
        count = (
            await conn.execute(select(core_table.c.id))
        ).all()
        assert count == []


async def test_async_reflection(
    core_schema: None, async_engine: AsyncEngine
) -> None:
    async with async_engine.connect() as conn:
        columns = await conn.run_sync(
            lambda sync_conn: inspect(sync_conn).get_columns(TABLE)
        )
        primary_key = await conn.run_sync(
            lambda sync_conn: inspect(sync_conn).get_pk_constraint(TABLE)
        )

        reflected = await conn.run_sync(
            lambda sync_conn: Table(
                TABLE, MetaData(), autoload_with=sync_conn
            )
        )

    assert [column["name"] for column in columns] == ["ID", "NAME"]
    assert primary_key["constrained_columns"] == ["ID"]
    assert [column.name for column in reflected.columns] == ["ID", "NAME"]


async def test_async_pool_reuses_connections(
    async_engine: AsyncEngine,
) -> None:
    async with async_engine.connect() as first:
        first_raw = await first.get_raw_connection()
        first_native = first_raw.driver_connection
        assert (await first.execute(text("SELECT 1"))).scalar() == 1

    async with async_engine.connect() as second:
        second_raw = await second.get_raw_connection()
        second_native = second_raw.driver_connection

    assert second_native is first_native


async def test_async_pool_pre_ping_replaces_closed_connection(
    async_engine: AsyncEngine,
) -> None:
    async with async_engine.connect() as stale:
        stale_raw = await stale.get_raw_connection()
        stale_native = stale_raw.driver_connection
        assert (await stale.execute(text("SELECT 1"))).scalar() == 1

    await stale_native.close()

    async with async_engine.connect() as fresh:
        assert (await fresh.execute(text("SELECT 1"))).scalar() == 1
        fresh_raw = await fresh.get_raw_connection()
        fresh_native = fresh_raw.driver_connection

    assert fresh_native is not stale_native


async def test_async_orm_crud_and_relationships(
    orm_schema: None, async_engine: AsyncEngine
) -> None:
    factory = async_sessionmaker(async_engine, expire_on_commit=False)

    async with factory() as session:
        parent = Parent(
            name="p1",
            children=[Child(name="c1"), Child(name="c2")],
        )
        session.add(parent)
        await session.commit()

        assert parent.id == 1
        assert [child.id for child in parent.children] == [1, 2]

    async with factory() as session:
        loaded = (
            await session.scalars(
                select(Parent).options(selectinload(Parent.children))
            )
        ).one()
        assert loaded.name == "p1"
        assert [child.name for child in loaded.children] == ["c1", "c2"]
        assert (await session.get(Parent, loaded.id)).name == "p1"

    async with factory() as session:
        parent = await session.get(
            Parent, 1, options=[selectinload(Parent.children)]
        )
        assert parent is not None
        child_id = parent.children[0].id
        parent.name = "p1-updated"
        await session.commit()

    async with factory() as session:
        assert (await session.get(Parent, 1)).name == "p1-updated"
        parent = await session.get(Parent, 1)
        await session.delete(parent)
        await session.commit()

    async with factory() as session:
        assert await session.get(Parent, 1) is None
        assert await session.get(Child, child_id) is None


async def test_async_orm_add_all_and_rollback(
    orm_schema: None, async_engine: AsyncEngine
) -> None:
    factory = async_sessionmaker(async_engine, expire_on_commit=False)

    async with factory() as session:
        session.add_all([Parent(name="a"), Parent(name="b"), Parent(name="c")])
        await session.flush()
        await session.commit()

    async with factory() as session:
        names = (
            await session.scalars(
                select(Parent.name).order_by(Parent.id)
            )
        ).all()
        assert names == ["a", "b", "c"]

        session.add(Parent(name="rollback"))
        await session.rollback()

    async with factory() as session:
        names = (
            await session.scalars(
                select(Parent.name).order_by(Parent.id)
            )
        ).all()
        assert names == ["a", "b", "c"]


async def test_async_session_savepoints_are_rejected(
    orm_schema: None, async_engine: AsyncEngine
) -> None:
    factory = async_sessionmaker(async_engine, expire_on_commit=False)

    async with factory() as session:
        session.add(Parent(name="outer"))
        await session.flush()
        with pytest.raises(InvalidRequestError, match="SAVEPOINT"):
            async with session.begin_nested():
                await session.execute(select(Parent.id))
        await session.rollback()


async def test_async_reflected_table_can_be_mapped(
    orm_schema: None, async_engine: AsyncEngine
) -> None:
    async with async_sessionmaker(
        async_engine, expire_on_commit=False
    )() as session:
        session.add(Parent(name="reflected"))
        await session.commit()

    async with async_engine.connect() as conn:
        reflected = await conn.run_sync(
            lambda sync_conn: Table(
                PARENT, MetaData(), autoload_with=sync_conn
            )
        )

    class ReflectedBase(DeclarativeBase):
        pass

    class ReflectedParent(ReflectedBase):
        __table__ = reflected

    async with async_sessionmaker(
        async_engine, expire_on_commit=False
    )() as session:
        row = (await session.scalars(select(ReflectedParent))).one()
        assert row.ID == 1
        assert row.NAME == "reflected"


async def test_async_streaming_results(
    core_schema: None, async_engine: AsyncEngine
) -> None:
    async with async_engine.begin() as conn:
        await conn.execute(
            core_table.insert(),
            [
                {"id": 1, "name": "one"},
                {"id": 2, "name": "two"},
                {"id": 3, "name": "three"},
            ],
        )

    async with async_engine.connect() as conn:
        result = await conn.stream(
            select(core_table.c.id, core_table.c.name).order_by(core_table.c.id)
        )
        rows = [row async for row in result]

    assert rows == [(1, "one"), (2, "two"), (3, "three")]


async def test_async_driver_connection_is_native(
    async_engine: AsyncEngine,
) -> None:
    async with async_engine.connect() as conn:
        raw = await conn.get_raw_connection()
        native = raw.driver_connection

    assert native is not None
    assert type(native).__name__ == "Connection"
    assert type(native).__module__ == "nzpy_extended.core"


async def test_async_error_leaves_pool_usable(
    core_schema: None, async_engine: AsyncEngine
) -> None:
    async with async_engine.connect() as conn:
        with pytest.raises(SQLAlchemyError):
            await conn.execute(text("SELECT * FROM NZPY_NO_SUCH_TABLE_XYZ"))
        await conn.rollback()
        assert (await conn.execute(text("SELECT 1"))).scalar() == 1

    async with async_engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar() == 1


async def test_async_concurrent_sessions(
    orm_schema: None, async_engine: AsyncEngine
) -> None:
    factory = async_sessionmaker(async_engine, expire_on_commit=False)

    async def insert_and_read(index: int) -> int:
        async with factory() as session:
            parent = Parent(name=f"p{index}")
            session.add(parent)
            await session.commit()
            loaded = await session.get(Parent, parent.id)
            return loaded.id

    ids = await asyncio.gather(*(insert_and_read(i) for i in range(5)))

    assert sorted(ids) == [1, 2, 3, 4, 5]


@pytest.mark.timeout(120)
async def test_async_cancellation_leaves_engine_usable(
    async_engine: AsyncEngine,
) -> None:
    async def heavy_query() -> None:
        async with async_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT COUNT(*) FROM DIMDATE a, DIMDATE b, DIMDATE c"
                )
            )

    with pytest.raises((asyncio.CancelledError, TimeoutError)):
        await asyncio.wait_for(heavy_query(), timeout=0.5)

    async with async_engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar() == 1
