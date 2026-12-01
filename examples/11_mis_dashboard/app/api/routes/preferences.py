"""Per-user Flat report layouts: order, filters, sort, freeze and defaults."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_current_user, get_flat_preferences
from app.core.roles import SessionUser
from app.schemas.flat_preferences import (
    FlatLayoutActivate,
    FlatLayoutDefault,
    FlatLayoutList,
    FlatLayoutSave,
)
from app.services.flat_preferences import (
    FlatPreferenceError,
    FlatPreferenceService,
)

router = APIRouter(prefix="/api/preferences/flat", tags=["preferences"])


def _error(exc: FlatPreferenceError) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("", response_model=FlatLayoutList, summary="List Flat layouts")
async def list_layouts(
    report: str = Query(min_length=1, max_length=80),
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.get(user.code, report)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.put("", response_model=FlatLayoutList,
            summary="Create or update a Flat layout")
async def save_layout(
    body: FlatLayoutSave,
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.save(
            user.code, body.report, body.name, body.column_order,
            body.filters, body.sort.model_dump() if body.sort else None,
            body.freeze_columns,
            sorts=[entry.model_dump() for entry in body.sorts],
            column_widths=body.column_widths,
            hidden_columns=body.hidden_columns,
            search=body.search,
            freeze_count=body.freeze_count,
            panel=body.panel)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.post("/activate", response_model=FlatLayoutList,
             summary="Activate a saved Flat layout")
async def activate_layout(
    body: FlatLayoutActivate,
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.activate(user.code, body.report, body.name)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.delete("", response_model=FlatLayoutList,
               summary="Delete a saved Flat layout")
async def delete_layout(
    report: str = Query(min_length=1, max_length=80),
    name: str = Query(min_length=1, max_length=60),
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.delete(user.code, report, name)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.post("/default", response_model=FlatLayoutList,
             summary="Set the report default Flat layout")
async def set_default_layout(
    body: FlatLayoutDefault,
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.set_default(user.code, body.report, body.name)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.delete("/default", response_model=FlatLayoutList,
               summary="Clear the report default Flat layout")
async def clear_default_layout(
    report: str = Query(min_length=1, max_length=80),
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.clear_default(user.code, report)
    except FlatPreferenceError as exc:
        raise _error(exc) from None


@router.post("/reset", response_model=FlatLayoutList,
             summary="Reset to the Default Flat layout")
async def reset_layout(
    report: str = Query(min_length=1, max_length=80),
    user: SessionUser = Depends(get_current_user),
    service: FlatPreferenceService = Depends(get_flat_preferences),
) -> dict[str, Any]:
    try:
        return await service.reset(user.code, report)
    except FlatPreferenceError as exc:
        raise _error(exc) from None
