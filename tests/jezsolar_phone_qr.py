"""Exercise Django admin issuance, phone onboarding and the existing public OTP gate together."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import time
import unittest
from urllib.parse import parse_qs, urlparse

from django.conf import settings

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/jezsolar/public-web"))
STATE = tempfile.TemporaryDirectory()
settings.configure(SECRET_KEY="test-only", ROOT_URLCONF=__name__, USE_TZ=True, ALLOWED_HOSTS=["testserver"],
    JEZSOLAR_INVITE_HOST="test.example", OTP_FILE=STATE.name + "/devices.sqlite3", STATIC_URL="/static/",
    DATABASES={"default":{"ENGINE":"django.db.backends.sqlite3","NAME":":memory:"}},
    INSTALLED_APPS=["django.contrib.admin","django.contrib.auth","django.contrib.contenttypes",
                    "django.contrib.sessions","django.contrib.messages","jezsolar_access"],
    MIDDLEWARE=["django.contrib.sessions.middleware.SessionMiddleware","django.middleware.csrf.CsrfViewMiddleware",
                "django.contrib.auth.middleware.AuthenticationMiddleware","django.contrib.messages.middleware.MessageMiddleware",
                "jezsolar_access.public.InvitationMiddleware"],
    TEMPLATES=[{"BACKEND":"django.template.backends.django.DjangoTemplates","APP_DIRS":True,
                "DIRS":[ROOT/"deploy/jezsolar/public-web/webapp/templates"],"OPTIONS":{"context_processors":[
                    "django.template.context_processors.request","django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages"]}}],
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
import django
django.setup()
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.http import HttpResponse
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import path, reverse
from jezsolar_access import invitations
from jezsolar_access.admin_views import issue_qr
from webapp import otp, views

urlpatterns = [path("admin/auth/user/<int:pk>/phone/", admin.site.admin_view(issue_qr), name="jezsolar_issue_qr"),
               path("admin/",admin.site.urls),path("login/",views.signin,name="public_login"),
               path("",lambda request: HttpResponse("station"))]
CONNECT = "/login/?connect=1"
GATE = [*settings.MIDDLEWARE,"webapp.views.PublicGate"]


class Access(TestCase):
    def setUp(self):
        Path(settings.OTP_FILE).unlink(missing_ok=True)
        otp.init(settings.OTP_FILE)
        users=get_user_model().objects
        self.employee=users.create_user("employee",password="employee-password")
        self.manager=users.create_superuser("operator-admin", password="other-password")
        self.client.force_login(self.manager)
        self.url=reverse("jezsolar_issue_qr", args=[self.employee.pk])

    def ticket(self, **kwargs):
        response=self.client.post(self.url, kwargs)
        self.assertEqual(response.status_code,200)
        self.assertIn("no-store",response["Cache-Control"])
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertTrue(response.context["qr"].startswith("data:image/png;base64,"))
        return urlparse(response.context["invite"]).fragment

    def test_admin_controls(self):
        self.assertContains(self.client.get(reverse("admin:auth_user_change",args=[self.employee.pk])),
                            "Подключить телефон по QR",count=1)
        self.assertEqual(self.client.get(self.url).status_code,405)
        csrf=Client(enforce_csrf_checks=True)
        csrf.force_login(self.manager)
        self.assertEqual(csrf.post(self.url).status_code,403)
        self.employee.is_staff=True
        self.employee.save()
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(self.url).status_code,403)

    def test_mobile_signup(self):
        from PIL import Image
        invite=self.client.post(self.url).context
        png=base64.b64decode(invite['qr'].split(',')[1])
        with Image.open(BytesIO(png)) as img:
            self.assertEqual(img.format,'PNG')
        ticket=urlparse(invite['invite']).fragment
        self.assertNotIn("otpauth",invite["invite"])
        with override_settings(MIDDLEWARE=GATE, CSRF_COOKIE_NAME="__Host-jezsolar_csrf", CSRF_COOKIE_SECURE=True):
            phone=Client(enforce_csrf_checks=True)
            form=phone.get(CONNECT,secure=True)
            self.assertContains(form,"Ваш пароль JezSolar")
            self.assertEqual(form["Referrer-Policy"], "same-origin")
            self.assertNotContains(form, 'content="no-referrer"')
            token=form.context["csrf_token"]
            self.assertEqual(phone.post(CONNECT,{"csrfmiddlewaretoken":str(token)},secure=True).status_code,403)
            self.assertEqual(phone.post(CONNECT,{},secure=True,HTTP_ORIGIN="https://testserver").status_code,403)
            def post(data):
                return phone.post(CONNECT, {**data, "csrfmiddlewaretoken": str(token)}, secure=True,
                                  HTTP_REFERER="https://testserver" + CONNECT)
            self.assertIsNone(post({"ticket":ticket,"password":"incorrect"}).context.get("secret"))
            account=post({"ticket":ticket,"password":"employee-password"})
            self.assertEqual(account.status_code,302)
            account=phone.get(account["Location"],secure=True)
            self.assertIn("no-store",account["Cache-Control"])
            uri=urlparse(account.context["uri"])
            self.assertEqual(uri.path,"/JezSolar:employee")
            secret=parse_qs(uri.query)["secret"][0]
            self.assertEqual(phone.get("/").status_code,302)
            code=otp.code(secret,int(time.time())//30)
            self.assertContains(post({"stage":"code","code":"!"}),"Введите текущий код")
            self.assertEqual(post({"stage":"code","code":code}).status_code,302)
            self.assertEqual(phone.get("/",secure=True).status_code,200)
            token=phone.get(CONNECT,secure=True).context["csrf_token"]
            self.assertTrue(post({"ticket":ticket,"password":"employee-password"}).context["invalid"])
            self.assertIsNone(otp.redeem(settings.OTP_FILE,self.employee.pk,code))
            self.assertTrue(otp.redeem(settings.OTP_FILE,self.employee.pk,
                otp.code(secret,int(time.time())//30+1),now=time.time()+30))

    def test_reissue_expiry_and_legacy_revoke(self):
        first=self.ticket()
        with closing(invitations.connect()) as db:
            placeholder=db.execute("SELECT secret FROM device WHERE uid=?", (str(self.employee.pk),)).fetchone()[0]
        self.assertIsNone(otp.redeem(settings.OTP_FILE,self.employee.pk,otp.code(placeholder,int(time.time())//30)))
        second=self.ticket()
        phone=Client()
        def invalid(t):
            self.assertTrue(phone.post(CONNECT,{"ticket":t,"password":"employee-password"}).context["invalid"])
        invalid(first)
        with closing(invitations.connect()) as db, db:
            db.execute("UPDATE device_invite SET expires=0")
        invalid(second)
        ticket=self.ticket()
        with closing(invitations.connect()) as db, db:
            db.execute("DELETE FROM device WHERE uid=?",(str(self.employee.pk),))
        invalid(ticket)
        original=otp.new_secret()
        otp.store(settings.OTP_FILE,self.employee.pk,original,0)
        revision=otp.version(settings.OTP_FILE,self.employee.pk)
        confirmation=self.client.post(self.url)
        self.assertFalse(confirmation.context.get('invite'))
        self.ticket(replace=revision)
        self.assertEqual(otp.version(settings.OTP_FILE,self.employee.pk),revision)
        self.assertEqual(otp.redeem(settings.OTP_FILE,self.employee.pk,
                         otp.code(original,int(time.time())//30)),revision)

    def test_single_atomic_winner_and_password_change(self):
        ticket=self.ticket()
        phone=Client()
        phone.post(CONNECT,{"ticket":ticket,"password":"employee-password"})
        self.employee.set_password("changed-password")
        self.employee.save()
        self.assertTrue(phone.post(CONNECT,{"stage":"code","code":"123456"}).context["invalid"])
        token=ticket.split('.',1)[1]
        def finalize(_):
            return invitations.confirm(self.employee,token,otp.new_secret(),1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(v is not None for v in pool.map(finalize,range(2))),1)


@unittest.skipUnless("--browser" in sys.argv, "requires Chrome")
@override_settings(ALLOWED_HOSTS=["127.0.0.1"], MIDDLEWARE=GATE, OTP_FILE=STATE.name + "/browser-devices.sqlite3",
                 CSRF_COOKIE_NAME="__Host-jezsolar_csrf",
                 SESSION_COOKIE_NAME="__Host-jezsolar_session", CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True)
class HttpsPhone(TransactionTestCase):
    def test_browser_submits_password_and_code(self):
        import ssl
        import subprocess
        from socketserver import ThreadingMixIn
        from shutil import which
        from threading import Thread
        from wsgiref.simple_server import WSGIServer, make_server
        from django.core.wsgi import get_wsgi_application
        from playwright.sync_api import expect, sync_playwright

        employee = get_user_model().objects.create_user("mobile-operator", password="phone-test-password")
        otp.init(settings.OTP_FILE)
        ticket, _ = invitations.issue(employee)
        cert = Path(STATE.name) / "tls.pem"
        key = Path(STATE.name) / "tls.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                       check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        class PhoneServer(ThreadingMixIn, WSGIServer):
            daemon_threads = True

        with make_server("127.0.0.1", 0, get_wsgi_application(), server_class=PhoneServer) as server:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            server.base_environ["HTTPS"] = "on"
            thread = Thread(target=server.serve_forever)
            thread.start()
            base = f"https://127.0.0.1:{server.server_port}"
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=which("google-chrome"))
                    page = browser.new_page(ignore_https_errors=True, viewport={"width": 390, "height": 844},
                                            is_mobile=True, has_touch=True)
                    page.goto(f"{base}{CONNECT}#{employee.pk}.{ticket}")
                    expect(page).to_have_url(base + CONNECT)
                    page.get_by_label("Ваш пароль JezSolar").fill("incorrect")
                    page.get_by_role("button", name="Продолжить").click()
                    expect(page.get_by_role("alert")).to_have_text("Проверьте пароль JezSolar.")
                    page.get_by_label("Ваш пароль JezSolar").fill("phone-test-password")
                    page.get_by_role("button", name="Продолжить").click()
                    link = page.get_by_role("link", name="Добавить в аутентификатор")
                    secret = parse_qs(urlparse(link.get_attribute("href")).query)["secret"][0]
                    page.get_by_label("Код из аутентификатора").fill(otp.code(secret, int(time.time()) // 30))
                    page.get_by_role("button", name="Подтвердить и войти").click()
                    expect(page).to_have_url(base + "/")
                    expect(page.locator("body")).to_have_text("station")
                    browser.close()
            finally:
                server.shutdown()
                thread.join()


if __name__=="__main__":
    call_command("test",__name__,verbosity=1,interactive=False)
