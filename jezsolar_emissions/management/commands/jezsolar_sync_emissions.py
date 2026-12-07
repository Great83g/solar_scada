from django.core.management.base import BaseCommand

from jezsolar_emissions.history import sync


class Command(BaseCommand):
    help = "Сверить историю CO₂ с фактической выработкой JezSolar за завершённые часы."

    def add_arguments(self, parser):
        parser.add_argument("--full", action="store_true", help="Сверить весь доступный архив.")

    def handle(self, *args, **options):
        self.stdout.write(sync(full=options["full"]))
