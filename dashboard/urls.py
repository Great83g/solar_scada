from django.urls import path

from . import live
from .views import dashboard

app_name = "dashboard"

urlpatterns = [
    path("", live.overview, name="home"),
    path("data/", live.data, name="data"),
    path("history.xlsx", live.export_history, name="export_history"),
    path("demo/", dashboard, name="demo"),
]
