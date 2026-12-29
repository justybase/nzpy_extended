"""Check the standalone MIS in Playwright. Pass a deployed URL to test Pages."""

import argparse
import csv
from itertools import product
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


def check_overview(page: Page) -> None:
    for period, region in product(("aug", "jul", "jun"), ("all", "north", "south", "west")):
        page.select_option("#period", period)
        page.select_option("#region", region)
        totals = []
        for channel in ("all", "branch", "digital"):
            page.select_option("#channel", channel)
            cards = page.locator("#kpis .kpi-value").all_inner_texts()
            assert len(cards) == 5 and cards[0] == page.inner_text(".donut-center strong")
            assert cards[0] in page.inner_text("#trendSub") and cards[1] in page.inner_text("#trendSub")
            assert cards[2] == page.inner_text("#branchTableOverview tfoot td:nth-child(6)")
            assert abs(sum(float(x[:-1]) for x in page.locator(".mix-item b").all_inner_texts()) - 100) < .21
            totals.append((float(cards[0][4:-1]), int(cards[2].replace(",", ""))))
        all_sales, branch, digital = totals
        assert abs(all_sales[0] - branch[0] - digital[0]) < .16
        assert all_sales[1] == branch[1] + digital[1]

    page.click("#resetFilters")
    page.locator(".month-hit").nth(6).focus()
    july = page.inner_text("#trendSub")
    page.select_option("#period", "jul")
    assert page.inner_text("#trendSub") == july
    page.click("#resetFilters")
    page.click("#branchChipOverview")
    with page.expect_download() as download:
        page.click("#exportBtn")
    with download.value.path().open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert len(rows) == 10 and rows[1][0] == "Riverside"
    for column in (3, 4, 6):
        assert abs(sum(float(row[column]) for row in rows[1:-1]) - float(rows[-1][column])) < .005
    page.click("#resetFilters")


def check_views(page: Page) -> None:
    for width in (1440, 1024, 768, 390):
        page.set_viewport_size({"width": width, "height": 900})
        for view in ("pipeline", "branches", "results", "brief", "overview"):
            if page.is_visible("#menuToggle"):
                page.click("#menuToggle")
            page.click(f'#menu [data-view="{view}"]')
            assert page.is_visible(f"#view-{view}")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, view)
            assert "NaN" not in page.inner_text("main")
            if view == "results":
                page.select_option("#advisorSelect", "kelly")
            if view == "brief":
                assert "Niamh Kelly" in page.inner_text("#briefPaper")
                page.emulate_media(media="print")
                assert not page.is_visible("#sidebar")
                page.emulate_media(media="screen")
        page.click("#themeToggle")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    local = Path(__file__).resolve().parents[1] / "pages" / "index.html"
    parser.add_argument("url", nargs="?", default=local.as_uri())
    parser.add_argument("--channel", help="Installed Chromium browser, e.g. msedge")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel)
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        response = page.goto(args.url, timeout=30000)
        assert response is None or response.ok
        check_overview(page)
        check_views(page)
        assert not errors, errors
        print(f"PASS {args.url} (36 filter combinations, CSV, 5 views, 4 widths)")
        browser.close()


if __name__ == "__main__":
    main()
