from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db import models
from django.urls import path

from .dataset import download_day
from .models import CameraSchedule


@admin.register(CameraSchedule)
class CameraScheduleAdmin(admin.ModelAdmin):
    fieldsets = (
        (None, {"fields": ("mode", "hour", "minute")}),
        ("Окно почасовой съёмки", {"fields": ("hourly_start", "hourly_end")}),
    )
    formfield_overrides = {
        models.TimeField: {"widget": forms.TimeInput(format="%H:%M", attrs={"type": "time", "step": "60"})},
    }

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not CameraSchedule.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    change_form_template = "admin/jezsolar_camera/change_form.html"

    def get_urls(self):
        return [path("dataset/", self.admin_site.admin_view(self.dataset), name="jezsolar_camera_dataset"),
                *super().get_urls()]

    def dataset(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return download_day(request)
