"""Exercise the real public settings, Django session store and OTP gate offline."""
from datetime import timedelta
from pathlib import Path
import os
import sys
import tempfile
from types import ModuleType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/jezsolar/public-web"))
STATE = tempfile.TemporaryDirectory()
site = ModuleType("site_settings")
site.ROOT_URLCONF = __name__
site.USE_TZ = True
site.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
site.INSTALLED_APPS = ["django.contrib.auth", "django.contrib.sessions", "django.contrib.contenttypes"]
site.MIDDLEWARE = ["django.contrib.sessions.middleware.SessionMiddleware",
                   "django.middleware.csrf.CsrfViewMiddleware",
                   "django.contrib.auth.middleware.AuthenticationMiddleware"]
site.TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": []}]
site.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

with patch.dict(os.environ, JEZ_PUBLIC_NAME="testserver"), patch.dict(sys.modules, site_settings=site), \
        patch.object(Path, "read_text", return_value="temporary-test-signing-key"):
    from webapp import settings as public

from django.conf import settings
settings.configure(**{k: getattr(public,k) for k in dir(public) if k.isupper()})
settings.ROOT_URLCONF = __name__
settings.OTP_FILE = str(Path(STATE.name)/"otp.sqlite3")
import django
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.http import HttpResponse
from django.test import Client, TestCase
from django.urls import path
from django.utils import timezone
from webapp import views, otp

urlpatterns = [path("login/", views.signin, name="public_login"), path("logout/", views.signout),
               path("", lambda request: HttpResponse("station"))]


class WeekTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("operator", password="for-tests-only")
        self.secret = otp.new_secret()
        otp.init(settings.OTP_FILE)
        otp.store(settings.OTP_FILE, self.user.pk, self.secret, 0)
        self.now = timezone.now()
        self.code = otp.code(self.secret, int(self.now.timestamp())//30)

    def enter(self, client, code):
        with patch("webapp.otp.time.time", return_value=self.now.timestamp()):
            return client.post("/login/", {"username": "operator", "password": "for-tests-only",
                                           "otp": code}, secure=True)

    def test_week_and_replay(self):
        self.assertEqual(self.enter(self.client, "").status_code, 200)
        self.assertEqual(self.client.get("/", secure=True).status_code, 302)
        response = self.enter(self.client, self.code)
        self.assertEqual(response.status_code, 302)
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(cookie["max-age"], 604800)
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertTrue(cookie["expires"])
        self.assertEqual(self.enter(Client(), self.code).status_code, 200)
        restored = Client()
        restored.cookies[settings.SESSION_COOKIE_NAME] = cookie.value
        end = Session.objects.get(pk=cookie.value).expire_date
        self.assertLess(abs((end-self.now).total_seconds()-604800), 5)
        for when in (self.now+timedelta(days=1), end-timedelta(seconds=1)):
            with patch("django.utils.timezone.now", return_value=when):
                self.assertEqual(restored.get("/", secure=True).status_code, 200)
        self.assertEqual(Session.objects.get(pk=cookie.value).expire_date, end)
        with patch("django.utils.timezone.now", return_value=end):
            self.assertEqual(restored.get("/", secure=True).status_code, 302)

    def test_logout(self):
        cookie = self.enter(self.client, self.code).cookies[settings.SESSION_COOKIE_NAME].value
        self.client.post("/logout/", secure=True)
        self.assertFalse(Session.objects.filter(pk=cookie).exists())
        self.assertEqual(self.client.get("/", secure=True).status_code, 302)

    def test_replace_authenticator(self):
        self.enter(self.client, self.code)
        otp.store(settings.OTP_FILE, self.user.pk, otp.new_secret(), 0)
        self.assertEqual(self.client.get("/", secure=True).status_code, 302)

    def test_password_change(self):
        self.enter(self.client, self.code)
        self.user.set_password("other-password")
        self.user.save()
        self.assertEqual(self.client.get("/", secure=True).status_code, 302)


if __name__ == "__main__":
    call_command("test", __name__, verbosity=2, interactive=False)
