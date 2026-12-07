from datetime import time

from django.conf import settings
from django.core.validators import MaxValueValidator
from django.db import models


class CameraSchedule(models.Model):
    class Mode(models.TextChoices):
        DAILY = "daily", "Ежедневно"
        HOURLY = "hourly", "Каждый час"
        OFF = "off", "Выключено"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    mode = models.CharField("Режим съёмки", max_length=6, choices=Mode.choices, default=Mode.DAILY)
    hour = models.PositiveSmallIntegerField("Час ежедневного снимка", default=6,
        validators=[MaxValueValidator(23)], help_text="Время станции UTC+5. Используется в ежедневном режиме.")
    minute = models.PositiveSmallIntegerField("Минута съёмки", default=0,
        validators=[MaxValueValidator(59)], help_text="В почасовом режиме снимок создаётся в эту минуту каждого часа.")

    hourly_start = models.TimeField("Снимать с", default=time(6))
    hourly_end = models.TimeField("Снимать до", default=time(19),
        help_text="Время станции (UTC+5). Время окончания не входит в окно. "
                  "Для круглосуточной съёмки укажите одинаковое начало и окончание.")

    class Meta:
        verbose_name = "Расписание съёмки"
        verbose_name_plural = "Расписание съёмки"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1, hour__lte=23, minute__lte=59,
                mode__in=["daily", "hourly", "off"]), name="jezsolar_camera_valid_schedule"),
        ]

    def __str__(self):
        if self.mode == self.Mode.HOURLY:
            window = (f"{self.hourly_start:%H:%M}–{self.hourly_end:%H:%M}"
                      if self.hourly_start != self.hourly_end else "круглосуточно")
            return f"Каждый час в {self.minute:02d} мин · {window} · UTC+5"
        if self.mode == self.Mode.DAILY:
            return f"Ежедневно в {self.hour:02d}:{self.minute:02d} · UTC+5"
        return "Автосъёмка выключена"


class ManualPhoto(models.Model):
    key = models.CharField(primary_key=True, max_length=50)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    captured_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=["owner", "-captured_at"], name="jez_camera_owner_time")]
