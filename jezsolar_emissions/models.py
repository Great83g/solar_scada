from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models


class GridFactor(models.Model):
    valid_from = models.DateField("Применять с", db_index=True,
        help_text="По времени станции. Новая запись с той же датой заменяет прежнюю в расчёте.")
    kg_per_kwh = models.DecimalField("Коэффициент, кг CO₂/кВт·ч", max_digits=9, decimal_places=6,
                                     validators=[MinValueValidator(Decimal("0"))])
    source = models.CharField("Источник или документ", max_length=500)
    source_year = models.PositiveSmallIntegerField("Год публикации", validators=[MinValueValidator(1900)])
    entered_at = models.DateTimeField("Время записи", auto_now_add=True)

    class Meta:
        ordering = ["-valid_from", "-pk"]
        verbose_name = "коэффициент сети"
        verbose_name_plural = "Коэффициенты сети"
        constraints = [models.CheckConstraint(condition=models.Q(kg_per_kwh__gte=0), name="jez_factor_nonnegative")]

    def __str__(self):
        return f"{self.kg_per_kwh:f} кг CO₂/кВт·ч с {self.valid_from:%d.%m.%Y}"


class EmissionHour(models.Model):
    hour = models.DateTimeField("Начало часа", primary_key=True)
    energy_kwh = models.DecimalField("Фактическая выработка, кВт·ч", max_digits=16, decimal_places=6)
    source = models.CharField("Источник выработки", max_length=12, choices=[
        ("archive", "Почасовой архив"), ("live", "Онлайн-счётчики"),
        ("logger", "Архив SmartLogger"), ("mixed", "Онлайн и архив SmartLogger")])
    factor = models.ForeignKey(GridFactor, verbose_name="Версия коэффициента", null=True, on_delete=models.PROTECT)
    avoided_kg = models.DecimalField("Предотвращённые выбросы, кг CO₂", max_digits=25, decimal_places=9, null=True)

    class Meta:
        ordering = ["-hour"]
        verbose_name = "час истории"
        verbose_name_plural = "Почасовая история CO₂"
        constraints = [
            models.CheckConstraint(condition=models.Q(energy_kwh__gte=0), name="jez_emission_energy_nonnegative"),
            models.CheckConstraint(condition=(models.Q(factor__isnull=True, avoided_kg__isnull=True) |
                models.Q(factor__isnull=False, avoided_kg__isnull=False, avoided_kg__gte=0)), name="jez_emission_applied"),
        ]


class SyncState(models.Model):
    last_full_day = models.DateField(null=True)
