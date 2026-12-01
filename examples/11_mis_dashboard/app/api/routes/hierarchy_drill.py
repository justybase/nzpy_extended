"""GET /api/hierarchy-drill — one hierarchy level with its measure grid."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
import nzpy_extended as nzpy

from app.api.deps import get_current_user, get_export_service, get_report_service
from app.core.roles import SessionUser
from app.schemas.hierarchy_drill import HierarchyLevelResponse
from app.services import reporting
from app.services.export_service import ExportService, parse_flat_layout
from app.services.hierarchy_drill import HierarchyKeyNotFound
from app.services.report_service import ReportService

router = APIRouter(prefix="/api/hierarchy-drill", tags=["organization drill"],
                   dependencies=[Depends(get_current_user)])


@router.get("", response_model=HierarchyLevelResponse)
async def hierarchy_level(
    level: str = Query(default="region", pattern="^(region|branch|advisor)$"),
    parent: str | None = Query(default=None),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.hierarchy_level(
            level, parent, from_, to, user, as_of, attribution)
    except HierarchyKeyNotFound as exc:
        raise HTTPException(404, str(exc)) from None
    except reporting.DataNotReady as exc:
        raise HTTPException(503, str(exc)) from None
    except nzpy.Error as exc:
        hint = " — run: python seed.py" if "not found" in str(exc).lower() else ""
        raise HTTPException(503, f"Netezza error: {exc}{hint}") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/tree")
async def hierarchy_tree(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.hierarchy_tree(
            from_, to, user, as_of, attribution)
    except reporting.DataNotReady as exc:
        raise HTTPException(503, str(exc)) from None
    except nzpy.Error as exc:
        hint = " — run: python seed.py" if "not found" in str(exc).lower() else ""
        raise HTTPException(503, f"Netezza error: {exc}{hint}") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/flat", response_model=HierarchyLevelResponse)
async def hierarchy_flat(
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    attribution: str = Query(default="historical"),
    report_service: ReportService = Depends(get_report_service),
    user: SessionUser = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await report_service.hierarchy_flat(
            from_, to, user, as_of, attribution)
    except reporting.DataNotReady as exc:
        raise HTTPException(503, str(exc)) from None
    except nzpy.Error as exc:
        hint = " — run: python seed.py" if "not found" in str(exc).lower() else ""
        raise HTTPException(503, f"Netezza error: {exc}{hint}") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/export/{fmt}")
async def export_hierarchy(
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
    try:
        result = await export_service.export_hierarchy(
            fmt, from_, to, user, as_of, attribution, layout=layout,
            flat_layout=parse_flat_layout(flat, flat_q))
    except reporting.DataNotReady as exc:
        raise HTTPException(503, str(exc)) from None
    except nzpy.Error as exc:
        hint = " — run: python seed.py" if "not found" in str(exc).lower() else ""
        raise HTTPException(503, f"Netezza error: {exc}{hint}") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return FileResponse(
        result.path,
        media_type=result.media_type,
        filename=result.filename,
        background=BackgroundTask(os.remove, result.path),
    )
