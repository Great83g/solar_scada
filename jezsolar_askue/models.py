from django.db import models


class Receipt(models.Model):
    digest = models.CharField(max_length=64, primary_key=True)
    filename = models.CharField(max_length=255)
    received = models.DateTimeField(auto_now_add=True)
    day = models.DateField(null=True, db_index=True)
    status = models.CharField(max_length=16)
    detail = models.CharField(max_length=200, blank=True)
    profile = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['day'], condition=models.Q(status='active'),
                                               name='askue_one_report_per_day')]


class MeterHour(models.Model):
    report = models.ForeignKey(Receipt, on_delete=models.PROTECT, related_name='hours')
    start = models.DateTimeField(db_index=True)
    exported = models.DecimalField(max_digits=18, decimal_places=6)
    imported = models.DecimalField(max_digits=18, decimal_places=6)
    auxiliary = models.DecimalField(max_digits=18, decimal_places=6)
    registers = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['report','start'], name='askue_hour_in_report')]


class FolderCheck(models.Model):
    checked = models.DateTimeField()
    message = models.CharField(max_length=200, blank=True)
    files = models.PositiveIntegerField(default=0)
