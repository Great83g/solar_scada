from config.settings import *

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SESSION_COOKIE_NAME = "jezsolar_scada_session"
CSRF_COOKIE_NAME = "jezsolar_scada_csrf"
ROOT_URLCONF = "site_urls"

INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_alarms"]
