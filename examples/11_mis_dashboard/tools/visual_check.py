#!/usr/bin/env python3
"""
Browser-based visual check — catches layout regressions in the dashboard UI.

Runs a real headless Chromium (Playwright) against the running app and checks
layout invariants on the pages that changed most recently:

    - overview page: renders without horizontal overflow
    - daily brief: KPI cards, network strip, chart canvas, day table;
      the print emulation hides the sidebar
    - authentication: the tester logs in, switches users; pickers lock to the
      allowed scope; the badge updates
    - backend-owned rows: an intercepted group response with values that do
      not equal the sum of its children stays verbatim after expansion
    - progress gallery: twelve treatments render, the live preview switches
      method, and the gallery fits the viewport
    - hierarchy drill: a region head starts expanded, can opt out, and the
      preference survives a reload
    - Flat sheets: value lists, chips, freeze, hide/unhide, the layout picker,
      panel mode and a real styled download whose row count equals the sheet's

Screenshots are saved to tools/screenshots/ for manual review. Any failed
assertion exits with a non-zero code and a message — the screenshots are
still written so you can see what happened.

Usage:
    python tools/visual_check.py [--base http://127.0.0.1:8481] [--out tools/screenshots]
    pip install playwright && python -m playwright install chromium
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {name}" + (f" — {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(f"{name}: {detail}")


def no_horizontal_overflow(page) -> bool:
    return page.evaluate(
        "document.documentElement.scrollWidth <= window.innerWidth + 1")


def visible(page, selector: str) -> bool:
    el = page.query_selector(selector)
    if el is None:
        return False
    box = el.bounding_box()
    return box is not None and box["width"] > 0 and box["height"] > 0


def wait_for(page, selector: str, timeout: int = 15000) -> bool:
    """Wait for the element to exist in the DOM.

    Uses state="attached" on purpose: <option> elements inside a closed
    <select> dropdown are never "visible" even though they are rendered.
    """
    try:
        page.wait_for_selector(selector, state="attached", timeout=timeout)
        return True
    except Exception:
        return False


def open_menu(page, label: str) -> bool:
    page.click(f"#menu .menu-item:has-text('{label}')")
    return True


def sign_in_as_tester(page) -> None:
    page.fill("#login-username", "app.tester")
    page.fill("#login-password", "Demo-Tester-2026!")
    page.click("#login-submit")
    page.wait_for_selector("#app:not([hidden])", state="visible", timeout=15000)


def switch_persona(page, code: str, expected: str) -> None:
    """Switch the tester persona and wait for the badge, not a fixed delay."""
    page.select_option("#user-select", code)
    page.wait_for_function(
        "(text) => (document.querySelector('#user-badge')?.textContent || '')"
        ".includes(text)",
        arg=expected,
        timeout=20000,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:8481")
    ap.add_argument("--out", default="tools/screenshots")
    args = ap.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        # ------------------------------------------------------------ overview
        print("Overview page")
        page.goto(args.base, wait_until="networkidle")
        check("login screen renders", visible(page, "#login-view"))
        sign_in_as_tester(page)
        check("overview loads", wait_for(page, "#kpis .kpi"))
        check("overview no horizontal overflow", no_horizontal_overflow(page))
        check("period selectors have labels",
              page.locator("#select-from option").first.text_content()
              and page.locator("#select-to option").first.text_content(),
              "month labels are missing")
        filter_panel = page.evaluate("""() => {
          const bar = document.querySelector('.toolbar');
          const barStyle = getComputedStyle(bar);
          const select = document.querySelector('#select-from');
          const label = document.querySelector('#from-label');
          return {
            radius: barStyle.borderRadius,
            shadow: barStyle.boxShadow,
            selectHeight: Math.round(select.getBoundingClientRect().height),
            labelTransform: getComputedStyle(label).textTransform,
          };
        }""")
        check("filter panel matches table chrome",
              filter_panel["radius"] == "1px"
              and filter_panel["shadow"] == "none"
              and filter_panel["selectHeight"] == 30
              and filter_panel["labelTransform"] == "uppercase",
              str(filter_panel))
        # Wait for report data, not just the skeleton cards, so a slow first
        # response cannot make these two checks flaky.
        check("overview has decision insight area",
              wait_for(page, "#insights .insight"))
        try:
            page.wait_for_function(
                "() => [...document.querySelectorAll('#kpis .kpi-label')]"
                ".some((el) => /plan/i.test(el.textContent || ''))",
                timeout=15000,
            )
        except Exception:
            pass
        check("overview has plan KPI",
              page.locator("#kpis .kpi-label").all_text_contents()
              and any("plan" in text.lower() for text in page.locator("#kpis .kpi-label").all_text_contents()))
        check("latest exact snapshot selected",
              page.locator("#select-as-of").input_value() == "2026-08-15",
              page.locator("#select-as-of").input_value())
        # Every report table, including this one, is a spreadsheet surface.
        page.wait_for_selector(
            "#synthetic-table tbody tr[data-row='3'] td[data-col='2']",
            timeout=15000)
        start = page.locator(
            "#synthetic-table tbody tr[data-row='1'] td[data-col='1']")
        end = page.locator(
            "#synthetic-table tbody tr[data-row='3'] td[data-col='2']")
        start.scroll_into_view_if_needed()
        box1, box2 = start.bounding_box(), end.bounding_box()
        if box1 and box2:
            page.mouse.move(box1["x"] + 6, box1["y"] + 6)
            page.mouse.down()
            page.mouse.move(box2["x"] + 6, box2["y"] + 6, steps=5)
            page.mouse.up()
            page.wait_for_timeout(80)
            marked = page.evaluate(
                """() => ({
                  cells: document.querySelectorAll(
                    '#synthetic-table tbody td.is-selected').length,
                  head: document.querySelectorAll(
                    '#synthetic-table thead th.is-selected').length,
                })"""
            )
            check("report tables support drag cell selection",
                  marked["cells"] >= 6 and marked["head"] >= 2, str(marked))
            page.screenshot(path=str(out_dir / "13_cell_selection.png"))
            page.keyboard.press("Escape")
        page.screenshot(path=str(out_dir / "01_overview.png"))

        # --------------------------------------------- point-in-time reporting
        print("Point-in-time MIS")
        open_menu(page, "Daily performance")
        check("comparison cards render", wait_for(page, "#comparison-grid .comparison-card")
              and page.locator("#comparison-grid .comparison-card").count() == 5)
        check("performance breakdown renders",
              page.locator("#performance-table tbody tr").count() > 0)
        check("as-of context visible", "2026-08-15" in (page.text_content("#page-subtitle") or ""))
        page.screenshot(path=str(out_dir / "01b_daily_performance.png"))

        open_menu(page, "Champions League")
        try:
            page.wait_for_function("document.querySelector('#league-rules')?.textContent.includes('Eligibility')",
                                   timeout=15000)
        except Exception:
            pass
        check("league rules visible", "Eligibility" in (page.text_content("#league-rules") or ""))
        try:
            page.wait_for_selector("#league-table tbody tr", state="attached", timeout=15000)
        except Exception:
            pass
        check("league table renders", page.locator("#league-table tbody tr").count() > 0)

        open_menu(page, "Data quality")
        check("quality gate passes", wait_for(page, ".quality-banner.status-pass"))
        check("quality checks render", page.locator(".quality-check").count() >= 6)

        # ------------------------------------------------------------ brief
        print("Daily brief page")
        open_menu(page, "Daily brief")
        check("brief hides report-only toolbar",
              page.is_hidden("#dim-label") and page.is_hidden("#btn-charts-pdf"))
        check("brief renders", wait_for(page, ".brief .brief-kpis .kpi"))
        check("brief has 6 KPI cards",
              page.locator(".brief .brief-kpis .kpi").count() == 6,
              f"count={page.locator('.brief .brief-kpis .kpi').count()}")
        check("network KPI strip visible", visible(page, ".brief-net"))
        canvas = page.query_selector("#brief-canvas")
        cbox = canvas.bounding_box() if canvas else None
        check("brief chart canvas rendered",
              cbox is not None and cbox["width"] > 100 and cbox["height"] > 50)
        check("brief stops at exact snapshot day",
              page.locator("#brief-table tbody tr").count() == 15,
              f"rows={page.locator('#brief-table tbody tr').count()}")
        check("brief no horizontal overflow", no_horizontal_overflow(page))
        page.screenshot(path=str(out_dir / "02_brief.png"))

        # print emulation — sidebar must disappear, brief stays
        page.emulate_media(media="print")
        page.evaluate("window.dispatchEvent(new Event('beforeprint'))")
        page.wait_for_timeout(400)  # Chart.js finishes resizing to the print box.
        check("print: sidebar hidden",
              not visible(page, "#sidebar") or page.is_hidden("#sidebar"))
        check("print: brief visible", visible(page, ".brief"))
        page.screenshot(path=str(out_dir / "03_brief_print.png"))
        pdf = page.pdf(prefer_css_page_size=True, print_background=True)
        (out_dir / "03_brief.pdf").write_bytes(pdf)
        check("print: brief fits one A4 page",
              len(re.findall(rb"/Type\s*/Page\b", pdf)) == 1)
        page.emulate_media(media="screen")

        # ------------------------------------------------- progress gallery
        print("Progress gallery")
        open_menu(page, "Progress gallery")
        check("progress gallery renders",
              wait_for(page, "#progress-gallery .pg-card")
              and page.locator("#progress-gallery .pg-card").count() == 12,
              f"cards={page.locator('#progress-gallery .pg-card').count()}")
        check("progress gallery shows every treatment",
              page.locator("#progress-gallery .pg-sample .pg-visual").count() == 36,
              f"visuals={page.locator('#progress-gallery .pg-sample .pg-visual').count()}")
        check("progress live preview renders",
              page.locator("#progress-preview-body tr").count() > 0,
              f"rows={page.locator('#progress-preview-body tr').count()}")
        check("progress gallery no horizontal overflow", no_horizontal_overflow(page))
        page.screenshot(path=str(out_dir / "04_progress_gallery.png"), full_page=True)
        page.select_option("#progress-method-select", "ring")
        check("progress method switches the live preview",
              wait_for(page, "#progress-preview-body .pg-visual-ring"))
        page.locator('.pg-card[data-method="heat"] .pg-use').click()
        check("progress gallery card switches the method",
              wait_for(page, "#progress-preview-body .pg-visual-heat")
              and page.locator("#progress-method-select").input_value() == "heat")
        page.wait_for_timeout(400)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(250)
        check("progress gallery mobile fits",
              no_horizontal_overflow(page)
              and page.locator("#progress-preview-body .pg-visual").first.is_visible())
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(250)

        # --------------------------------------------------- role switcher
        print("Role switcher")
        open_menu(page, "My results")
        check("picker populates",
              wait_for(page, "#entity-select option"), "no options rendered")
        check("picker has many advisors as analyst",
              page.locator("#entity-select option").count() > 100,
              f"count={page.locator('#entity-select option').count()}")
        check("tester selector present",
              page.locator("#user-select option").count() >= 10,
              f"count={page.locator('#user-select option').count()}")

        # switch to an advisor user -> picker must lock to a single option
        switch_persona(page, "ADV_P0001", "Advisor")
        page.wait_for_function(
            "document.querySelectorAll('#entity-select option').length === 1",
            timeout=15000)
        badge = page.text_content("#user-badge") or ""
        check("badge shows the advisor role", "Advisor" in badge, badge)
        opts = page.locator("#entity-select option").count()
        check("advisor picker locked to one option", opts == 1, f"count={opts}")
        check("advisor picker disabled", page.is_disabled("#entity-select"))
        page.screenshot(path=str(out_dir / "04_role_advisor.png"))

        # switch to a branch manager -> picker lists only their branch
        switch_persona(page, "BM_DUB01", "Branch manager")
        page.wait_for_function(
            "document.querySelectorAll('#entity-select option').length > 0"
            " && document.querySelectorAll('#entity-select option').length <= 10",
            timeout=15000)
        badge = page.text_content("#user-badge") or ""
        check("badge shows the manager role", "Branch manager" in badge, badge)
        opts = page.locator("#entity-select option").count()
        check("manager picker has only his branch advisors", 1 <= opts <= 10,
              f"count={opts}")
        page.screenshot(path=str(out_dir / "05_role_manager.png"))

        # report page is masked + subtitle carries the scope note
        open_menu(page, "Loans")
        # Wait for the scoped report itself, not a fixed delay: the analytic
        # table is rendered after the API response and can arrive later.
        page.wait_for_function(
            "() => document.querySelectorAll("
            "'#analytic-table tbody tr td:first-child').length > 0",
            timeout=15000,
        )
        check("report URL keeps context", "page=loans" in page.url)
        subtitle = page.text_content("#page-subtitle") or ""
        check("report subtitle notes the scope",
              "scoped to your Branch manager" in subtitle, subtitle)
        codes = page.eval_on_selector_all(
            "#analytic-table tbody tr td:first-child",
            "els => els.map(e => e.textContent)")
        check("analyst table shows only his branch",
              codes and set(codes) <= {"DUB01"}, str(sorted(set(codes))[:5]))
        page.screenshot(path=str(out_dir / "06_report_scoped.png"))

        # back to the analyst
        switch_persona(page, "NET01", "Network analyst")
        badge = page.text_content("#user-badge") or ""
        check("badge back to analyst", "Network analyst" in badge, badge)

        # ------------------------------------- optional default expansion
        print("Region-scoped default expansion")
        switch_persona(page, "AM_RWES", "Area manager")
        open_menu(page, "Hierarchy drill")
        check("region head sees the auto-expand control",
              wait_for(page, "#drill-auto-wrap:not([hidden])"))
        branch_rows = page.locator("#dgrid tbody tr[data-key^='branch:']")
        check("region head hierarchy starts expanded",
              wait_for(page, "#dgrid tbody tr[data-key^='branch:']")
              and branch_rows.count() > 0,
              f"branches={branch_rows.count()}")
        check("auto-expand is on by default",
              page.locator("#drill-auto-expand").is_checked())
        page.locator("#drill-auto-expand").uncheck()
        page.reload(wait_until="domcontentloaded")
        wait_for(page, "#dgrid table")
        page.wait_for_timeout(400)
        check("auto-expand opt-out survives reload",
              not page.locator("#drill-auto-expand").is_checked()
              and page.locator("#dgrid tbody tr[data-key^='branch:']").count() == 0)
        page.locator("#drill-auto-expand").check()
        check("auto-expand can be turned back on",
              wait_for(page, "#dgrid tbody tr[data-key^='branch:']")
              and page.locator("#dgrid tbody tr[data-key^='branch:']").count() > 0)
        page.screenshot(path=str(out_dir / "04b_auto_expand.png"))
        # The region-rooted product matrix uses the same policy and toolbar.
        open_menu(page, "Product × hierarchy")
        check("matrix region head sees the auto-expand control",
              wait_for(page, "#product-matrix-auto-wrap:not([hidden])"))
        expanded = wait_for(
            page, "#product-matrix-grid tbody tr[data-key^='branch:']")
        matrix_branches = page.locator(
            "#product-matrix-grid tbody tr[data-key^='branch:']").count()
        check("matrix starts with the region expanded",
              expanded and matrix_branches > 0, f"branches={matrix_branches}")
        page.screenshot(path=str(out_dir / "04c_matrix_auto_expand.png"))
        switch_persona(page, "NET01", "Network analyst")

        # Narrow layouts: navigation, KPI values and pickers must fit.
        print("Responsive layouts")
        for width in (768, 390):
            page.set_viewport_size({"width": width, "height": 844})
            page.goto(args.base, wait_until="networkidle")
            expect(page.locator("#kpis .kpi").first).to_be_visible()
            check(f"{width}px: overview fits", no_horizontal_overflow(page))
            check(f"{width}px: KPI values fit their cards", page.evaluate("""() =>
                [...document.querySelectorAll('#kpis .kpi-value')].every(el =>
                    el.scrollWidth <= el.clientWidth + 1)
            """))
            check(f"{width}px: menu starts collapsed", page.is_hidden("#menu"))
            page.click("#menu-toggle")
            check(f"{width}px: menu opens", page.is_visible("#menu"))
            open_menu(page, "Advisor performance")
            expect(page.locator(".profile-name")).to_be_visible()
            check(f"{width}px: menu closes after navigation", page.is_hidden("#menu"))
            check(f"{width}px: advisor page fits", no_horizontal_overflow(page))
            page.click("#menu-toggle")
            open_menu(page, "Daily brief")
            expect(page.locator(".brief-kpis .kpi").first).to_be_visible()
            check(f"{width}px: brief fits", no_horizontal_overflow(page))
            check(f"{width}px: report controls stay hidden",
                  page.is_hidden("#preset-label") and page.is_hidden("#btn-charts-pdf"))
            page.screenshot(path=str(out_dir / f"07_brief_{width}.png"))
            page.click("#menu-toggle")
            open_menu(page, "Sales ledger")
            expect(page.locator(".ledger-table tbody tr").first).to_be_visible()
            check(f"{width}px: ledger fits", no_horizontal_overflow(page))
            page.screenshot(path=str(out_dir / f"08_ledger_{width}.png"))

        # ------------------------------------------ backend-owned parent rows
        print("Backend-owned aggregation")
        page.set_viewport_size({"width": 1440, "height": 900})
        sentinel = 987654321.0

        def inflate_group_payload(route) -> None:
            response = route.fetch()
            payload = response.json()
            if payload.get("level") == "group" and payload.get("rows"):
                payload["rows"][0]["cells"]["amount"] = sentinel
                payload["rows"][0]["cells"]["deals"] = 1
                payload["total"]["cells"]["amount"] = sentinel
            route.fulfill(response=response, json=payload)

        page.route("**/api/product-drill?*", inflate_group_payload)
        page.goto(args.base + "/?page=product_drill&from=2025-09&to=2026-08"
                  "&as_of=2026-08-15&attribution=historical",
                  wait_until="networkidle")
        page.wait_for_selector("#product-drill-grid table", timeout=30000)
        page.locator('.density-option[data-density="compact"]').click()
        page.wait_for_selector("#product-drill-grid table:not(.is-flat)",
                               timeout=15000)
        group_row = page.locator(
            '#product-drill-grid tbody tr[data-key^="group:"]').first
        group_amount = group_row.locator('td[data-col="amount"]').inner_text()
        total_amount = page.locator(
            '#product-drill-grid tr.drill-total td[data-col="amount"]'
        ).inner_text()
        check("group row displays backend value", "987" in group_amount,
              group_amount)
        check("total row displays backend value", "987" in total_amount,
              total_amount)

        group_row.locator(".drill-chevron").click()
        page.wait_for_selector(
            '#product-drill-grid tbody tr[data-key^="subgroup:"]',
            timeout=15000)
        page.wait_for_timeout(300)
        parent_after = page.locator(
            '#product-drill-grid tbody tr[data-key^="group:"]'
        ).first.locator('td[data-col="amount"]').inner_text()
        total_after = page.locator(
            '#product-drill-grid tr.drill-total td[data-col="amount"]'
        ).inner_text()
        child_amounts = page.locator(
            '#product-drill-grid tbody tr[data-key^="subgroup:"] '
            'td[data-col="amount"]').all_inner_texts()
        check("expanding children does not rewrite the parent",
              parent_after == group_amount, parent_after)
        check("expanding children does not rewrite the total",
              total_after == total_amount, total_after)
        check("expanded children keep their own values",
              bool(child_amounts) and all("987" not in value
                                          for value in child_amounts),
              str(child_amounts[:3]))
        page.screenshot(path=str(out_dir / "09_backend_owned_rows.png"))
        page.unroute("**/api/product-drill?*")

        # -------------------------------------------- shared Flat mechanics
        print("Shared Flat grid mechanics")
        page.locator('.density-option[data-density="flat"]').click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector(
                '#product-drill-grid table.is-flat');
              return t && t.tBodies[0].rows.length > 1
                && t.querySelectorAll('thead .flat-col-filter').length > 0;
            }""",
            timeout=20000,
        )
        tools = page.evaluate(
            """() => {
              const t = document.querySelector('#product-drill-grid table.is-flat');
              const cols = t.querySelectorAll(
                'thead .dgrid-col-row th').length - 1;
              return {
                cols,
                handles: t.querySelectorAll('.flat-col-drag').length,
                filters: t.querySelectorAll('.flat-col-filter').length,
                badges: t.querySelectorAll('.flat-col-type').length,
              };
            }"""
        )
        check("flat header exposes reorder and filter tools",
              tools["handles"] == tools["cols"]
              and tools["filters"] == tools["cols"]
              and tools["badges"] == tools["cols"], str(tools))
        page.locator("#product-drill-grid table.is-flat tbody tr").nth(1) \
            .locator("td").nth(1).click()
        page.keyboard.press("Control+ArrowRight")
        edge = page.evaluate(
            """() => {
              const t = document.querySelector('#product-drill-grid table.is-flat');
              const active = t.querySelector('tbody td.is-active');
              const cols = t.querySelectorAll('thead .dgrid-col-row th').length - 1;
              return {
                col: active ? Number(active.dataset.pvCol ?? active.cellIndex) : null,
                last: cols - 1,
              };
            }"""
        )
        check("Ctrl+Arrow jumps to the edge in every Flat sheet",
              edge["col"] is not None and edge["col"] == edge["last"], str(edge))
        page.screenshot(path=str(out_dir / "10_flat_shared.png"))

        # ------------------------------------------ browser-only custom columns
        print("Custom columns")
        page.locator("#product-drill-add-column").click()
        page.wait_for_selector("#product-drill-column-form:not([hidden])",
                               timeout=10000)
        page.fill("#product-drill-dcf-label", "Booked per deal")
        page.fill("#product-drill-dcf-formula", "[Booked] / [Deals] * 100")
        page.select_option("#product-drill-dcf-fmt", "pct")
        page.select_option("#product-drill-dcf-decimals", "0")
        page.locator("#product-drill-dcf-submit").click()
        page.wait_for_function(
            """() => {
              const th = document.querySelector(
                '#product-drill-grid table.is-flat thead th[data-col^="custom_"]');
              return th && th.textContent.includes('Booked per deal');
            }""",
            timeout=10000,
        )
        custom = page.evaluate(
            """() => {
              const th = document.querySelector(
                '#product-drill-grid table.is-flat thead th[data-col^="custom_"]');
              const key = th.dataset.col;
              const cell = document.querySelector(
                '#product-drill-grid table.is-flat tbody td[data-col="' + key + '"]');
              return {
                key,
                text: cell?.textContent || '',
                tools: th.querySelectorAll('.flat-col-filter, .flat-col-drag').length,
                remove: Boolean(th.querySelector('.drill-col-remove')),
                labels: [...document.querySelectorAll(
                  '#product-drill-grid table.is-flat thead .dgrid-group-row th')]
                  .map((cell) => cell.textContent),
              };
            }"""
        )
        check("custom column renders in the Flat sheet",
              custom["text"].strip() not in ("", "—")
              and "%" in custom["text"], str(custom))
        check("custom column keeps the Flat header tools",
              custom["tools"] == 2 and custom["remove"]
              and any("Custom" in label for label in custom["labels"]),
              str(custom))
        page.locator("#product-drill-grid table.is-flat thead "
                     "th[data-col^='custom_'] .drill-col-remove").click()
        page.wait_for_function(
            """() => !document.querySelector(
              '#product-drill-grid table.is-flat thead th[data-col^="custom_"]')""",
            timeout=10000,
        )
        check("removing a custom column repaints the sheet", True)
        page.screenshot(path=str(out_dir / "11b_custom_column.png"))

        # Flat can also be read one record at a time in a newspaper panel.
        page.locator("#product-drill-panel").click()
        page.wait_for_selector("#product-drill-grid .flat-panel", timeout=10000)
        panel = page.evaluate(
            """() => ({
              fields: document.querySelectorAll(
                '#product-drill-grid .flat-panel-field').length,
              columns: productDrillView.root.columns.length,
              pos: document.querySelector(
                '#product-drill-grid .flat-panel-pos').textContent,
            })"""
        )
        check("Flat panel lays out a row in newspaper columns",
              panel["fields"] == panel["columns"]
              and int(panel["pos"].split("/")[-1].strip()) > 1, str(panel))
        page.locator('#product-drill-grid [data-nav="next"]').click()
        page.wait_for_timeout(80)
        panel_pos = page.locator(
            "#product-drill-grid .flat-panel-pos").inner_text()
        check("Flat panel navigates forward", panel_pos.startswith("2 /"),
              panel_pos)
        page.screenshot(path=str(out_dir / "12_flat_panel.png"))
        page.locator("#product-drill-panel").click()
        page.wait_for_selector(
            "#product-drill-grid table.is-flat", timeout=10000)

        # ------------------------------------------ durable Flat layouts
        print("Flat layout preferences")
        product_url = page.url

        def clean_layouts() -> None:
            page.evaluate(
                """async () => {
                  await fetch('/api/preferences/flat/default?report=product_drill',
                    {method: 'DELETE'});
                  await fetch('/api/preferences/flat?report=product_drill'
                    + '&name=Visual%20Flat%20Layout', {method: 'DELETE'});
                  await fetch('/api/preferences/flat/reset?report=product_drill',
                    {method: 'POST'});
                }"""
            )

        clean_layouts()
        page.goto(product_url, wait_until="domcontentloaded")
        page.locator('.density-option[data-density="flat"]').click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector(
                '#product-drill-grid table.is-flat');
              return t && t.querySelectorAll('thead .flat-col-filter').length
                && document.querySelector('.flat-prefs')?.hidden === false;
            }""",
            timeout=25000,
        )
        page.wait_for_timeout(500)
        original_order = page.evaluate(
            """() => [...document.querySelectorAll(
              '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
              .map((th) => th.dataset.col).filter(Boolean)"""
        )
        check("Flat layout picker is visible",
              page.locator(".flat-prefs-select").is_visible())
        check("Flat freeze checkbox is on by default",
              page.locator(".flat-prefs-freeze input").is_checked())
        page.locator(".flat-prefs-freeze input").uncheck()
        page.wait_for_function(
            """() => document.querySelector(
              '#product-drill-grid table.is-flat.is-unfrozen')""",
            timeout=10000,
        )
        released = page.evaluate(
            """() => ({
              unfrozen: document.querySelector(
                '#product-drill-grid table.is-flat')
                .classList.contains('is-unfrozen'),
              draggable: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat .flat-col-drag')]
                .every((button) => button.draggable),
              position: getComputedStyle(document.querySelector(
                '#product-drill-grid table.is-flat tbody td')).position,
            })"""
        )
        check("unfreezing releases the first columns",
              released["unfrozen"] and released["draggable"]
              and released["position"] == "static", str(released))

        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="name"] '
            '.flat-col-filter').click()
        page.locator(
            ".flat-filter-list .flat-filter-link",
            has_text="Custom filter").click()
        page.wait_for_selector(".flat-filter-custom .flat-filter-op",
                               timeout=10000)
        check("Custom filter offers an operator menu",
              page.locator(".flat-filter-custom .flat-filter-op option").count()
              >= 8)
        page.fill(".flat-filter-custom input[aria-label^='Filter value']",
                  "loan")
        page.locator(".flat-filter-pop .btn.primary").click()
        page.wait_for_function(
            """() => document.querySelectorAll(
              '#product-drill-grid table.is-flat .flat-col-filter.is-active')
              .length === 1""",
            timeout=10000,
        )
        # Excel-style AutoFilter: the funnel opens the checkbox list directly.
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-filter').click()
        page.wait_for_selector(".flat-filter-list .flat-filter-values", timeout=10000)
        list_state = page.evaluate(
            """() => ({
              values: document.querySelectorAll(
                '.flat-filter-list .flat-filter-value').length,
              search: Boolean(document.querySelector(
                '.flat-filter-list .flat-filter-search')),
              selectAll: [...document.querySelectorAll(
                '.flat-filter-list .flat-filter-link')]
                .some((el) => el.textContent === 'Select all'),
              clear: [...document.querySelectorAll(
                '.flat-filter-list .flat-filter-link')]
                .some((el) => el.textContent === 'Clear filter'),
              note: document.querySelector('.flat-filter-note')?.textContent,
            })"""
        )
        check("Flat filter opens an Excel-style value list",
              list_state["values"] > 2 and list_state["search"]
              and list_state["selectAll"] and list_state["clear"],
              str(list_state))
        # Regression: the unscoped `.flat-filter-pop input` rule stretched each
        # checkbox to 100% width and 22px high, producing giant ticks.
        box = page.locator(
            ".flat-filter-list .flat-filter-value:not(.is-all) input").first
        box_size = box.bounding_box()
        check("value list checkboxes stay compact",
              box_size is not None
              and box_size["width"] <= 16 and box_size["height"] <= 16,
              str(box_size))
        check("value list shows per-value counts",
              page.locator(".flat-filter-list .flat-filter-count").count() > 2)
        page.screenshot(path=str(out_dir / "14_flat_value_filter.png"))
        # Uncheck one value and apply: the filter becomes active and narrows
        # the rows, then Clear filter restores the full list.
        page.locator(
            ".flat-filter-list .flat-filter-value:not(.is-all) input").first.uncheck()
        page.locator(".flat-filter-list .btn.primary").click()
        page.wait_for_function(
            """() => document.querySelectorAll(
              '#product-drill-grid table.is-flat .flat-col-filter.is-active')
              .length === 2""",
            timeout=10000,
        )
        check("value list applies a real set filter",
              page.locator(
                  '#product-drill-grid table.is-flat .flat-col-filter.is-active'
              ).count() == 2)
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-filter').click()
        page.locator(
            ".flat-filter-list .flat-filter-link", has_text="Clear filter").click()
        page.wait_for_function(
            """() => document.querySelectorAll(
              '#product-drill-grid table.is-flat .flat-col-filter.is-active')
              .length === 1""",
            timeout=10000,
        )
        check("Clear filter restores every value",
              page.locator(
                  '#product-drill-grid table.is-flat .flat-col-filter.is-active'
              ).count() == 1)
        # The styled download must carry the current Flat layout, not just the
        # period: the href is rebuilt when order/filters/sort change.
        export_href = page.locator("#custom-page .export-main").get_attribute(
            "href") or ""
        check("Flat export href carries the active layout",
              "flat=" in export_href and "layout=report" in export_href,
              export_href[:160])

        # ... and the workbook must contain exactly the rows the sheet shows.
        # A value list stores the rendered label ("12 345"), so this is the
        # only way to catch a filter that the export twin parses differently.
        screen_rows = page.evaluate(
            """() => pvFlatFilteredRows(
              pvActiveView,
              pvFlatLeafRows(pvActiveView, false)).length"""
        )
        response = page.context.request.get(
            args.base + export_href if export_href.startswith("/")
            else export_href)
        workbook_rows = -1
        if response.ok:
            from xlspy import ExcelReader

            probe = out_dir / "flat_export_check.xlsb"
            probe.write_bytes(response.body())
            try:
                with ExcelReader(str(probe)) as reader:
                    workbook_rows = len(reader.read_all(
                        reader.get_sheet_names()[0])) - 3
            finally:
                probe.unlink(missing_ok=True)
        check("Flat download matches the filtered sheet",
              workbook_rows == screen_rows,
              f"screen={screen_rows} workbook={workbook_rows} "
              f"status={response.status}")

        # Active filters are visible as chips above the sheet, not only as a
        # tinted funnel.
        chips = page.evaluate(
            """() => ({
              labels: [...document.querySelectorAll(
                '.drill-report .flat-chip')].map((chip) => chip.textContent),
              clearAll: Boolean(document.querySelector(
                '.drill-report .flat-chip-clear')),
            })"""
        )
        check("active Flat filters appear as chips",
              any("name" in label.lower() for label in chips["labels"])
              and chips["clearAll"], str(chips))

        # Excel-style column menu: sort, filter, hide, freeze any prefix,
        # autofit. Opened from the ⋮ button in the header.
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-menu-btn').click()
        page.wait_for_selector(".flat-col-menu", timeout=10000)
        menu_items = page.locator(".flat-col-menu .flat-menu-item").all_inner_texts()
        check("Flat column menu exposes Excel actions",
              {"Sort ascending", "Sort descending", "Add to current sort",
               "Filter…", "Hide column", "Freeze up to this column",
               "Autofit width", "Reset width"} <= set(menu_items),
              str(menu_items))

        # Freeze an arbitrary prefix: offsets follow the rendered widths.
        page.locator(
            ".flat-col-menu button", has_text="Freeze up to this column").click()
        page.wait_for_timeout(300)
        freeze_state = page.evaluate(
            """() => ({
              count: pvActiveView.flatFreezeCount,
              cells: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat tbody tr[data-row="0"] '
                + 'td.flat-frozen')].map((td) => ({
                  col: td.dataset.col,
                  left: parseInt(td.style.left, 10),
                })),
            })"""
        )
        offsets = [cell["left"] for cell in freeze_state["cells"]]
        check("Flat freezes any leading column prefix",
              freeze_state["count"] == 4 and len(offsets) == 4
              and offsets == sorted(offsets) and len(set(offsets)) == 4,
              str(freeze_state))
        # Restore the two-column default through the legacy checkbox so later
        # checks still see a familiar sheet, then return to the state the
        # earlier freeze test established (unchecked means released).
        page.locator(".flat-prefs-freeze input").uncheck()
        page.wait_for_timeout(200)
        page.locator(".flat-prefs-freeze input").check()
        page.wait_for_timeout(200)
        page.locator(".flat-prefs-freeze input").uncheck()
        page.wait_for_timeout(200)

        # Hide and restore a column; the chip bar must offer the way back.
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-menu-btn').click()
        page.wait_for_selector(".flat-col-menu", timeout=10000)
        page.locator(".flat-col-menu button", has_text="Hide column").click()
        page.wait_for_timeout(300)
        hidden_state = page.evaluate(
            """() => ({
              visible: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
                .map((th) => th.dataset.col).filter(Boolean),
              chip: [...document.querySelectorAll('.flat-chip.is-hidden')]
                .map((chip) => chip.textContent),
            })"""
        )
        check("Flat can hide a column and shows it as a chip",
              "deals" not in hidden_state["visible"]
              and any("Deals" in label for label in hidden_state["chip"]),
              str(hidden_state))
        page.locator(".flat-chip.is-hidden .flat-chip-remove").click()
        page.wait_for_timeout(300)
        check("hidden Flat column returns from its chip",
              page.locator(
                  '#product-drill-grid table.is-flat thead '
                  'th[data-col="deals"]').count() == 1)

        # Share menu groups the link and JSON exchange in one place.
        page.locator(".flat-prefs button", has_text="Share").click()
        page.wait_for_selector(".flat-prefs-menu:not([hidden])", timeout=5000)
        share_items = page.locator(".flat-prefs-menu .flat-menu-item").all_inner_texts()
        check("Flat layout share menu offers link and JSON",
              any("link" in item.lower() for item in share_items)
              and any("JSON" in item for item in share_items),
              str(share_items))
        page.keyboard.press("Escape")
        page.locator(".flat-prefs button", has_text="Share").click()
        page.keyboard.press("Escape")

        # Keyboard reorder: Alt+Arrow on the focused drag grip.
        handle = page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-drag')
        before_key = page.evaluate(
            """() => [...document.querySelectorAll(
              '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
              .map((th) => th.dataset.col).filter(Boolean)""")
        handle.focus()
        page.keyboard.press("Alt+ArrowRight")
        page.wait_for_timeout(200)
        after_key = page.evaluate(
            """() => [...document.querySelectorAll(
              '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
              .map((th) => th.dataset.col).filter(Boolean)""")
        check("Alt+Arrow reorders the focused Flat column",
              before_key != after_key
              and after_key.index("deals") == before_key.index("deals") + 1,
              str({"before": before_key, "after": after_key}))
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-drag').focus()
        page.keyboard.press("Alt+ArrowLeft")
        page.wait_for_timeout(200)

        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="deals"] '
            '.flat-col-drag').drag_to(
                page.locator(
                    '#product-drill-grid table.is-flat thead th[data-col="amount"]'))
        page.wait_for_timeout(300)
        page.locator(
            '#product-drill-grid table.is-flat thead th[data-col="name"]').click()
        page.wait_for_timeout(300)
        saved_order = page.evaluate(
            """() => [...document.querySelectorAll(
              '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
              .map((th) => th.dataset.col).filter(Boolean)"""
        )
        check("Flat work marks the active layout unsaved",
              page.locator(".flat-prefs-status").inner_text() == "unsaved",
              page.locator(".flat-prefs-status").inner_text())
        check("Flat column order changed before saving",
              saved_order != original_order and saved_order[:2] == ["code", "name"],
              str(saved_order))

        page.locator(".flat-prefs button", has_text="Save as").click()
        page.fill(".flat-prefs-name", "Visual Flat Layout")
        page.locator(".flat-prefs-form button[type=submit]").click()
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-select')?.value
              === 'Visual Flat Layout'""",
            timeout=10000,
        )
        check("named Flat layout is saved and active",
              page.locator(".flat-prefs-status").inner_text() == "saved")
        page.locator(".flat-prefs button", has_text="Set default").click()
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-status')?.textContent
              === 'default'""",
            timeout=10000,
        )
        check("a saved layout can become the report default",
              page.locator(".flat-prefs-status").inner_text() == "default")
        page.screenshot(path=str(out_dir / "11_flat_layouts.png"))

        # Default must always restore the untouched order, filters and sort.
        page.select_option(".flat-prefs-select", "Default")
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-select')?.value
              === 'Default'""",
            timeout=10000,
        )
        page.wait_for_timeout(500)
        default_state = page.evaluate(
            """() => ({
              order: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
                .map((th) => th.dataset.col).filter(Boolean),
              filters: document.querySelectorAll(
                '#product-drill-grid table.is-flat .flat-col-filter.is-active')
                .length,
              sort: pvActiveView.sort,
              freeze: document.querySelector('.flat-prefs-freeze input').checked,
            })"""
        )
        check("Default restores the original column order",
              default_state["order"] == original_order, str(default_state))
        check("Default clears Flat column filters",
              default_state["filters"] == 0, str(default_state))
        check("Default restores the report sort",
              default_state["sort"] == {"key": "amount", "dir": -1},
              str(default_state))
        check("Default restores frozen columns",
              default_state["freeze"] is True, str(default_state))

        # Switching back re-applies the saved layout without another reload.
        page.select_option(".flat-prefs-select", "Visual Flat Layout")
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-select')?.value
              === 'Visual Flat Layout'""",
            timeout=10000,
        )
        page.wait_for_timeout(500)
        restored = page.evaluate(
            """() => ({
              order: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
                .map((th) => th.dataset.col).filter(Boolean),
              filters: document.querySelectorAll(
                '#product-drill-grid table.is-flat .flat-col-filter.is-active')
                .length,
              sort: pvActiveView.sort,
              freeze: document.querySelector('.flat-prefs-freeze input').checked,
            })"""
        )
        check("saved layout re-applies order, filters and sort",
              restored["order"] == saved_order and restored["filters"] >= 1
              and restored["sort"] == {"key": "name", "dir": -1},
              str(restored))
        check("saved layout remembers the freeze checkbox",
              restored["freeze"] is False, str(restored))

        # Reload: the configured report default opens automatically.
        page.goto(product_url, wait_until="domcontentloaded")
        page.locator('.density-option[data-density="flat"]').click()
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-select')?.value
              === 'Visual Flat Layout'""",
            timeout=25000,
        )
        page.wait_for_timeout(500)
        reopened = page.evaluate(
            """() => ({
              status: document.querySelector('.flat-prefs-status').textContent,
              freeze: document.querySelector('.flat-prefs-freeze input').checked,
              filters: document.querySelectorAll(
                '#product-drill-grid table.is-flat .flat-col-filter.is-active')
                .length,
              order: [...document.querySelectorAll(
                '#product-drill-grid table.is-flat thead .dgrid-col-row th')]
                .map((th) => th.dataset.col).filter(Boolean),
            })"""
        )
        check("report default opens automatically after a reload",
              reopened["status"] == "default"
              and reopened["order"] == saved_order
              and reopened["filters"] >= 1
              and reopened["freeze"] is False, str(reopened))

        page.locator(".flat-prefs button", has_text="Default ★").click()
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-status')?.textContent
              === 'saved'""",
            timeout=10000,
        )
        check("clearing the report default keeps the layout active",
              page.locator(".flat-prefs-select").input_value()
              == "Visual Flat Layout")

        page.once("dialog", lambda dialog: dialog.accept())
        page.locator(".flat-prefs button", has_text="Delete").click()
        page.wait_for_function(
            """() => document.querySelector('.flat-prefs-select')?.value
              === 'Default'""",
            timeout=10000,
        )
        check("deleting the active layout falls back to Default",
              page.locator(".flat-prefs-select option").count() == 1)

        # Every Flat report mounts its own picker.
        for report_id in ("hierarchy_drill", "product_matrix", "product_nested"):
            page.goto(
                f"{args.base}/?page={report_id}&from=2025-09&to=2026-08"
                "&as_of=2026-08-15&attribution=historical",
                wait_until="domcontentloaded")
            page.locator('.density-option[data-density="flat"]').click()
            page.wait_for_function(
                """() => document.querySelector('.flat-prefs')?.hidden === false
                  && document.querySelector('.flat-prefs-select')""",
                timeout=25000,
            )
            check(f"{report_id} exposes the shared Flat layout picker",
                  page.locator(".flat-prefs-select").is_visible())
            check(f"{report_id} exposes the freeze checkbox",
                  page.locator(".flat-prefs-freeze input").is_checked())
            if report_id == "hierarchy_drill":
                page.locator(".flat-prefs-freeze input").uncheck()
                page.wait_for_function(
                    """() => document.querySelector(
                      'table.is-flat.is-unfrozen')""",
                    timeout=10000,
                )
                check("hierarchy drill releases frozen columns too",
                      page.locator("table.is-flat.is-unfrozen").count() == 1)
                page.locator(".flat-prefs-freeze input").check()
            check(f"{report_id} exposes one shared Export control",
                  page.locator("#custom-page .export-control").count() == 1)
            page.locator("#custom-page .export-toggle").click()
            labels = page.locator(
                "#custom-page .export-item-label").all_inner_texts()
            check(f"{report_id} offers XLSB and XLSB simple",
                  labels == ["XLSB", "XLSB simple"], str(labels))
            page.keyboard.press("Escape")

        # A 10k-row Flat sheet must keep the DOM windowed, not mount 10k rows.
        page.wait_for_function(
            "() => pvFlatState && pvFlatState.rows.length > 0", timeout=60000)
        page.evaluate(
            """() => {
              const state = pvFlatState;
              const base = state.rows;
              state.rows = Array.from({length: 10000}, (_, index) => ({
                ...base[index % base.length],
                code: `BENCH${index}`,
                name: `Benchmark product ${index}`,
              }));
              pvRenderFlatBody(true);
            }"""
        )
        page.wait_for_timeout(250)
        big = page.evaluate(
            """() => ({
              rows: pvFlatState.rows.length,
              mounted: pvFlatState.tbody.querySelectorAll('tr[data-row]').length,
            })"""
        )
        check("Flat keeps a 10k-row sheet windowed",
              big["rows"] == 10000 and big["mounted"] < 200, str(big))
        page.locator(
            '#product-nested-grid table.is-flat tbody tr[data-row="0"] '
            'td[data-pv-col="0"]').click()
        page.keyboard.press("Control+ArrowDown")
        page.wait_for_timeout(300)
        keyboard_last = page.evaluate(
            """() => {
              const active = document.querySelector(
                '#product-nested-grid table.is-flat tbody td.is-active');
              return active ? Number(active.parentElement.dataset.row) : null;
            }"""
        )
        check("Ctrl+ArrowDown reaches row 10k in Flat",
              keyboard_last == 9999, str(keyboard_last))
        page.evaluate(
            """() => {
              const host = document.querySelector('#product-nested-grid');
              host.scrollTop = host.scrollHeight;
            }"""
        )
        page.wait_for_timeout(250)
        last = page.evaluate(
            """() => {
              const rows = [...pvFlatState.tbody.querySelectorAll('tr[data-row]')];
              return Number(rows[rows.length - 1].dataset.row) + 1;
            }"""
        )
        check("Flat reaches the last of 10k rows", last == 10000, str(last))

        # The hierarchy sheet has its own virtualiser; keep it windowed too.
        page.goto(
            f"{args.base}/?page=hierarchy_drill&from=2025-09&to=2026-08"
            "&as_of=2026-08-15&attribution=historical",
            wait_until="domcontentloaded")
        page.locator('.density-option[data-density="flat"]').click()
        page.wait_for_function(
            "() => drillFlatState && drillDisplaySnapshot.length > 10",
            timeout=60000)
        page.evaluate(
            """() => {
              const base = drillDisplaySnapshot.filter((row) => !row.total);
              drillDisplaySnapshot = Array.from({length: 10000}, (_, index) => ({
                ...base[index % base.length],
                code: `HF${index}`,
                name: `Hierarchy ${index}`,
              }));
              drillFlatState.rowCount = 10000;
              renderDrillFlatBody(true);
            }"""
        )
        page.wait_for_timeout(250)
        hierarchy = page.evaluate(
            """() => ({
              rows: drillDisplaySnapshot.length,
              mounted: drillFlatState.tbody.querySelectorAll('tr[data-row]').length,
            })"""
        )
        check("hierarchy Flat keeps a 10k-row sheet windowed",
              hierarchy["rows"] == 10000 and hierarchy["mounted"] < 200,
              str(hierarchy))
        page.evaluate(
            """() => {
              const host = document.querySelector('#dgrid');
              host.scrollTop = host.scrollHeight;
            }"""
        )
        page.wait_for_timeout(250)
        hierarchy_last = page.evaluate(
            """() => {
              const rows = [...drillFlatState.tbody.querySelectorAll('tr[data-row]')];
              return Number(rows[rows.length - 1].dataset.row) + 1;
            }"""
        )
        check("hierarchy Flat reaches the last of 10k rows",
              hierarchy_last == 10000, str(hierarchy_last))

        browser.close()

    if FAILURES:
        print(f"\n{len(FAILURES)} visual check(s) FAILED:")
        for f in FAILURES:
            print(f"  - {f}")
        print(f"\nScreenshots saved to {out_dir}/")
        return 1
    print(f"\nAll visual checks passed. Screenshots saved to {out_dir}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
