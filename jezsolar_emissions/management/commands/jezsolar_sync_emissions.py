from django.core.management.base import BaseCommand

from jezsolar_emissions.history import apply_factors, sync


class Command(BaseCommand):
    help = "Сверить историю CO₂ с фактической выработкой JezSolar за завершённые часы."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--factors-only", action="store_true", help="Применить сохранённые коэффициенты к часам в базе.")
        mode.add_argument("--full", action="store_true", help="Сверить весь доступный архив.")

    def handle(self, *args, **options):
        if options["factors_only"]:
            updated = apply_factors()
            self.stdout.write(f"Применены сохранённые коэффициенты CO₂. Пересчитано часов: {updated}.")
        else:
            self.stdout.write(sync(full=options["full"]))
