"""Contracts for the product drill and the product × organization matrix."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.schemas.report import ColumnSpec, PeriodInfo


class ProductCells(BaseModel):
    code: str | None = None
    name: str | None = None
    amount: float | None = None
    deals: int | None = None
    avg_ticket: float | None = None
    commission: float | None = None
    share: float | None = None
    mom: float | None = None


class ProductNode(BaseModel):
    code: str | None = None
    name: str
    subtitle: str = ""
    level: str
    has_children: bool
    child_count: int = 0
    status: str = "neutral"
    path: str = ""
    cells: ProductCells


class ProductTotal(BaseModel):
    cells: ProductCells


class ProductLevelResponse(BaseModel):
    level: str
    parent: dict[str, Any] | None = None
    columns: list[ColumnSpec] = Field(default_factory=list)
    groups: list[dict[str, Any]] = Field(default_factory=list)
    rows: list[ProductNode] = Field(default_factory=list)
    total: ProductTotal
    period: PeriodInfo
    comparison: PeriodInfo | None = None
    freshness: dict[str, Any] = Field(default_factory=dict)
    reporting_context: dict[str, Any] = Field(default_factory=dict)
    # Optional first-load expansion policy, mirrored from the hierarchy drill.
    # Product roots are groups, so it stays disabled there; the matrix opens on
    # regions and can therefore expand the user's own region.
    default_expansion: dict[str, Any] = Field(default_factory=dict)


class MatrixNode(BaseModel):
    code: str | None = None
    name: str
    subtitle: str = ""
    level: str
    has_children: bool
    child_count: int = 0
    status: str = "neutral"
    path: str = ""
    cells: dict[str, Any] = Field(default_factory=dict)


class MatrixTotal(BaseModel):
    cells: dict[str, Any] = Field(default_factory=dict)


class MatrixLevelResponse(BaseModel):
    level: str
    parent: dict[str, Any] | None = None
    columns: list[ColumnSpec] = Field(default_factory=list)
    groups: list[dict[str, Any]] = Field(default_factory=list)
    header_rows: list[list[dict[str, Any]]] = Field(default_factory=list)
    rows: list[MatrixNode] = Field(default_factory=list)
    total: MatrixTotal
    period: PeriodInfo
    comparison: PeriodInfo | None = None
    freshness: dict[str, Any] = Field(default_factory=dict)
    reporting_context: dict[str, Any] = Field(default_factory=dict)
    default_expansion: dict[str, Any] = Field(default_factory=dict)
