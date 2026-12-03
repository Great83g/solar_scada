from django.urls import path

from . import inverters, live, meteo
from .views import dashboard

app_name = "dashboard"

urlpatterns = [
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
