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
        check("overview has decision insight area",
              wait_for(page, "#insights") and page.locator("#insights .insight").count() >= 1)
        check("overview has plan KPI",
              page.locator("#kpis .kpi-label").all_text_contents()
              and any("plan" in text.lower() for text in page.locator("#kpis .kpi-label").all_text_contents()))
        check("latest exact snapshot selected",
              page.locator("#select-as-of").input_value() == "2026-08-15",
              page.locator("#select-as-of").input_value())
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
        page.wait_for_timeout(700)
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
