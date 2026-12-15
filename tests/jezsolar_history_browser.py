"""Exercise history selection and export with a fixed station clock and sample responses."""
import json
import re
from types import SimpleNamespace
from shutil import which
from urllib.parse import parse_qsl, urlsplit

import django
from django.conf import settings
from django.test import RequestFactory
from django.urls import include, path, reverse
from playwright.sync_api import expect, sync_playwright


def check_hour_axis(page, last_slot):
    desktop = page.viewport_size
    chart = page.locator("#chart")
    times = chart.locator("text").filter(has_text=re.compile(r"^\d\d:00$"))
    expect(times).to_have_text([f"{hour:02d}:00" for hour in range(25)])
    chart.scroll_into_view_if_needed()
    for label, expected in [("10:00", "10:00"), ("11:00", "11:00"), ("24:00", last_slot)]:
        box = chart.get_by_text(label, exact=True).bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] - 10)
        expect(page.locator("#chart-tooltip")).to_contain_text(expected)

    page.set_viewport_size({"width": 360, "height": 760})
    logo = page.locator(".tgs-logo")
    expect(logo).to_be_visible()
    assert logo.bounding_box()["width"] < 120
    expect(times.first).to_have_text("00:00")
    expect(times.last).to_have_text("24:00")
    expect(times).not_to_have_count(25)
    boxes = [label.bounding_box() for label in times.all()]
    assert all(a["x"] + a["width"] < b["x"] for a, b in zip(boxes, boxes[1:]))
    page.set_viewport_size(desktop)
    expect(times).to_have_count(25)


def check_history(browser):
    from dashboard.live import overview

    request = RequestFactory().get("/")
    request.user = SimpleNamespace(is_authenticated=True)
    html = overview(request).content.decode("utf-8")
    data_path = reverse("dashboard:data")
    export_path = reverse("dashboard:export_history")
    page = browser.new_page(timezone_id="Pacific/Honolulu", viewport={"width": 1920, "height": 1080})
    today = "2026-12-03"
    requests = []
    server_date = {"Date": "Thu, 03 Dec 2026 08:10:01 GMT"}
    station_stamp = "03.12.2026 13:10:01"
    meteo_stamp = "2026-12-03T13:10:01+05:00"
    poll_failed = False

    def respond(route):
        url = urlsplit(route.request.url)
        if url.path == export_path:
            route.fulfill(status=204)
        elif url.path == reverse("dashboard:meteo_latest"):
            route.fulfill(headers=server_date, json={"channels": [{"register": 100, "value": 0, "observed": meteo_stamp}]})
        elif url.path == data_path:
            if poll_failed:
                route.fulfill(status=503, json={"error": "Обновление недоступно"})
                return
            params = dict(parse_qsl(url.query))
            requests.append(params)
            first, last = params.get("from", today), params.get("to", today)
            interval = int(params["interval"])
            history = [
                {"date": first, "time": f"{minute // 60:02d}:{minute % 60:02d}",
                 "count": 6, "kw": minute, "source": "archive"}
                for minute in range(0, 1440, interval)
            ]
            if last != first:
                history.append(dict(history[-1], date=last))
            route.fulfill(headers=server_date, json={
                "today": today, "date_from": first, "date_to": last,
                "interval_minutes": interval, "latest": station_stamp, "stale": False, "count": 5,
                "devices": [{"id": i, "last_response": station_stamp, "fresh": True, "kw": 0} for i in range(1, 6)],
                "co2": {"configured": True, "kg": "36.5", "calculated": 2, "measured": 3, "eligible": 2, "expected": 24},
                "energy_hours": 0, "energy_expected_hours": 24, "history": history,
            })
        elif url.path == "/":
            route.fulfill(body=html, content_type="text/html")
        else:
            route.fulfill(status=404)

    page.route("http://scada.test/**", respond)
    page.goto("http://scada.test/")
    logo = page.locator(".sidebar .brand img")
    expect(logo).to_have_attribute("alt", "TGS-SOLAR")
    assert logo.evaluate("async img => { await img.decode(); return img.naturalWidth >= 2 * img.clientWidth }")
    expect(page.locator(".sidebar")).not_to_contain_text("Academ-ai")
    expect(page.locator(".kpi.featured")).to_have_css("background-color", "rgb(231, 241, 253)")
    expect(page.locator("#chart path").first).to_have_css("stroke", "rgb(57, 113, 175)")
    expect(page.locator("#co2-amount")).to_have_text("36,5")
    expect(page.locator("#co2-coverage")).to_contain_text("2 из 24")
    expect(page.locator("#co2-coverage")).to_contain_text("часть часов до даты коэффициента")
    online = page.locator("#equipment .connection.good")
    expect(online).to_have_count(7)  # Five inverters, SmartLogger and Ammonit.
    expect(online.first).to_have_text("На связи")
    expect(online.first).to_have_css("font-weight", "700")
    expect(online.first).to_have_css("animation-name", "equipment-online-pulse")
    expect(page.locator('[data-unit="6"] .connection')).to_have_css("animation-name", "none")
    page.emulate_media(reduced_motion="reduce")
    expect(online.first).to_have_css("animation-name", "none")
    page.emulate_media(reduced_motion="no-preference")
    meteo_stamp = "2026-12-03T12:50:01+05:00"
    page.evaluate("refreshMeteoCard()")
    expect(page.locator("#ammonit-connection")).to_have_text("Нет свежих данных")
    expect(online).to_have_count(6)
    poll_failed = True
    page.evaluate("refresh()")
    expect(online).to_have_count(0)
    poll_failed = False
    page.evaluate("refresh()")
    expect(page.locator("#smartlogger-connection")).to_have_text("На связи")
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
    check_hour_axis(page, "23:00")
    page.locator("#ten").click()
    selected("2026-11-01")
    check_hour_axis(page, "23:50")
    today = "2026-12-04"
    with page.expect_response(lambda response: urlsplit(response.url).path == data_path):
        page.clock.fast_forward(30000)
    selected("2026-11-01")
    day_params = {"from": "2026-11-01", "to": "2026-11-01", "interval": "10"}
    assert requests[-1] == day_params
    with page.expect_request(lambda request: urlsplit(request.url).path == export_path) as exported:
        page.locator("#export").click()
    assert dict(parse_qsl(urlsplit(exported.value.url).query)) == day_params

    page.locator("#range").click()
    page.locator("#to").fill("2026-11-30")
    selected("2026-11-01", "2026-11-30")
    expect(page.locator("#chart").get_by_text("30.11.2026", exact=True)).to_be_visible()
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
    settings.configure(
        SECRET_KEY="test",
        ROOT_URLCONF=__name__,
        INSTALLED_APPS=["django.contrib.auth", "django.contrib.contenttypes", "dashboard", "operator_plan",
                        "jezsolar_alarms", "jezsolar_camera", "jezsolar_askue"],
        TEMPLATES=[{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}],
    )
    django.setup()
    urlpatterns = [path("", include("dashboard.urls"))]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("google-chrome"))
        try:
            check_history(browser)
        finally:
            browser.close()
