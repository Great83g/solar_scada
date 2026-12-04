from django.db import models


class PlanHour(models.Model):
    source = models.CharField(max_length=8)
    hour = models.DateTimeField(db_index=True)
    power_kw = models.DecimalField(max_digits=16, decimal_places=6)
    energy_kwh = models.DecimalField(max_digits=16, decimal_places=6)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("source", "hour"), name="op_plan_source_hour")]


class PlanChange(models.Model):
    source = models.CharField(max_length=8)
    hour = models.DateTimeField(db_index=True)
    observed_at = models.DateTimeField()
    power_kw = models.DecimalField(max_digits=16, decimal_places=6, null=True)
    energy_kwh = models.DecimalField(max_digits=16, decimal_places=6, null=True)


class PlanSync(models.Model):
    source = models.CharField(max_length=8, primary_key=True)
    checked_at = models.DateTimeField(null=True)
    last_full = models.DateTimeField(null=True)
    excluded_days = models.TextField(default="", blank=True)
    via_vpn = models.BooleanField(default=False)


class MorningIssue(models.Model):
    """An InTech mailing as received, including its original workbook."""
    issued_at = models.DateTimeField(db_index=True)
    report_id = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    attachment = models.BinaryField()
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("issued_at", "report_id"), name="op_morning_issue")]


class MorningDay(models.Model):
    issue = models.ForeignKey(MorningIssue, on_delete=models.CASCADE, related_name="days")
    day = models.DateField(db_index=True)
    # 24 entries in station time. null means the sender supplied no measurement for that hour.
    hours_kw = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=("day", "issue"), name="op_morning_day")]


class IrradianceDay(models.Model):
    day = models.DateField(primary_key=True)
    hours_wm2 = models.JSONField()
