from site_settings import *
from pathlib import Path
import os

PUBLIC_NAME = os.environ["JEZ_PUBLIC_NAME"]
ALLOWED_HOSTS = [PUBLIC_NAME]
DEBUG = False
SECRET_KEY = Path("/etc/jezsolar-web/signing-key").read_text().strip()
SECRET_KEY_FALLBACKS = []
ROOT_URLCONF = "webapp.urls"
LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
SESSION_COOKIE_NAME = "__Host-jezsolar_session"
CSRF_COOKIE_NAME = "__Host-jezsolar_csrf"
SESSION_COOKIE_DOMAIN = CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_PATH = CSRF_COOKIE_PATH = "/"
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 7 * 24 * 3600
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Lax"
CSRF_TRUSTED_ORIGINS = ["https://" + PUBLIC_NAME]
USE_X_FORWARDED_HOST = False
# This process uses TLS itself. It does not need a client-supplied scheme.
SECURE_PROXY_SSL_HEADER = None
MIDDLEWARE = [*MIDDLEWARE, "webapp.views.PublicGate"]
TEMPLATES = [dict(t, DIRS=[str(Path(__file__).parent / "templates"), *t.get("DIRS", [])])
             for t in TEMPLATES]
OTP_FILE = "/var/lib/jezsolar-public-auth/devices.sqlite3"
