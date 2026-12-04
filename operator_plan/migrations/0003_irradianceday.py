from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("operator_plan", "0002_morning_issue")]
    operations = [
        migrations.CreateModel(name="IrradianceDay", fields=[
            ("day", models.DateField(primary_key=True, serialize=False)),
            ("hours_wm2", models.JSONField()),
        ])
    ]
