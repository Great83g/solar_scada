from pathlib import Path

from django.contrib import admin


def check_form_layout(html, main_selector, panel_selector, button_selector):
    from shutil import which
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright

    assets = Path(admin.__file__).parent / "static" / "admin"
    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/settings/":
            route.fulfill(body=html, content_type="text/html")
        elif path.startswith("/static/admin/") and (assets / path[14:]).is_file():
            route.fulfill(path=assets / path[14:])
        else:
            route.fulfill(status=404)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=which("google-chrome"))
        for width in (1920, 375):
            page = browser.new_page(viewport={"width": width, "height": 1000})
            page.route("http://scada.test/**", serve)
            page.goto("http://scada.test/settings/")
            form = page.locator(main_selector).bounding_box()
            panel = page.locator(panel_selector).bounding_box()
            button = page.locator(button_selector).bounding_box()
            assert panel["y"] >= form["y"] + form["height"] - 1
            assert 0 <= button["x"] and button["x"] + button["width"] <= width
            page.close()
        browser.close()
