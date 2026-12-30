"""Synchronous SQLAlchemy Core + ORM example for nzpy_extended.

Run with NZ_DEV_* variables set (see tests/conftest.py).  Without them the
script only prints the DDL/DML it would execute.
"""

from __future__ import annotations

import os

from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Sequence,
    String,
    create_engine,
    select,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    selectinload,
)
from sqlalchemy.schema import CreateTable


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "EXAMPLE_AUTHORS"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("EXAMPLE_AUTHORS_SEQ"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50))
    books: Mapped[list["Book"]] = relationship(
        back_populates="author", cascade="all, delete-orphan"
    )


class Book(Base):
    __tablename__ = "EXAMPLE_BOOKS"

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("EXAMPLE_BOOKS_SEQ"), primary_key=True
    )
    author_id: Mapped[int] = mapped_column(
        ForeignKey("EXAMPLE_AUTHORS.id")
    )
    title: Mapped[str] = mapped_column(String(80))
    author: Mapped[Author] = relationship(back_populates="books")


def _url() -> str | None:
    keys = ("NZ_DEV_HOST", "NZ_DEV_PORT", "NZ_DEV_DATABASE", "NZ_DEV_USER", "NZ_DEV_PASSWORD")
    if any(not os.environ.get(key) for key in keys):
        return None
    return (
        "netezza+nzpy_extended://"
        f"{os.environ['NZ_DEV_USER']}:{os.environ['NZ_DEV_PASSWORD']}"
        f"@{os.environ['NZ_DEV_HOST']}:{os.environ['NZ_DEV_PORT']}"
        f"/{os.environ['NZ_DEV_DATABASE']}"
    )


def main() -> None:
    url = _url()
    if url is None:
        for table in Base.metadata.sorted_tables:
            print(CreateTable(table))
        print("Set NZ_DEV_HOST/NZ_DEV_PORT/NZ_DEV_DATABASE/NZ_DEV_USER/NZ_DEV_PASSWORD to run live.")
        return

    engine = create_engine(url, pool_pre_ping=True)
    try:
        Base.metadata.drop_all(engine, checkfirst=True)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(
                Author(name="Ada", books=[Book(title="Notes"), Book(title="Sketches")])
            )
            session.commit()

        with Session(engine) as session:
            author = session.scalars(
                select(Author).options(selectinload(Author.books))
            ).one()
            print(author.id, author.name, [book.title for book in author.books])
    finally:
        Base.metadata.drop_all(engine, checkfirst=True)
        engine.dispose()


if __name__ == "__main__":
    main()
