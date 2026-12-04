import os
from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone
from dashboard.live import UNITS
from jezsolar_alarms import engine, huawei, telegram
from jezsolar_alarms.models import Monitor


class Command(BaseCommand):
    help = "Проверить инверторы JezSolar и отправить новые события."
    def handle(self, **options):
        with connection.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(276304216)")
            if not cur.fetchone()[0]:
                return
            try:
                start = timezone.now()
                # Leave the telemetry collector its scheduled minute on the shared logger.
                native = None
                if start.minute % 10:
                    native = huawei.sample(os.environ.get("SMARTLOGGER_HOST"), UNITS)
                config = telegram.credentials()
                engine.evaluate(timezone.now(), native, bool(config))
                if config:
                    telegram.deliver(config)
                state = Monitor.objects.get(pk=1)
                covered = sum(not value["error"] for value in state.native.values())
                self.stdout.write(f"Проверка завершена · Huawei {covered}/6 · UTC+5 {engine.local(state.checked)}")
            finally:
                cur.execute("SELECT pg_advisory_unlock(276304216)")
