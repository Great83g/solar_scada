from django.db import models
from django.db.models import Q


class Incident(models.Model):
    key = models.CharField(max_length=64)
    device = models.CharField(max_length=32)
    unit = models.PositiveSmallIntegerField(null=True)
    title = models.CharField(max_length=180)
    level = models.CharField(max_length=16)
    details = models.TextField()
    opened = models.DateTimeField()
    closed = models.DateTimeField(null=True)
    acknowledged = models.DateTimeField(null=True)
    operator = models.CharField(max_length=254, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["key"], condition=Q(closed__isnull=True),
                                                name="jezsolar_single_open_alarm")]
        permissions = [("acknowledge_incident", "Принять аварию JezSolar")]


class Monitor(models.Model):
    checked = models.DateTimeField(null=True)
    slot = models.DateTimeField(null=True)
    native = models.JSONField(default=dict)
    telegram = models.BooleanField(default=False)
    delivery_error = models.CharField(max_length=140, blank=True)


class Notice(models.Model):
    incident = models.ForeignKey(Incident, on_delete=models.CASCADE)
    recovery = models.BooleanField()
    message = models.TextField()
    sent = models.DateTimeField(null=True)
    next_try = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["incident", "recovery"], name="jezsolar_alarm_delivery")]
