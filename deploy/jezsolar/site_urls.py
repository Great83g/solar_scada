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

from jezsolar_access.admin_views import issue_qr
urlpatterns = [
    path("admin/auth/user/<int:pk>/phone/", admin.site.admin_view(issue_qr), name="jezsolar_issue_qr"),
    *urlpatterns,
]
