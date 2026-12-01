"""Tests for durable per-user Flat report layouts."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.routes.preferences import (  # noqa: E402
    activate_layout,
    clear_default_layout,
    delete_layout,
    list_layouts,
    reset_layout,
    save_layout,
    set_default_layout,
)
from app.core.roles import SessionUser  # noqa: E402
from app.schemas.flat_preferences import (  # noqa: E402
    FlatLayoutActivate,
    FlatLayoutDefault,
    FlatLayoutSave,
    FlatSort,
)
from app.services.flat_preferences import (  # noqa: E402
    DEFAULT_NAME,
    FlatPreferenceError,
    FlatPreferenceService,
)

USER = SessionUser(code="HQ_FULL01", name="HQ user", role="HQ_FULL_ACCESS")
OTHER = SessionUser(code="BR_DIR_BEL01", name="Branch director",
                    role="BRANCH_DIRECTOR", branch_id=2)


@pytest.fixture()
def service(tmp_path: Path) -> FlatPreferenceService:
    store = FlatPreferenceService(tmp_path / "preferences")
    yield store
    store.close()


async def test_default_layout_is_always_available(
        service: FlatPreferenceService) -> None:
    payload = await service.get(USER.code, "product_drill")

    assert payload["active"] == DEFAULT_NAME
    assert payload["configs"] == []
    assert payload["default"]["name"] == DEFAULT_NAME
    assert payload["default"]["column_order"] == []
    assert payload["default"]["filters"] == {}
    assert payload["default"]["sort"] is None
    assert payload["default"]["builtin"] is True


async def test_multiple_named_layouts_and_activation(
        service: FlatPreferenceService) -> None:
    first = await service.save(
        USER.code, "product_drill", "Loans only",
        ["code", "name", "amount"], {"name": "loan"}, {"key": "amount", "dir": -1})
    assert first["active"] == "Loans only"
    assert [config["name"] for config in first["configs"]] == ["Loans only"]

    second = await service.save(
        USER.code, "product_drill", "By code",
        ["code", "amount"], {}, {"key": "code", "dir": 1})

    assert second["active"] == "By code"
    assert {config["name"] for config in second["configs"]} == {
        "Loans only", "By code"}

    activated = await service.activate(
        USER.code, "product_drill", "Loans only")
    assert activated["active"] == "Loans only"

    reset = await service.reset(USER.code, "product_drill")
    assert reset["active"] == DEFAULT_NAME
    # Reset changes the active pointer but keeps saved layouts.
    assert len(reset["configs"]) == 2


async def test_freeze_columns_round_trip(service: FlatPreferenceService) -> None:
    payload = await service.save(
        USER.code, "product_drill", "Unfrozen",
        ["code", "name"], {}, None, False)
    config = payload["configs"][0]
    assert config["freeze_columns"] is False

    loaded = await service.get(USER.code, "product_drill")
    assert loaded["configs"][0]["freeze_columns"] is False

    # Older payloads without the field default to frozen.
    key = service._config_key(USER.code, "product_drill", "Unfrozen")
    assert service._cache is not None
    stored = service._cache.get(key)
    stored.pop("freeze_columns")
    service._cache.set(key, stored)
    old = await service.get(USER.code, "product_drill")
    assert old["configs"][0]["freeze_columns"] is True


async def test_custom_layout_can_become_the_report_default(
        service: FlatPreferenceService) -> None:
    await service.save(
        USER.code, "product_drill", "Daily view", ["code"], {}, None)

    payload = await service.set_default(
        USER.code, "product_drill", "Daily view")
    assert payload["default_name"] == "Daily view"
    assert payload["active"] == "Daily view"

    restored = await service.get(USER.code, "product_drill")
    assert restored["default_name"] == "Daily view"

    cleared = await service.clear_default(USER.code, "product_drill")
    assert cleared["default_name"] is None
    assert cleared["active"] == "Daily view"

    # Clearing while the built-in layout is active leaves that choice alone.
    await service.set_default(USER.code, "product_drill", "Daily view")
    await service.activate(USER.code, "product_drill", DEFAULT_NAME)
    builtin = await service.clear_default(USER.code, "product_drill")
    assert builtin["default_name"] is None
    assert builtin["active"] == DEFAULT_NAME

    with pytest.raises(FlatPreferenceError, match="Unknown layout"):
        await service.set_default(USER.code, "product_drill", "missing")


async def test_deleting_the_default_layout_clears_the_pointer(
        service: FlatPreferenceService) -> None:
    await service.save(
        USER.code, "product_drill", "Temporary", ["code"], {}, None)
    await service.set_default(USER.code, "product_drill", "Temporary")

    payload = await service.delete(USER.code, "product_drill", "Temporary")

    assert payload["default_name"] is None
    assert payload["active"] == DEFAULT_NAME


async def test_reports_and_users_are_isolated(
        service: FlatPreferenceService) -> None:
    await service.save(
        USER.code, "product_drill", "Mine", ["code"], {"code": "a"},
        {"key": "code", "dir": 1})
    await service.save(
        USER.code, "product_matrix", "Mine", ["name"], {"name": "b"},
        {"key": "name", "dir": -1})
    await service.save(
        OTHER.code, "product_drill", "Mine", ["amount"], {}, None)

    drill = await service.get(USER.code, "product_drill")
    matrix = await service.get(USER.code, "product_matrix")
    other = await service.get(OTHER.code, "product_drill")

    assert drill["configs"][0]["column_order"] == ["code"]
    assert matrix["configs"][0]["column_order"] == ["name"]
    assert other["configs"][0]["column_order"] == ["amount"]


async def test_layouts_survive_a_new_service_instance(tmp_path: Path) -> None:
    directory = tmp_path / "preferences"
    first = FlatPreferenceService(directory)
    await first.save(
        USER.code, "product_nested", "Nested",
        ["code", "name"], {"name": "dublin"}, {"key": "total", "dir": 1})
    first.close()

    second = FlatPreferenceService(directory)
    try:
        payload = await second.get(USER.code, "product_nested")
        assert payload["active"] == "Nested"
        assert payload["configs"][0]["filters"] == {"name": "dublin"}
        assert payload["configs"][0]["sort"] == {"key": "total", "dir": 1}
    finally:
        second.close()


async def test_delete_active_layout_falls_back_to_default(
        service: FlatPreferenceService) -> None:
    await service.save(
        USER.code, "hierarchy_drill", "Temp", ["code"], {}, None)

    payload = await service.delete(USER.code, "hierarchy_drill", "Temp")

    assert payload["active"] == DEFAULT_NAME
    assert payload["configs"] == []


async def test_validation_rejects_invalid_layouts(
        service: FlatPreferenceService) -> None:
    with pytest.raises(FlatPreferenceError, match="Unknown Flat report"):
        await service.get(USER.code, "unknown_report")

    with pytest.raises(FlatPreferenceError, match="required"):
        await service.save(USER.code, "product_drill", " ", [], {}, None)

    with pytest.raises(FlatPreferenceError, match="at most"):
        await service.save(USER.code, "product_drill", "x" * 61, [], {}, None)

    with pytest.raises(FlatPreferenceError, match="built in"):
        await service.save(USER.code, "product_drill", "default", [], {}, None)

    with pytest.raises(FlatPreferenceError, match="sort.dir"):
        await service.save(
            USER.code, "product_drill", "Bad sort", [], {},
            {"key": "amount", "dir": 0})

    with pytest.raises(FlatPreferenceError, match="Invalid column filter"):
        await service.save(
            USER.code, "product_drill", "Big filter", [],
            {"name": "x" * 201}, None)

    with pytest.raises(FlatPreferenceError, match="freeze_columns"):
        await service.save(
            USER.code, "product_drill", "Bad freeze", [], {}, None, "yes")

    with pytest.raises(FlatPreferenceError, match="column width"):
        await service.save(
            USER.code, "product_drill", "Tiny column", [], {}, None,
            column_widths={"name": 10})

    with pytest.raises(FlatPreferenceError, match="up to 4"):
        await service.save(
            USER.code, "product_drill", "Too many sorts", [], {}, None,
            sorts=[{"key": f"k{index}", "dir": 1} for index in range(5)])

    with pytest.raises(FlatPreferenceError, match="freeze_count"):
        await service.save(
            USER.code, "product_drill", "Bad freeze count", [], {}, None,
            freeze_count=99)

    with pytest.raises(FlatPreferenceError, match="cannot be deleted"):
        await service.delete(USER.code, "product_drill", DEFAULT_NAME)


async def test_duplicate_names_differing_only_by_case_are_rejected(
        service: FlatPreferenceService) -> None:
    await service.save(USER.code, "product_drill", "Loans", [], {}, None)

    with pytest.raises(FlatPreferenceError, match="already exists"):
        await service.save(USER.code, "product_drill", "loans", [], {}, None)

    # An exact update of the existing layout still works.
    updated = await service.save(
        USER.code, "product_drill", "Loans", ["code"], {}, None)
    assert updated["configs"][0]["column_order"] == ["code"]


async def test_layout_count_is_bounded(
        service: FlatPreferenceService, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.services.flat_preferences as module

    monkeypatch.setattr(module, "_MAX_LAYOUTS", 1)
    await service.save(USER.code, "product_drill", "One", [], {}, None)

    with pytest.raises(FlatPreferenceError, match="at most 1"):
        await service.save(USER.code, "product_drill", "Two", [], {}, None)


async def test_unknown_layout_cannot_be_activated(
        service: FlatPreferenceService) -> None:
    with pytest.raises(FlatPreferenceError, match="Unknown layout"):
        await service.activate(USER.code, "product_drill", "missing")


async def test_disabled_store_keeps_default_and_refuses_saves(
        tmp_path: Path) -> None:
    service = FlatPreferenceService(None)
    try:
        payload = await service.get(USER.code, "product_drill")
        assert payload["active"] == DEFAULT_NAME
        assert payload["configs"] == []

        with pytest.raises(FlatPreferenceError, match="disabled"):
            await service.save(USER.code, "product_drill", "Any", [], {}, None)

        activated = await service.activate(
            USER.code, "product_drill", DEFAULT_NAME)
        assert activated["active"] == DEFAULT_NAME
    finally:
        service.close()


async def test_route_layer_round_trip(service: FlatPreferenceService) -> None:
    saved = await save_layout(
        FlatLayoutSave(
            report="product_matrix", name="High values", column_order=["code"],
            filters={"amount": ">1000"}, freeze_columns=False,
            sort=FlatSort(key="amount", dir=-1),
            sorts=[FlatSort(key="amount", dir=-1),
                   FlatSort(key="code", dir=1)],
            column_widths={"name": 320}, hidden_columns=["status"],
            search="loan", freeze_count=1, panel=True),
        user=USER, service=service)
    assert saved["active"] == "High values"
    assert saved["configs"][0]["freeze_columns"] is False
    assert saved["configs"][0]["sorts"] == [
        {"key": "amount", "dir": -1}, {"key": "code", "dir": 1}]
    assert saved["configs"][0]["column_widths"] == {"name": 320}
    assert saved["configs"][0]["hidden_columns"] == ["status"]
    assert saved["configs"][0]["search"] == "loan"
    assert saved["configs"][0]["freeze_count"] == 1
    assert saved["configs"][0]["panel"] is True

    listed = await list_layouts(
        report="product_matrix", user=USER, service=service)
    assert listed["configs"][0]["filters"] == {"amount": ">1000"}

    default = await set_default_layout(
        FlatLayoutDefault(report="product_matrix", name="High values"),
        user=USER, service=service)
    assert default["default_name"] == "High values"

    cleared = await clear_default_layout(
        report="product_matrix", user=USER, service=service)
    assert cleared["default_name"] is None

    activated = await activate_layout(
        FlatLayoutActivate(report="product_matrix", name=DEFAULT_NAME),
        user=USER, service=service)
    assert activated["active"] == DEFAULT_NAME

    reset = await reset_layout(
        report="product_matrix", user=USER, service=service)
    assert reset["active"] == DEFAULT_NAME

    deleted = await delete_layout(
        report="product_matrix", name="High values", user=USER,
        service=service)
    assert deleted["configs"] == []


async def test_route_layer_maps_validation_errors(
        service: FlatPreferenceService) -> None:
    with pytest.raises(HTTPException) as caught:
        await list_layouts(
            report="unknown", user=USER, service=service)
    assert caught.value.status_code == 422

    with pytest.raises(HTTPException) as caught:
        await delete_layout(
            report="product_drill", name=DEFAULT_NAME, user=USER,
            service=service)
    assert caught.value.status_code == 422
