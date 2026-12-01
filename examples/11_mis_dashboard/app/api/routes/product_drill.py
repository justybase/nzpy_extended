"""Product drill and product × organization matrix endpoints."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
import nzpy_extended as nzpy

from app.api.deps import (get_current_user, get_export_service,
                          get_report_service)
from app.core.roles import SessionUser
from app.schemas.product_drill import MatrixLevelResponse, ProductLevelResponse
from app.services import reporting
from app.services.export_service import ExportService, parse_flat_layout, MEDIA_TYPES
from app.services.hierarchy_drill import HierarchyKeyNotFound
from app.services.product_drill import ProductKeyNotFound
from app.services.product_matrix import MatrixKeyNotFound
from app.services.report_service import ReportService

router = APIRouter(prefix="/api/product-drill", tags=["product drill"],
                   dependencies=[Depends(get_current_user)])


def _errors(exc: Exception) -> HTTPException:
    if isinstance(exc, (ProductKeyNotFound, MatrixKeyNotFound,
                        HierarchyKeyNotFound)):
        return HTTPException(404, str(exc))
    if isinstance(exc, reporting.DataNotReady):
        return HTTPException(503, str(exc))
    if isinstance(exc, nzpy.Error):
        hint = " - run: python seed.py" if "not found" in str(exc).lower() else ""
        return HTTPException(503, f"Netezza error: {exc}{hint}")
    return HTTPException(422, str(exc))


@router.get("", response_model=ProductLevelResponse)
async def product_level(
    level: str = Query(default="group", pattern="^(group|subgroup|product)$"),
    parent: str | None = Query(default=None),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.product_level(
            level, parent, from_, to, user, as_of, attribution)
    except (ProductKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None


@router.get("/tree")
async def product_tree(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.product_tree(
            from_, to, user, as_of, attribution)
    except (ProductKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None


@router.get("/matrix/tree")
async def product_matrix_tree(
    detail: str = Query(default="group", pattern="^(group|subgroup)$"),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.product_matrix_tree(
            from_, to, user, as_of, attribution, detail)
    except (MatrixKeyNotFound, HierarchyKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None


@router.get("/export/{fmt}")
async def product_export(
    fmt: str,
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    layout: str = Query(default="report", pattern="^(report|simple)$"),
    flat: str | None = Query(default=None),
    flat_q: str | None = Query(default=None),
    export_service: ExportService = Depends(get_export_service),
    user: SessionUser = Depends(get_current_user),
) -> FileResponse:
    if fmt not in MEDIA_TYPES:
        raise HTTPException(400, f"fmt must be one of {sorted(MEDIA_TYPES)}")
    try:
        result = await export_service.export_product(
            "product_drill", fmt, from_, to, user, as_of, attribution,
            layout=layout, flat_layout=parse_flat_layout(flat, flat_q))
    except (ProductKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None
    return FileResponse(
        result.path,
        media_type=result.media_type,
        filename=result.filename,
        background=BackgroundTask(os.remove, result.path),
    )


@router.get("/matrix/export/{fmt}")
async def matrix_export(
    fmt: str,
    detail: str = Query(default="group", pattern="^(group|subgroup)$"),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    layout: str = Query(default="report", pattern="^(report|simple)$"),
    flat: str | None = Query(default=None),
    flat_q: str | None = Query(default=None),
    export_service: ExportService = Depends(get_export_service),
    user: SessionUser = Depends(get_current_user),
) -> FileResponse:
    if fmt not in MEDIA_TYPES:
        raise HTTPException(400, f"fmt must be one of {sorted(MEDIA_TYPES)}")
    view = "product_nested" if detail == "subgroup" else "product_matrix"
    try:
        result = await export_service.export_product(
            view, fmt, from_, to, user, as_of, attribution, layout=layout,
            flat_layout=parse_flat_layout(flat, flat_q))
    except (MatrixKeyNotFound, HierarchyKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None
    return FileResponse(
        result.path,
        media_type=result.media_type,
        filename=result.filename,
        background=BackgroundTask(os.remove, result.path),
    )


@router.get("/matrix", response_model=MatrixLevelResponse)
async def product_matrix_level(
    level: str = Query(default="region", pattern="^(region|branch|advisor)$"),
    parent: str | None = Query(default=None),
    detail: str = Query(default="group", pattern="^(group|subgroup)$"),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.product_matrix_level(
            level, parent, from_, to, user, as_of, attribution, detail=detail)
    except (MatrixKeyNotFound, HierarchyKeyNotFound, reporting.DataNotReady,
            nzpy.Error, ValueError) as exc:
        raise _errors(exc) from None
