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
    sorts: list[FlatSort] = Field(
        default_factory=list, max_length=4,
        description="Ordered sort keys; sort is the legacy primary key.")
    # FlatLayout deliberately permits widths up to 900 px; validation lives in
    # FlatPreferenceService so old stored layouts still load.
    column_widths: dict[str, int] = Field(
        default_factory=dict,
        description="Visible column widths in pixels.")
    hidden_columns: list[str] = Field(default_factory=list)
    search: str = Field(default="", max_length=200)
    freeze_columns: bool = Field(
        default=True,
        description="Legacy: true pins the identity columns.")
    freeze_count: int = Field(
        default=2, ge=0, le=50,
        description="How many leading columns stay pinned while scrolling.")
    panel: bool = Field(
        default=False,
        description="Open this layout in the one-record Panel view.")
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
    sorts: list[FlatSort] = Field(default_factory=list, max_length=4)
    column_widths: dict[str, int] = Field(default_factory=dict)
    hidden_columns: list[str] = Field(default_factory=list)
    search: str = Field(default="", max_length=200)
    freeze_columns: bool = Field(
        default=True,
        description="Keep Code and Name pinned at the left edge.")
    freeze_count: int = Field(default=2, ge=0, le=50)
    panel: bool = Field(default=False)


class FlatLayoutActivate(BaseModel):
    report: str
    name: str = Field(min_length=1, max_length=60)


class FlatLayoutDefault(BaseModel):
    report: str
    name: str = Field(min_length=1, max_length=60)
