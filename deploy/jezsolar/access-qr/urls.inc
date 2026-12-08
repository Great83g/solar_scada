from jezsolar_access.admin_views import issue_qr
urlpatterns = [
    path("admin/auth/user/<int:pk>/phone/", admin.site.admin_view(issue_qr), name="jezsolar_issue_qr"),
    *urlpatterns,
]
