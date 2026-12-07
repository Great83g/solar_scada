from datetime import time
import re
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.utils import timezone


def addresses(value):
    result = {}
    for address in re.split(r"[,;\s]+", value.strip()):
        if address:
            validate_email(address)
            result.setdefault(address.casefold(), address)
    return list(result.values())


def station_today():
    return timezone.localdate(timezone=ZoneInfo("Asia/Almaty"))


class ReportSettings(models.Model):
    class Mode(models.TextChoices):
        SOLAR = "solar", "После заката · за текущий день"
        FIXED = "fixed", "В заданное время · за вчера"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField("Включить ежедневную рассылку", default=False)
    mode = models.CharField("Режим отправки", max_length=5, choices=Mode.choices, default=Mode.SOLAR)
    send_at = models.TimeField("Время для режима «За вчера» (UTC+5)", default=time(8))
    next_solar_day = models.DateField(default=station_today, editable=False)
    recipients = models.TextField("Получатели", blank=True, help_text="Введите адреса через запятую или по одному в строке.")

    class Meta:
        verbose_name = "Суточный отчёт"
        verbose_name_plural = "Суточный отчёт"
        constraints = [models.CheckConstraint(condition=models.Q(pk=1), name="jez_report_singleton")]

    def clean(self):
        super().clean()
        try:
            valid = addresses(self.recipients)
        except ValidationError:
            raise ValidationError({"recipients": "Проверьте написание почтовых адресов."})
        if self.enabled and not valid:
            raise ValidationError({"recipients": "Укажите хотя бы один адрес для рассылки."})
        self.recipients = "\n".join(valid)

    def __str__(self):
        return "План и факт выработки JezSolar"


class ReportArchive(models.Model):
    day = models.DateField(primary_key=True)
    subject = models.CharField(max_length=180)
    body = models.TextField()
    workbook = models.BinaryField()


class Delivery(models.Model):
    class State(models.TextChoices):
        WAIT = "wait", "Ожидает отправки"
        BUSY = "busy", "Отправляется"
        SENT = "sent", "Принято почтовым сервером"
        FAILED = "failed", "Отклонено"
        UNKNOWN = "unknown", "Требует проверки"

    report = models.ForeignKey(ReportArchive, verbose_name="Дата отчёта", on_delete=models.PROTECT)
    recipient = models.EmailField("Получатель")
    address_key = models.CharField(max_length=320)
    state = models.CharField("Состояние", max_length=8, choices=State.choices, default=State.WAIT)
    attempts = models.PositiveIntegerField("Попытки", default=0)
    updated = models.DateTimeField("Обновлено", default=timezone.now)
    next_attempt = models.DateTimeField(default=timezone.now)
    detail = models.CharField("Результат", max_length=200, blank=True)

    class Meta:
        verbose_name = "Отправка отчёта"
        verbose_name_plural = "Журнал отправки"
        constraints = [models.UniqueConstraint(fields=["report", "address_key"], name="jez_report_day_address")]
        indexes = [models.Index(fields=["state", "next_attempt"], name="jez_report_due")]

    def __str__(self):
        return f"{self.report_id} · {self.recipient}"
