import fcntl
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from jezsolar_askue.incremental import IndexErrorAskue
from jezsolar_askue.ingest import approve, scan
from jezsolar_askue.models import Receipt


class Command(BaseCommand):
    help = "Импорт почасового отчёта АСКУЭ Жезказгана"

    def add_arguments(self, parser):
        parser.add_argument('--folder', type=Path, default=Path('/mnt/jezsolaraskue'))
        parser.add_argument('--state', type=Path, default=Path('/var/lib/jezsolar-askue'))
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--preview', action='store_true', help='Только список и метаданные файлов, без записи')
        modes.add_argument('--seed-existing', action='store_true', help='Принять сверенную историю по имени и времени')
        modes.add_argument('--initial-load', action='store_true', help='Загрузить архив в пустую базу без дневного лимита')
        modes.add_argument('--daily', action='store_true', help='Обычный ограниченный импорт по таймеру')
        modes.add_argument('--conflicts', action='store_true')
        modes.add_argument('--approve', help='Полный SHA-256 проверенного исправленного отчёта')

    def handle(self, **kwargs):
        with (kwargs['state']/'import.lock').open('a') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            if kwargs['conflicts']:
                for r in Receipt.objects.filter(status='conflict').order_by('day'):
                    self.stdout.write(f'{r.day} {r.pk} {r.filename!r}')
                return
            if kwargs['approve']:
                try:
                    approve(kwargs['approve'])
                except (Receipt.DoesNotExist, ValueError) as exc:
                    raise CommandError("Не найдена полная конфликтующая версия") from exc
                self.stdout.write("Исправленный отчёт принят, исходная версия сохранена.")
                return
            try:
                counts = scan(kwargs['folder'], state=kwargs['state'], preview=kwargs['preview'],
                              seed_existing=kwargs['seed_existing'], initial_load=kwargs['initial_load'])
            except IndexErrorAskue as exc:
                raise CommandError(str(exc)) from exc
            except OSError as exc:
                raise CommandError("Ошибка чтения папки или локального индекса АСКУЭ") from exc
            self.stdout.write('ASKUE ' + ' '.join(f'{key}={n}' for key,n in counts.items()))
