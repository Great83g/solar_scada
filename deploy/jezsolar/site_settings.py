from config.settings import *

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SESSION_COOKIE_NAME = "jezsolar_scada_session"
CSRF_COOKIE_NAME = "jezsolar_scada_csrf"
ROOT_URLCONF = "site_urls"

INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_alarms"]

if "jezsolar_reports" not in INSTALLED_APPS:
    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_reports"]

if "jezsolar_camera" not in INSTALLED_APPS:
    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_camera"]

from importlib.util import find_spec

if find_spec("jezsolar_emissions") and "jezsolar_emissions" not in INSTALLED_APPS:
    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_emissions"]

if "jezsolar_access" not in INSTALLED_APPS:
    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_access"]
if "jezsolar_access.public.InvitationMiddleware" not in MIDDLEWARE:
    MIDDLEWARE = [*MIDDLEWARE, "jezsolar_access.public.InvitationMiddleware"]
