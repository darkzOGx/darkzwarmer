"""Run the optional browser checks with python -m tools.dashboard_smoke."""

import argparse
import csv
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from dashboard.server import DashboardServer
from database import _SCHEMA

IMAGES = Path(__file__).resolve().parents[1] / "docs" / "images"


def check_page(page, base, root, screenshots):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("requestfailed", lambda req: errors.append(req.url))
    page.on(
        "response", lambda res: errors.append(res.url) if res.status >= 400 else None
    )
    page.set_default_timeout(5000)

    def save(name):
        if screenshots:
            page.mouse.move(0, 0)
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(250)
            IMAGES.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=IMAGES / f"{name}.png", animations="disabled")

    def navigate(key):
        page.locator(f'nav a[href="#{key}"]').click()
        expect(page.locator("nav [aria-current]")).to_have_attribute("href", "#" + key)

    def export():
        with page.expect_download() as event:
            page.locator('[data-action="export"]').click()
        return list(
            csv.DictReader(
                event.value.path().read_text(encoding="utf-8-sig").splitlines()
            )
        )

    page.goto(base)
    expect(page.locator("h1")).to_have_text("Overview")
    expect(page.locator("#plot svg")).to_be_visible()
    save("overview")
    daily = export()
    assert len(daily) == 14
    assert sum(int(row["Sent"]) for row in daily) == int(
        page.locator(".metric b").first.inner_text().replace(",", "")
    )
    page.locator("#plot").press("Home")
    expect(page.locator(".tooltip")).to_be_visible()
    page.locator("#plot").press("ArrowRight")
    expect(page.locator("#plot")).to_have_attribute("aria-valuenow", "2")
    page.get_by_label("Bar chart").click()
    expect(page.locator("#plot rect")).to_have_count(28)
    for days in (7, 30, 14):
        with page.expect_response(f"**/api/snapshot?days={days}&source=demo"):
            page.locator("#period").select_option(str(days))
        expect(page.locator("#plot rect")).to_have_count(2 * days)
        assert len(export()) == days
    page.get_by_label("Line chart").click()
    page.locator(".stages a").first.click()
    expect(page.locator("[data-filter=stage]")).to_have_value("Warming up")
    assert all(row["Status"] == "Warming up" for row in export())
    navigate("domains")
    page.get_by_text("brightline.test", exact=True).first.click()
    expect(page.locator("dialog")).to_be_visible()
    page.locator("dialog a").click()
    expect(page.locator("[data-filter=domain]")).to_have_value("brightline.test")
    page.reload()
    expect(page.locator("[data-filter=domain]")).to_have_value("brightline.test")
    assert len(export()) == 6
    page.locator(".skip").focus()
    page.keyboard.press("Enter")
    expect(page.locator("h1")).to_have_text("Inboxes")
    page.locator('[data-action="clear"]').click()
    page.locator('[data-action="sort"][data-id="sent"]').click()
    rows = export()
    assert len(rows) == 36 and int(rows[0]["Sent"]) >= int(rows[-1]["Sent"])
    page.get_by_label("Next page").click()
    expect(page.locator(".pagination span")).to_contain_text("13")
    page.keyboard.press("Control+k")
    page.locator("#query").fill("alex.rivera@arcfield")
    page.keyboard.press("Enter")
    expect(page.locator("dialog h2").first).to_have_text("alex.rivera@arcfield.test")
    page.keyboard.press("Escape")
    navigate("activity")
    assert len(export()) == 200
    page.locator("[data-filter=kind]").select_option("send")
    sent = export()
    assert sent and all(row["Event"] == "send" for row in sent)
    page.locator("#filter").fill("missing.test")
    expect(page.get_by_text("No results")).to_be_visible()
    navigate("plan")
    page.locator('[data-action="theme"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("#plot rect")).to_have_count(28)
    page.set_viewport_size({"width": 1360, "height": 964})
    save("plan")
    page.locator('[data-action="theme"]').click()
    navigate("overview")
    page.set_viewport_size({"width": 412, "height": 874})
    save("mobile")
    page.locator("#toolbar [data-action=menu]").click()
    navigate("inboxes")
    page.locator("#sort").select_option("day")
    page.locator("[data-filter=domain]").select_option("brightline.test")
    page.set_viewport_size({"width": 412, "height": 853})
    save("inboxes")
    page.locator(".row-link").first.click()
    expect(page.locator("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    for width in (320, 390, 768, 900, 1280):
        page.set_viewport_size({"width": width, "height": 860})
        for key in ("overview", "domains", "inboxes", "activity", "plan", "checks"):
            page.evaluate("key => location.hash = key", key)
            expect(page.locator("nav [aria-current]")).to_have_attribute(
                "href", "#" + key
            )
            overflow = page.evaluate("""() => [...document.querySelectorAll('body,.overflow,.metric,main')]
                .filter(e => e.scrollWidth > e.clientWidth+1).map(e => e.className || e.tagName)""")
            assert not overflow, (width, key, overflow)

    # Only switch to the temporary workspace after all image captures.
    page.locator("#workspace button").click()
    page.locator('[data-id="local"]').click()
    expect(page.get_by_text("Local configuration")).to_be_visible()
    navigate("overview")
    expect(page.get_by_text("No inboxes yet")).to_be_visible()
    assert not (root / "warmup.db").exists()
    db = sqlite3.connect(root / "warmup.db")
    try:
        db.executescript(_SCHEMA)
        db.execute(
            "INSERT INTO inboxes VALUES(1,'alex@a.test','a.test','Alex','A',datetime('now'))"
        )
        db.commit()
    finally:
        db.close()
    page.get_by_label("Refresh data").click()
    expect(page.locator(".notice")).to_contain_text("1 inbox")
    expect(page.get_by_text("No messages in this period")).to_be_visible()
    page.get_by_text("Steady", exact=False).first.click()
    expect(page.locator("[data-filter=stage]")).to_have_value("Steady")
    expect(page.get_by_text("No results")).to_be_visible()
    assert not errors, json.dumps(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--screenshots", action="store_true", help="refresh the public demo images"
    )
    args = parser.parse_args()
    with (
        TemporaryDirectory() as temp,
        DashboardServer(Path(temp), 0) as server,
        sync_playwright() as pw,
    ):
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(
                    viewport={"width": 1440, "height": 1130}, locale="en-US"
                )
                check_page(
                    page,
                    f"http://127.0.0.1:{server.server_port}/",
                    Path(temp),
                    args.screenshots,
                )
            finally:
                browser.close()
        finally:
            server.shutdown()
            thread.join()
    print("Dashboard browser checks passed.")


if __name__ == "__main__":
    main()
