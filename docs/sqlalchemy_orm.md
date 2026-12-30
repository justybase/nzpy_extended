# SQLAlchemy ORM

The `netezza` dialect supports SQLAlchemy 2.0 ORM mappings over the
synchronous engine, including `Session`, relationships, eager loaders, and
reflected-table mappings.

## Models and sequences

Netezza has no identity columns and no `RETURNING`. Use a client-side
`Sequence` for generated primary keys; SQLAlchemy executes
`SELECT NEXT VALUE FOR ...` before the insert, so the ORM receives the key.

```python
from sqlalchemy import BigInteger, ForeignKey, Sequence, String, create_engine
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, relationship,
)

class Base(DeclarativeBase):
    pass

class Parent(Base):
    __tablename__ = "parents"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("parents_id_seq"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    children: Mapped[list["Child"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )

class Child(Base):
    __tablename__ = "children"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("children_id_seq"), primary_key=True
    )
    parent_id: Mapped[int] = mapped_column(ForeignKey("parents.id"))
    name: Mapped[str] = mapped_column(String(100))
    parent: Mapped[Parent] = relationship(back_populates="children")

engine = create_engine(
    "netezza+nzpy_extended://user:password@host:5480/JUST_DATA"
)
Base.metadata.create_all(engine)
```

## Session usage

```python
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

with Session(engine) as session:
    parent = Parent(name="alpha", children=[Child(name="one")])
    session.add(parent)
    session.commit()
    print(parent.id, parent.children[0].id)

with Session(engine) as session:
    parent = session.scalars(
        select(Parent).options(selectinload(Parent.children))
    ).one()
    print(parent.name, [child.name for child in parent.children])
```

`add_all()`, `flush()`, `commit()`, `rollback()`, `Session.get()`,
`refresh()`, `merge()`, bulk ORM update/delete (with
`synchronize_session="fetch"`), ORM update/delete, and cascade deletes are
covered by `tests/test_sqlalchemy_orm_live.py`.

## Advanced mappings

The live suite also covers:

- composite primary keys and composite foreign keys,
- self-referential relationships (`remote_side`),
- many-to-many relationships through an association table,
- `with_loader_criteria` filtering of eager-loaded relationships,
- optimistic locking with a `version_id_col` counter (Netezza aborts the
  losing concurrent `UPDATE` with a server error instead of returning zero
  rows, so either `StaleDataError` or the server's concurrent-update error
  proves the check fired).

## Transactions without savepoints

Netezza has no `SAVEPOINT`, so structure work as: flush inside the outer
transaction, catch failures, roll the whole unit of work back, and retry in a
fresh transaction/session. `Session.begin_nested()` raises
`InvalidRequestError` on this dialect.

## Reflected mappings

Reflection returns the catalog spelling of identifiers. Netezza folds
unquoted names to upper case, so a reflected table typically exposes
`ID`/`NAME` attributes:

```python
from sqlalchemy import MetaData, Table
from sqlalchemy.orm import DeclarativeBase

metadata = MetaData()
parents = Table("PARENTS", metadata, autoload_with=engine)

class ReflectedBase(DeclarativeBase):
    pass

class ReflectedParent(ReflectedBase):
    __table__ = parents
```

## Limitations

- Netezza has no `SAVEPOINT`; `Session.begin_nested()` raises
  `InvalidRequestError`. Use the outer transaction and explicit rollback.
- `AUTOINCREMENT` is not available; reflected integer primary keys are mapped
  with `autoincrement=False`. Supply keys through a `Sequence`.
- Multi-row `VALUES` is not supported, so ORM bulk inserts use DB-API
  `executemany` and `insertmanyvalues` is disabled.
- For the async ORM, relationship access must use eager loaders; see
  [Native asyncio](sqlalchemy_async.md).
