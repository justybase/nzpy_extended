"""Request/response models for Flat report layouts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class FlatSort(BaseModel):
    key: str = Field(min_length=1, max_length=100)
    dir: Literal[-1, 1] = Field(
        description="-1 descending, 1 ascending")


class FlatLayout(BaseModel):
    report: str
    name: str
    column_order: list[str] = Field(default_factory=list)
    filters: dict[str, str] = Field(default_factory=dict)
    sort: FlatSort | None = None
    freeze_columns: bool = Field(
        default=True,
        description="Keep Code and Name pinned at the left edge.")
    updated_at: str | None = None
    builtin: bool = False


class FlatLayoutList(BaseModel):
    report: str
    active: str
    default_name: str | None = Field(
        default=None,
        description="Saved layout opened when the report starts; null uses "
                    "the last active layout.")
    configs: list[FlatLayout]
    default: FlatLayout


class FlatLayoutSave(BaseModel):
    report: str
    name: str = Field(min_length=1, max_length=60)
    column_order: list[str] = Field(default_factory=list)
    filters: dict[str, str] = Field(default_factory=dict)
    sort: FlatSort | None = None
    freeze_columns: bool = Field(
        default=True,
        description="Keep Code and Name pinned at the left edge.")


class FlatLayoutActivate(BaseModel):
    report: str
    name: str = Field(min_length=1, max_length=60)


class FlatLayoutDefault(BaseModel):
    report: str
    name: str = Field(min_length=1, max_length=60)
