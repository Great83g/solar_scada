"""Exercise the public mobile entry points, registered worker, station pages and offline navigation."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
from shutil import which
import sys
import tempfile
import unittest

from PIL import Image
from django.conf import settings

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "deploy/jezsolar/public-web"
sys.path.insert(0, str(PUBLIC))
TEMP = tempfile.TemporaryDirectory()
db = {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
if os.getenv("PGHOST"):
    db = {"ENGINE": "django.db.backends.postgresql", "NAME": "solar_scada", "HOST": os.environ["PGHOST"],
          "USER": os.environ["PGUSER"], "PASSWORD": os.environ["PGPASSWORD"]}
settings.configure(SECRET_KEY="local-test-only", ROOT_URLCONF="webapp.urls", TIME_ZONE="Asia/Almaty", USE_TZ=True,
    DATABASES={"default": db}, MIGRATION_MODULES={} if os.getenv("PGHOST") else {"dashboard": None},
    DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
    STATIC_URL="/static/", MEDIA_URL="/media/",
    ALLOWED_HOSTS=["testserver", "localhost"], OTP_FILE=TEMP.name + "/devices.sqlite3",
    INSTALLED_APPS=["django.contrib.auth", "django.contrib.sessions", "django.contrib.contenttypes", "dashboard",
                    "operator_plan", "jezsolar_camera", "jezsolar_alarms", "jezsolar_askue"],
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
                "django.contrib.auth.middleware.AuthenticationMiddleware", "webapp.views.PublicGate"],
    TEMPLATES=[{"BACKEND":"django.template.backends.django.DjangoTemplates", "APP_DIRS":True,
                "DIRS":[PUBLIC/"webapp/templates"], "OPTIONS":{"context_processors":["django.template.context_processors.request"]}}])
import django
django.setup()
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import LiveServerTestCase, TestCase
from webapp import otp


class PublicMobile(TestCase):
    def test_public_shell_and_private_data(self):
        for url in ("/", "/data/", "/camera/current/", "/forecast/", "/alarms/", "/history.xlsx",
                    "/mobile/anything", "/admin/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("no-store", r["Cache-Control"])
        self.assertContains(self.client.get("/login/"), b'/mobile/app.js')
        manifest = self.client.get("/manifest.webmanifest").json()
        self.assertEqual((manifest["id"], manifest["start_url"], manifest["display"]), ("/", "/", "standalone"))
        for icon in [*manifest["icons"], {"src": "/app-icon-180.png", "sizes":"180x180"}]:
            response = self.client.get(icon["src"])
            with Image.open(BytesIO(b"".join(response.streaming_content))) as img:
                self.assertEqual(icon["sizes"], "%dx%d" % img.size)
        for url, mime in (("/sw.js", "text/javascript"), ("/mobile/app.js", "text/javascript"),
                          ("/mobile/app.css", "text/css")):
            response = self.client.get(url)
            self.assertEqual(response["Content-Type"], mime)
            self.assertTrue(b"".join(response.streaming_content))

        user = get_user_model().objects.create_user("test_operator")
        self.client.force_login(user)
        otp.init(settings.OTP_FILE)
        self.assertEqual(self.client.get("/").status_code, 302)  # No enrolled second factor.


@unittest.skipUnless("--browser" in sys.argv, "browser integration")
class PhoneBrowser(LiveServerTestCase):
    def test_install_login_navigation_and_loss_of_network(self):
        from playwright.sync_api import expect, sync_playwright
        user = get_user_model().objects.create_user("operator", password="test-password")
        secret = otp.new_secret()
        otp.init(settings.OTP_FILE)
        otp.store(settings.OTP_FILE, user.pk, secret, 0)
        with sync_playwright() as pw:
            # Chrome permits app installation in a regular profile.
            ctx = pw.chromium.launch_persistent_context(Path(TEMP.name) / "chrome", executable_path=which("google-chrome"),
                viewport={"width":375, "height":812}, has_touch=True)
            page = ctx.new_page()
            page.goto(self.live_server_url + "/")
            expect(page.locator("#otp")).to_be_visible()
            page.evaluate("() => navigator.serviceWorker.ready")
            page.wait_for_function("navigator.serviceWorker.controller !== null")
            cdp = ctx.new_cdp_session(page)
            manifest = cdp.send("Page.getAppManifest")
            self.assertEqual(manifest["errors"], [])
            self.assertTrue(manifest["url"].endswith("/manifest.webmanifest"))
            self.assertEqual(cdp.send("Page.getInstallabilityErrors")["installabilityErrors"], [])

            # iOS manual installation path remains visible without a native install event.
            ios = pw.chromium.launch_persistent_context(Path(TEMP.name) / "ios-ui", executable_path=which("google-chrome"),
                viewport={"width":390,"height":844}, user_agent="iPhone Safari")
            ios.add_init_script("window.addEventListener('beforeinstallprompt', e => e.stopImmediatePropagation())")
            safari = ios.new_page()
            safari.goto(self.live_server_url + "/login/")
            safari.get_by_role("button", name="Установить приложение").click()
            expect(safari.get_by_role("dialog")).to_contain_text("На экран „Домой“")
            safari.get_by_role("button", name="Закрыть").click()
            ios.close()

            page.locator("#login").fill("operator")
            page.locator("#password").fill("test-password")
            page.locator("#otp").fill(otp.code(secret, int(datetime.now().timestamp()) // 30))
            page.get_by_role("button", name="Войти").click()
            page.wait_for_url(self.live_server_url + "/")
            menu = page.get_by_role("button", name="Меню")
            expect(menu).to_be_visible()
            expect(page.locator(".sidebar nav")).to_be_hidden()
            expect(page.locator(".camera-actions")).to_be_visible()
            for width in (320, 390, 768):
                page.set_viewport_size({"width":width, "height":820})
                dims = page.evaluate("""() => ({
                    width: document.documentElement.scrollWidth,
                    first: document.querySelector('.chart-panel').getBoundingClientRect().bottom,
                    next: document.querySelector('.weather-panel').getBoundingClientRect().top,
                    columns: getComputedStyle(document.querySelector('.kpi-grid')).gridTemplateColumns.split(' ').length
                })""")
                self.assertLessEqual(dims["width"], width)
                self.assertLessEqual(dims["first"], dims["next"])
                self.assertEqual(dims["columns"], 2)
            for link in ("Метеостанция", "Прогнозирование", "Журнал аварий"):
                menu.click()
                page.locator(".sidebar").get_by_role("link", name=link).click()
                expect(page.locator("h1")).to_contain_text(link)
                expect(page.locator(".sidebar nav")).to_be_hidden()
            page.set_viewport_size({"width":1440,"height":900})
            expect(page.locator(".sidebar nav")).to_be_visible()
            expect(menu).to_be_hidden()
            ctx.set_offline(True)
            expect(page.locator(".app-network")).to_be_visible()
            response = page.goto(self.live_server_url + "/")
            self.assertEqual(response.status, 503)
            expect(page.get_by_role("heading")).to_have_text("Нет связи с JezSolar")
            self.assertEqual(page.evaluate("() => caches.keys()"), [])
            ctx.set_offline(False)
            page.get_by_role("link", name="Повторить").click()
            expect(page.locator(".kpi.featured")).to_be_visible()
            page.get_by_role("button", name="Выйти").click()
            expect(page.locator("#otp")).to_be_visible()
            page.goto(self.live_server_url + "/")
            expect(page.locator("#otp")).to_be_visible()
            ctx.close()


if __name__ == "__main__":
    call_command("test", __name__, interactive=False, verbosity=1)
