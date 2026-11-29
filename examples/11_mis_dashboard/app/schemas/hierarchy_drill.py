"""Contract for the one-level-at-a-time hierarchy drill grid."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.schemas.report import ColumnSpec, PeriodInfo


class HierarchyGroup(BaseModel):
    label: str
    start: int
    span: int
    description: str = ""


class HierarchyCells(BaseModel):
    code: str | None = None
    name: str | None = None
    amount: float | None = None
    plan: float | None = None
    attainment: float | None = None
    mom: float | None = None
    deals: int | None = None
    avg_ticket: float | None = None
    share: float | None = None
    commission: float | None = None
    quality: float | None = None
    rating: float | None = None
    status: str = "neutral"


class HierarchyNode(BaseModel):
    id: int | None = None
    code: str | None = None
    name: str
    subtitle: str = ""
    level: str
    has_children: bool
    child_count: int = 0
    status: str = "neutral"
    path: str = ""
    cells: HierarchyCells


class HierarchyTotal(BaseModel):
    cells: HierarchyCells


class HierarchyDefaultExpansion(BaseModel):
    enabled: bool = False
    level: str | None = None
    codes: list[str] = Field(default_factory=list)
    reason: str = ""


class HierarchyLevelResponse(BaseModel):
    level: str
    parent: dict[str, Any] | None = None
    columns: list[ColumnSpec] = Field(default_factory=list)
    groups: list[HierarchyGroup] = Field(default_factory=list)
    rows: list[HierarchyNode] = Field(default_factory=list)
    total: HierarchyTotal
    period: PeriodInfo
    comparison: PeriodInfo | None = None
    default_expansion: HierarchyDefaultExpansion = Field(
        default_factory=HierarchyDefaultExpansion)
    freshness: dict[str, Any] = Field(default_factory=dict)
    reporting_context: dict[str, Any] = Field(default_factory=dict)
