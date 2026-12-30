"""Live SQLAlchemy ORM coverage for the Netezza dialect."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import (
    BigInteger,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    Sequence,
    String,
    Table,
    create_engine,
    delete,
    select,
    update,
)
from sqlalchemy.dialects import registry
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import InvalidRequestError, SQLAlchemyError
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    selectinload,
    with_loader_criteria,
)

registry.register(
    "netezza.nzpy_extended",
    "nzpy_extended.sqlalchemy_dialect",
    "NetezzaDialect",
)

pytestmark = [pytest.mark.smoke, pytest.mark.full]

PARENT = "NZPY_ORM_PARENT"
CHILD = "NZPY_ORM_CHILD"
PARENT_SEQ = "NZPY_ORM_PARENT_SEQ"
CHILD_SEQ = "NZPY_ORM_CHILD_SEQ"

_ENV_KEYS = (
    "NZ_DEV_HOST",
    "NZ_DEV_PORT",
    "NZ_DEV_DATABASE",
    "NZ_DEV_USER",
    "NZ_DEV_PASSWORD",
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


def _url() -> URL:
    missing = [key for key in _ENV_KEYS if not os.environ.get(key)]
    if missing:
        pytest.skip(f"live Netezza tests require {', '.join(missing)}")
    return URL.create(
        "netezza+nzpy_extended",
        username=os.environ["NZ_DEV_USER"],
        password=os.environ["NZ_DEV_PASSWORD"],
        host=os.environ["NZ_DEV_HOST"],
        port=int(os.environ["NZ_DEV_PORT"]),
        database=os.environ["NZ_DEV_DATABASE"],
    )


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    engine = create_engine(_url(), pool_pre_ping=True)
    try:
        yield engine
    finally:
        engine.dispose()


def _drop_objects(engine: Engine) -> None:
    for statement in (
        f'DROP TABLE "{CHILD}"',
        f'DROP TABLE "{PARENT}"',
        f'DROP SEQUENCE "{CHILD_SEQ}"',
        f'DROP SEQUENCE "{PARENT_SEQ}"',
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(statement)
        except SQLAlchemyError:
            pass


@pytest.fixture
def orm_schema(engine: Engine) -> Iterator[None]:
    _drop_objects(engine)
    Base.metadata.create_all(engine)
    try:
        yield
    finally:
        _drop_objects(engine)


def test_insert_assigns_sequence_ids_and_loads_relationships(
    orm_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        parent = Parent(
            name="p1",
            children=[Child(name="c1"), Child(name="c2")],
        )
        session.add(parent)
        session.commit()

        assert parent.id == 1
        assert [child.id for child in parent.children] == [1, 2]
        assert parent.name == "p1"

    with Session(engine) as session:
        loaded = session.scalars(
            select(Parent).options(selectinload(Parent.children))
        ).one()

        assert loaded.name == "p1"
        assert [child.name for child in loaded.children] == ["c1", "c2"]
        assert session.get(Parent, loaded.id).name == "p1"


def test_add_all_and_flush_assigns_ids(orm_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        parents = [Parent(name="a"), Parent(name="b"), Parent(name="c")]
        session.add_all(parents)
        session.flush()

        assert [parent.id for parent in parents] == [1, 2, 3]
        session.commit()

    with Session(engine) as session:
        names = session.scalars(
            select(Parent.name).order_by(Parent.id)
        ).all()

        assert names == ["a", "b", "c"]


def test_rollback_discards_pending_changes(
    orm_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        session.add(Parent(name="rolled back"))
        session.flush()
        session.rollback()

    with Session(engine) as session:
        assert session.scalar(
            select(Parent).with_only_columns(Parent.id)
        ) is None


def test_orm_update_and_cascade_delete(orm_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        parent = Parent(name="before", children=[Child(name="child")])
        session.add(parent)
        session.commit()
        parent_id = parent.id
        child_id = parent.children[0].id

    with Session(engine) as session:
        parent = session.get(Parent, parent_id)
        assert parent is not None
        parent.name = "after"
        session.commit()

    with Session(engine) as session:
        assert session.get(Parent, parent_id).name == "after"
        parent = session.get(Parent, parent_id)
        session.delete(parent)
        session.commit()

    with Session(engine) as session:
        assert session.get(Parent, parent_id) is None
        assert session.get(Child, child_id) is None


def test_session_get_and_refresh(orm_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        parent = Parent(name="refreshed")
        session.add(parent)
        session.commit()
        parent_id = parent.id

    with Session(engine) as session:
        parent = session.get(Parent, parent_id)
        assert parent is not None
        assert parent.name == "refreshed"
        parent.name = "local change"
        session.refresh(parent)
        assert parent.name == "refreshed"


def test_reflected_table_can_be_mapped(orm_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        session.add(Parent(name="reflected"))
        session.commit()

    metadata = MetaData()
    reflected = Table(PARENT, metadata, autoload_with=engine)

    class ReflectedBase(DeclarativeBase):
        pass

    class ReflectedParent(ReflectedBase):
        __table__ = reflected

    with Session(engine) as session:
        row = session.scalars(select(ReflectedParent)).one()

        assert row.ID == 1
        assert row.NAME == "reflected"


def test_session_begin_nested_is_rejected(
    orm_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        session.add(Parent(name="outer"))
        session.flush()
        with pytest.raises(InvalidRequestError, match="SAVEPOINT"):
            with session.begin_nested():
                session.execute(select(Parent.id)).all()
        session.rollback()


# ---------------------------------------------------------------------------
# Advanced ORM mappings
# ---------------------------------------------------------------------------

ADV_PREFIX = "NZPY_ADV"


class AdvBase(DeclarativeBase):
    pass


class Shipment(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_SHIPMENT"

    depot: Mapped[int] = mapped_column(Integer, primary_key=True)
    seq_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(20))
    parcels: Mapped[list["Parcel"]] = relationship(back_populates="shipment")


class Parcel(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_PARCEL"
    __table_args__ = (
        ForeignKeyConstraint(
            ["depot", "seq_no"],
            [f"{ADV_PREFIX}_SHIPMENT.depot", f"{ADV_PREFIX}_SHIPMENT.seq_no"],
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(f"{ADV_PREFIX}_PARCEL_SEQ"), primary_key=True
    )
    depot: Mapped[int] = mapped_column(Integer)
    seq_no: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(20))
    shipment: Mapped[Shipment] = relationship(back_populates="parcels")


class Category(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_CATEGORY"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(f"{ADV_PREFIX}_CATEGORY_SEQ"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(20))
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey(f"{ADV_PREFIX}_CATEGORY.id"), nullable=True
    )
    parent: Mapped["Category | None"] = relationship(
        back_populates="children", remote_side=[id]
    )
    children: Mapped[list["Category"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )


enrollment = Table(
    f"{ADV_PREFIX}_ENROLLMENT",
    AdvBase.metadata,
    Column(
        "student_id",
        ForeignKey(f"{ADV_PREFIX}_STUDENT.id"),
        primary_key=True,
    ),
    Column(
        "course_id",
        ForeignKey(f"{ADV_PREFIX}_COURSE.id"),
        primary_key=True,
    ),
)


class Student(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_STUDENT"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(f"{ADV_PREFIX}_STUDENT_SEQ"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(20))
    courses: Mapped[list["Course"]] = relationship(
        secondary=enrollment, back_populates="students"
    )


class Course(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_COURSE"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(f"{ADV_PREFIX}_COURSE_SEQ"), primary_key=True
    )
    title: Mapped[str] = mapped_column(String(20))
    students: Mapped[list["Student"]] = relationship(
        secondary=enrollment, back_populates="courses"
    )


class Account(AdvBase):
    __tablename__ = f"{ADV_PREFIX}_ACCOUNT"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence(f"{ADV_PREFIX}_ACCOUNT_SEQ"), primary_key=True
    )
    owner: Mapped[str] = mapped_column(String(20))
    balance: Mapped[int] = mapped_column(Integer)
    version = Column(Integer, default=1)
    __mapper_args__ = {"version_id_col": version}


_ADV_TABLES = [
    f"{ADV_PREFIX}_PARCEL",
    f"{ADV_PREFIX}_ENROLLMENT",
    f"{ADV_PREFIX}_SHIPMENT",
    f"{ADV_PREFIX}_CATEGORY",
    f"{ADV_PREFIX}_STUDENT",
    f"{ADV_PREFIX}_COURSE",
    f"{ADV_PREFIX}_ACCOUNT",
]
_ADV_SEQUENCES = [
    f"{ADV_PREFIX}_PARCEL_SEQ",
    f"{ADV_PREFIX}_CATEGORY_SEQ",
    f"{ADV_PREFIX}_STUDENT_SEQ",
    f"{ADV_PREFIX}_COURSE_SEQ",
    f"{ADV_PREFIX}_ACCOUNT_SEQ",
]


def _drop_adv_objects(engine: Engine) -> None:
    # Association/child tables first; ignore missing-object errors.
    for name in _ADV_TABLES:
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(f'DROP TABLE "{name}"')
        except SQLAlchemyError:
            pass
    for name in _ADV_SEQUENCES:
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(f'DROP SEQUENCE "{name}"')
        except SQLAlchemyError:
            pass


@pytest.fixture
def adv_schema(engine: Engine) -> Iterator[None]:
    _drop_adv_objects(engine)
    AdvBase.metadata.create_all(engine)
    try:
        yield
    finally:
        _drop_adv_objects(engine)


def test_composite_pk_and_fk(adv_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        shipment = Shipment(
            depot=7,
            seq_no=3,
            label="depot-7",
            parcels=[Parcel(label="box"), Parcel(label="crate")],
        )
        session.add(shipment)
        session.commit()

    with Session(engine) as session:
        loaded = session.get(Shipment, (7, 3))
        assert loaded is not None
        assert loaded.label == "depot-7"
        assert sorted(parcel.label for parcel in loaded.parcels) == [
            "box",
            "crate",
        ]
        assert all(parcel.shipment is not None for parcel in loaded.parcels)


def test_self_referential_relationship(adv_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        root = Category(
            name="root",
            children=[Category(name="leaf-a"), Category(name="leaf-b")],
        )
        session.add(root)
        session.commit()
        root_id = root.id

    with Session(engine) as session:
        loaded = session.get(
            Category,
            root_id,
            options=[selectinload(Category.children)],
        )
        assert [child.name for child in loaded.children] == ["leaf-a", "leaf-b"]
        assert loaded.children[0].parent.name == "root"


def test_many_to_many_relationship(adv_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        student = Student(
            name="ada",
            courses=[Course(title="math"), Course(title="history")],
        )
        session.add(student)
        session.commit()
        student_id = student.id

    with Session(engine) as session:
        loaded = session.get(
            Student,
            student_id,
            options=[selectinload(Student.courses)],
        )
        assert sorted(course.title for course in loaded.courses) == [
            "history",
            "math",
        ]
        course = loaded.courses[0]
        assert [s.name for s in course.students] == ["ada"]


def test_merge_detached_instance(orm_schema: None, engine: Engine) -> None:
    with Session(engine) as session:
        parent = Parent(name="original")
        session.add(parent)
        session.commit()
        parent_id = parent.id
        detached = Parent(id=parent_id, name="merged")

    with Session(engine) as session:
        merged = session.merge(detached)
        assert merged.name == "merged"
        session.commit()

    with Session(engine) as session:
        assert session.get(Parent, parent_id).name == "merged"


def test_bulk_orm_update_and_delete(
    orm_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        session.add_all(
            [Parent(name="keep"), Parent(name="change"), Parent(name="change")]
        )
        session.commit()

    with Session(engine) as session:
        result = session.execute(
            update(Parent)
            .where(Parent.name == "change")
            .values(name="changed"),
            execution_options={"synchronize_session": "fetch"},
        )
        assert result.rowcount == 2
        session.commit()

    with Session(engine) as session:
        names = session.scalars(
            select(Parent.name).order_by(Parent.id)
        ).all()
        assert names == ["keep", "changed", "changed"]

        result = session.execute(
            delete(Parent).where(Parent.name == "changed"),
            execution_options={"synchronize_session": "fetch"},
        )
        assert result.rowcount == 2
        session.commit()

    with Session(engine) as session:
        remaining = session.scalars(select(Parent.name)).all()
        assert remaining == ["keep"]


def test_with_loader_criteria_filters_relationship(
    orm_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        session.add(
            Parent(
                name="p",
                children=[Child(name="visible"), Child(name="hidden")],
            )
        )
        session.commit()

    with Session(engine) as session:
        parent = session.scalars(
            select(Parent).options(
                selectinload(Parent.children),
                with_loader_criteria(Child, Child.name != "hidden"),
            )
        ).one()
        assert [child.name for child in parent.children] == ["visible"]


def test_version_id_optimistic_locking(
    adv_schema: None, engine: Engine
) -> None:
    with Session(engine) as session:
        account = Account(owner="ada", balance=100, version=1)
        session.add(account)
        session.commit()
        account_id = account.id
        assert account.version == 1

    with Session(engine) as first, Session(engine) as second:
        one = first.get(Account, account_id)
        two = second.get(Account, account_id)
        one.balance = 80
        first.commit()
        assert one.version == 2

        two.balance = 50
        # SQLAlchemy normally raises StaleDataError when the version WHERE
        # matches no row; Netezza instead aborts the concurrent UPDATE with
        # "Concurrent update or delete of same row".  Either proves the
        # optimistic-lock check fired.
        with pytest.raises((StaleDataError, SQLAlchemyError)):
            second.commit()
        second.rollback()

    with Session(engine) as session:
        final = session.get(Account, account_id)
        assert final.balance == 80
        assert final.version == 2
