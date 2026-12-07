from django.contrib import admin

from .history import apply_factors
from .models import EmissionHour, GridFactor


@admin.register(GridFactor)
class FactorAdmin(admin.ModelAdmin):
    list_display = ("valid_from", "kg_per_kwh", "source", "source_year", "entered_at")
    fields = ("valid_from", "kg_per_kwh", "source", "source_year")
    actions = None

    def save_model(self, request, obj, form, change):
        # The admin change form wraps the insert and this backfill in one transaction.
        super().save_model(request, obj, form, change)
        updated = apply_factors()
        self.message_user(request, f"Коэффициент применён. Пересчитано часов: {updated}.")

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmissionHour)
class HourAdmin(admin.ModelAdmin):
    list_display = ("hour", "energy_kwh", "source", "factor", "avoided_kg")
    list_filter = ("source", "factor")
    list_select_related = ("factor",)
    date_hierarchy = "hour"
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
