from django.urls import include, path
from dashboard.urls import urlpatterns as station_urls
from . import mobile, views, solar_ai

NAMES = {"askue", "home", "data", "export_history", "inverter_day", "forecast", "meteo", "meteo_latest",
         "meteo_history", "meteo_export", "sun2000_photo", "smartlogger_photo", "ammonit_photo",
         "camera_current", "camera_image", "camera_manual", "alarm_journal", "alarm_banner", "alarm_ack"}
patterns = [p for p in station_urls if getattr(p, "name", None) in NAMES]
urlpatterns = [
    path("solar-ai/ask/", solar_ai.ask, name="solar_ai_ask"),
    path("", include((patterns, "dashboard"))),
    path("login/", views.signin, name="public_login"),
    path("logout/", views.signout),
    # Installed operator views reverse admin:login for the station's sign-in.
    path("", include(([path("login/", views.signin, name="login")], "admin"))),
    *mobile.urlpatterns,
    path("manifest.webmanifest", views.manifest),
    path("app-icon-<int:size>.png", views.icon),
]
