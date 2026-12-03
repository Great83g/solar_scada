from pathlib import Path

from django.contrib import admin
from django.urls import path
from django.views.static import serve

from config.urls import urlpatterns as project_urls

urlpatterns = [
    path("static/admin/<path:path>", serve, {
        "document_root": Path(admin.__file__).parent / "static" / "admin",
    }),
    *project_urls,
]
