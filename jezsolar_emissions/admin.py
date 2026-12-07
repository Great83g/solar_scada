from django.contrib import admin

from .models import EmissionHour, GridFactor


@admin.register(GridFactor)
class FactorAdmin(admin.ModelAdmin):
    list_display = ("valid_from", "kg_per_kwh", "source", "source_year", "entered_at")
    fields = ("valid_from", "kg_per_kwh", "source", "source_year")
    actions = None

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
