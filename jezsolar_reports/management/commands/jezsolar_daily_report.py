from django.core.management.base import BaseCommand
from jezsolar_reports.delivery import tick


class Command(BaseCommand):
    help = "Подготовить и отправить запланированные отчёты JezSolar."

    def handle(self, *args, **options):
        tick()
