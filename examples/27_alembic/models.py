"""Declarative models used by the Alembic example."""

from __future__ import annotations

from sqlalchemy import BigInteger, Sequence, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "EXAMPLE_USERS"
    __table_args__ = {"netezza_distribute_on": ["id"]}

    id: Mapped[int] = mapped_column(
        BigInteger, Sequence("EXAMPLE_USERS_SEQ"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(50), nullable=False)
