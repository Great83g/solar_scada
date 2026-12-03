"""Exercise history selection and export with a fixed station clock and sample responses."""
import json
from pathlib import Path
from shutil import which
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import expect, sync_playwright


def check_history(browser):
    template = Path("dashboard/templates/dashboard/live.html").read_text(encoding="utf-8")
    html = template.replace("{% url 'dashboard:data' %}", "/data/").replace(
        "{% url 'dashboard:export_history' %}", "/export/"
    )
    page = browser.new_page(timezone_id="Pacific/Honolulu")
    today = "2026-12-03"
    requests = []

    def respond(route):
        url = urlsplit(route.request.url)
        if url.path == "/export/":
            route.fulfill(status=204)
        elif url.path == "/data/":
            params = dict(parse_qsl(url.query))
            requests.append(params)
            first, last = params.get("from", today), params.get("to", today)
            route.fulfill(json={
                "today": today, "date_from": first, "date_to": last,
                "interval_minutes": int(params["interval"]), "devices": [], "count": 0,
                "energy_hours": 0, "energy_expected_hours": 24, "history": [],
            })
        else:
            route.fulfill(body=html, content_type="text/html")

    page.route("http://scada.test/**", respond)
    page.goto("http://scada.test/")
    # Existing operators can have old dates saved by the previous version.
    page.evaluate("(prefs) => localStorage.setItem('jezsolar.history', prefs)", json.dumps({
        "from": "2026-12-02", "to": today, "followToday": False, "interval": 60,
    }))
    page.clock.install()
    page.reload()

    def selected(first, last=None):
        def display(date):
            return ".".join(reversed(date.split("-")))
        label = display(first) if last is None else f"{display(first)} — {display(last)}"
        expect(page.locator("#selected-dates")).to_have_text(label)
        expect(page.locator("#export")).to_be_enabled()

    selected(today)
    assert requests[-1] == {"interval": "60"}
    expect(page.locator("#from")).to_have_value(today)
    expect(page.locator("#to")).to_be_hidden()
    page.locator("#from").fill("2026-11-01")
    selected("2026-11-01")
    page.locator("#ten").click()
    today = "2026-12-04"
    with page.expect_response("**/data/**"):
        page.clock.fast_forward(30000)
    selected("2026-11-01")
    day_params = {"from": "2026-11-01", "to": "2026-11-01", "interval": "10"}
    assert requests[-1] == day_params
    with page.expect_request("**/export/**") as exported:
        page.locator("#export").click()
    assert dict(parse_qsl(urlsplit(exported.value.url).query)) == day_params

    page.locator("#range").click()
    page.locator("#to").fill("2026-11-30")
    selected("2026-11-01", "2026-11-30")
    page.locator("#day").click()
    selected("2026-11-01")
    for button, first in [("month", "2026-11-05"), ("two-months", "2026-10-05"),
                          ("three-months", "2026-09-05")]:
        page.locator("#" + button).click()
        selected(first, today)
    page.locator("#today").click()
    selected(today)
    today = "2026-12-05"
    page.clock.fast_forward(30000)
    selected(today)
    page.locator("#from").fill("2026-07-01")
    selected("2026-07-01")
    page.reload()
    selected(today)
    assert requests[-1] == {"interval": "10"}


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("google-chrome"))
        try:
            check_history(browser)
        finally:
            browser.close()
