from django.urls import path

from . import forecast, inverters, live, meteo
from .views import dashboard

app_name = "dashboard"

from jezsolar_camera import views as camera_views

from jezsolar_alarms import views as inverter_alarms

from jezsolar_askue import views as askue_views

urlpatterns = [
    path("askue/", askue_views.overview, name="askue"),
    path("alarms/", inverter_alarms.journal, name="alarm_journal"),
    path("alarms/summary/", inverter_alarms.banner, name="alarm_banner"),
    path("alarms/<int:pk>/ack/", inverter_alarms.acknowledge, name="alarm_ack"),
    path("camera/manual/", camera_views.manual, name="camera_manual"),
    path("camera/current/", camera_views.current, name="camera_current"),
    path("camera/photo/<str:key>/<str:size>/", camera_views.image, name="camera_image"),
    path("forecast/", forecast.overview, name="forecast"),
    path("", live.overview, name="home"),
    path("data/", live.data, name="data"),
    path("equipment/sun2000-215ktl-h0.webp", inverters.equipment_photo,
         {"filename": "sun2000-215ktl-h0.webp"}, name="sun2000_photo"),
    path("equipment/smartlogger.webp", inverters.equipment_photo,
         {"filename": "smartlogger.webp"}, name="smartlogger_photo"),
    path("equipment/ammonit.webp", inverters.equipment_photo,
         {"filename": "ammonit.webp"}, name="ammonit_photo"),
    path("inverters/<int:unit>/", inverters.day, name="inverter_day"),
    path("history.xlsx", live.export_history, name="export_history"),
    path("meteo/", meteo.overview, name="meteo"),
    path("meteo/latest/", meteo.latest, name="meteo_latest"),
    path("meteo/data/", meteo.history, name="meteo_history"),
    path("meteo/history.xlsx", meteo.export, name="meteo_export"),
    path("demo/", dashboard, name="demo"),
]

from .traffic import overview as traffic_overview
urlpatterns += [path("traffic/", traffic_overview, name="traffic")]
