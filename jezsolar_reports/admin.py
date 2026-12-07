from datetime import date, timedelta
from pathlib import Path

from django import forms
from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseBadRequest
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_safe

from dashboard.live import LOCAL
from .models import Delivery, ReportSettings
from .report import XLSX, filename, preview


class ReportForm(forms.ModelForm):
    class Meta:
        model = ReportSettings
        fields = ["enabled", "send_at", "recipients"]

    def clean_enabled(self):
        enabled = self.cleaned_data["enabled"]
        if enabled and not Path("/etc/jezsolar-reports/smtp.json").is_file():
            raise forms.ValidationError("Сначала настройте отправителя с помощью 02_SMTP.cmd.")
        return enabled


@admin.register(ReportSettings)
class ReportAdmin(admin.ModelAdmin):
    form = ReportForm
    change_form_template = "admin/jezsolar_reports/change_form.html"

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        return [path("preview/", self.admin_site.admin_view(require_safe(self.show_report)),
                     name="jezsolar_daily_preview"), *super().get_urls()]

    def show_report(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        today = timezone.now().astimezone(LOCAL).date()
        try:
            day = date.fromisoformat(request.GET["day"]) if request.GET.get("day") else today - timedelta(days=1)
        except ValueError:
            return HttpResponseBadRequest("Проверьте дату отчёта.")
        if day >= today:
            return HttpResponseBadRequest("Выберите завершённые сутки по времени станции.")
        data = preview(day)
        if request.GET.get("download") == "xlsx":
            response = HttpResponse(bytes(data.workbook), content_type=XLSX)
            response["Content-Disposition"] = f'attachment; filename="{filename(day)}"'
            return response
        return TemplateResponse(request, "admin/jezsolar_reports/preview.html", {
            **self.admin_site.each_context(request), "title": "Предпросмотр письма", "report": data})


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    list_display = ("day", "recipient", "state", "attempts", "updated", "detail")
    ordering = ("-report_id", "recipient")
    list_filter = ("state",)
    search_fields = ("recipient",)
    fields = ("day", "recipient", "state", "attempts", "updated", "detail")
    readonly_fields = fields

    @admin.display(description="Дата отчёта", ordering="report_id")
    def day(self, obj):
        return obj.report_id

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
