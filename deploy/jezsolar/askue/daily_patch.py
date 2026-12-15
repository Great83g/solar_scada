"""Build a small self-contained upgrade from a reviewed checkout. No remote fetches."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

CURRENT = Path('/opt/solar_scada/jezsolar/current')
APP = Path('/opt/solar_scada/app')
PYTHON = '/opt/solar_scada/venv/bin/python'
UNITS = Path('/etc/systemd/system')
STATE = Path('/var/lib/jezsolar-askue')
BACKUP = Path('/var/backups/jezsolar-askue-daily-v1')
SERVICE, TIMER = 'jezsolar-askue.service', 'jezsolar-askue.timer'
PACKAGE = Path('jezsolar_askue')
COMMAND = 'management/commands/import_askue.py'
OLD = {
    'ingest.py': '2efdd4bde4d03825ea3ecc124ccc15c25e8b32899070c4552809307c4b201bd6',
    COMMAND: 'f50b6d33675561917de71440991deff256ae420c8238c0eaebd4f62406747652',
    'views.py': 'f6c4a591c656930198f5c1995eb0b5a91230721b1e1d462abd875775bae241d2',
    SERVICE: '4e99fb78f7e7c8482962a793a216313ca1f110a65bd683a977d1fb65952f738e',
    TIMER: '1e953667973eec9d15a2726d34e652e09d89938f08818de6161e1b37dbc1ee21',
    'incremental.py': None,
}
UNCHANGED = {
    'models.py': '52f0706329220e0aed8b1b114e15a341f9e84c96acbf280bd6453de019040ade',
    'reader.py': '1c45db4ff02ca1897d693a32f3366b541180b9655921572cb7676c89100f58dd',
}
AUX = ('__init__.py', 'management/__init__.py', 'management/commands/__init__.py',
       'migrations/__init__.py', 'migrations/0001_initial.py')
FILES = (*OLD, *UNCHANGED, *AUX, 'askue_daily.py')
sha = lambda b: hashlib.sha256(b).hexdigest()


def build(outfile):
    source = Path(__file__).resolve()
    root = source.parents[3]
    with ZipFile(outfile, 'x', compression=ZIP_DEFLATED) as z:
        z.write(source, '__main__.py')
        for name in FILES:
            folder = source.parent if name in (SERVICE, TIMER) else root / PACKAGE
            if name == 'askue_daily.py':
                folder = root / 'tests'
            body = (folder / name).read_bytes()
            if name.endswith('.py'):
                compile(body, name, 'exec')
            z.writestr('files/' + name, body)
    print(sha(Path(outfile).read_bytes()), outfile)


def run(*cmd, capture=False, **kwargs):
    return subprocess.run(cmd, text=True, check=True, stdout=subprocess.PIPE if capture else None,
                          **kwargs).stdout


def system(*cmd):
    return run('systemctl', *cmd, capture=True).strip()


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def check_idle():
    for unit in (TIMER, SERVICE):
        active = system('show', unit, '-p', 'ActiveState', '--value')
        print(unit, active)
        require(active in ('inactive', 'failed'), 'Сначала дождитесь остановки импорта и отключите таймер АСКУЭ.')
        require(not system('show', unit, '-p', 'DropInPaths', '--value'),
                'Есть локальная настройка systemd. Нужна отдельная сверка.')
        require(system('show', unit, '-p', 'FragmentPath', '--value') == str(UNITS / unit),
                'Путь службы отличается от ожидаемого.')
    require(system('show', TIMER, '-p', 'UnitFileState', '--value') == 'disabled',
            'Перед установкой отключите только jezsolar-askue.timer.')


def destination(root, name):
    base = UNITS if name in (SERVICE, TIMER) else root / PACKAGE
    target = base / name
    require(target.resolve() == target and not target.is_symlink(), 'Ссылка в пути ' + name)
    return target


def fingerprint(path):
    if not path.exists():
        return None
    require(path.is_file() and path.stat().st_uid == 0, 'Неожиданный владелец ' + path.name)
    return sha(path.read_bytes())


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), 0o644)
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def stage(folder, data):
    for name in FILES:
        path = folder / name if name in (SERVICE, TIMER, 'askue_daily.py') else folder / PACKAGE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data[name])
        path.chmod(0o644)
    folder.chmod(0o755)


def as_user(folder, *args, capture=False):
    return run('runuser', '-u', 'scada', '--', 'env', '-i', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8',
               'DJANGO_SETTINGS_MODULE=site_settings', f'PYTHONPATH={folder}:{CURRENT}:{APP}',
               PYTHON, '-B', *args, cwd=folder, capture=capture, timeout=240)


def meter_status(folder, seed=False):
    # Explicitly check the loaded module to avoid invoking a stale import command.
    code = """import django, pathlib, sys
django.setup()
from django.core.management import call_command, load_command_class
from jezsolar_askue import ingest
from jezsolar_askue.models import Receipt
if pathlib.Path(ingest.__file__).resolve().parent.parent != pathlib.Path.cwd().resolve():
    raise SystemExit('Unexpected code path')
latest = Receipt.objects.filter(status='active').order_by('-day').first()
if not latest or latest.hours.count() != 24:
    raise SystemExit('Нет действующего полного отчёта. Сверьте базу.')
print('LAST_ACTIVE',latest.day, 'hours=24')
cmd=load_command_class('jezsolar_askue', 'import_askue')
call_command(cmd,sys.argv[1])"""
    out = as_user(folder, '-c', code, '--seed-existing' if seed else '--preview', capture=True)
    print(out.strip())
    line, = [x for x in out.splitlines() if x.startswith('ASKUE ')]
    stats = {key: int(value) for key,value in (s.split('=') for s in line.split()[1:])}
    require(stats['read_bytes'] == stats['read_files'] == 0, 'Неожиданное чтение Excel.')
    return stats


def check_site(root):
    require(CURRENT.resolve(strict=True) == root, 'В процессе проверки сменился релиз.')
    for name, expected in {**OLD, **UNCHANGED}.items():
        require(fingerprint(destination(root, name)) == expected,
                'Локальная версия отличается. Замена запрещена: ' + name)
    require(STATE.is_dir() and STATE.resolve() == STATE, 'Не найден локальный каталог состояния.')
    require(run('findmnt', '-n', '-o', 'FSTYPE', '--mountpoint', '/mnt/jezsolaraskue',
                capture=True).strip() == 'cifs', 'Не найдено подключение CIFS.')
    opts = run('findmnt','-n','-o','OPTIONS','--mountpoint','/mnt/jezsolaraskue',capture=True)
    require('ro' in opts.strip().split(','), 'Ожидался режим только для чтения.')
    print('CODE OK | CIFS ro | plan-linked=%d | irradiance=%d' % tuple(
          (Path('/var/lib/jezsolar-plan') / n).exists() for n in ('folder-linked','irradiance-enabled')))


def rollback(root, data):
    require(BACKUP.is_dir() and BACKUP.resolve() == BACKUP and BACKUP.stat().st_uid == 0
            and (BACKUP / 'release').read_text() == str(root), 'Резервная копия от другого релиза.')
    for name, old in OLD.items():
        require(fingerprint(destination(root, name)) in (old, sha(data[name])),
                'После установки изменён ' + name)
        if old:
            require(fingerprint(BACKUP / name) == old, 'Ошибка копии ' + name)
    system('disable', '--now', TIMER)
    check_idle()
    for name, old in OLD.items():
        path = destination(root, name)
        if old:
            replace(path, (BACKUP / name).read_bytes())
        else:
            path.unlink(missing_ok=True)
    system('daemon-reload')
    print('ROLLBACK OK. Старый пятиминутный таймер оставлен выключенным. База и индекс сохранены.')


def install(root, data):
    check_idle()
    check_site(root)
    require(not BACKUP.exists(), 'Уже есть копия прошлого обновления. Ничего не заменено.')
    require(not (STATE / 'files-v1.json').exists(), 'Уже есть индекс. Проверьте результат предыдущего запуска.')
    BACKUP.mkdir(mode=0o700, parents=True)
    for name, expected in OLD.items():
        if expected:
            dest = BACKUP / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination(root, name), dest)
            require(fingerprint(dest) == expected, 'Ошибка резервного копирования ' + name)
    (BACKUP / 'release').write_text(str(root))
    print('BACKUP', BACKUP, flush=True)
    try:
        for name in ('incremental.py', 'ingest.py', COMMAND, 'views.py', SERVICE, TIMER):
            dest = destination(root, name)
            require(fingerprint(dest) == OLD[name], 'Изменён ' + name)
            replace(dest, data[name])
        system('daemon-reload')
        require('--daily' in system('show', SERVICE, '-p', 'ExecStart', '--value'),
                'Не распознана обновлённая команда.')
        cal = system('show', TIMER, '-p', 'TimersCalendar', '--value')
        require('07:30:00' in cal and cal.count('OnCalendar') == 1 and
                not system('show', TIMER, '-p', 'TimersMonotonic', '--value'),
                'Проверьте расписание ' + cal)
        require(CURRENT.resolve() == root, 'Релиз изменён.')
        meter_status(root, seed=True)
        system('enable', '--now', TIMER)
        require(system('is-active', TIMER) == 'active', 'Таймер не активирован.')
        print(system('list-timers', '--no-pager', TIMER))
    except BaseException:
        rollback(root, data)
        raise
    print('DAILY OK. Импорт запланирован на 07:30. Веб-службы не перезапускались.')


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--build', metavar='OUT')
    mode.add_argument('--preview', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    if args.build:
        return build(args.build)
    require(os.geteuid() == 0, 'Запустите через sudo.')
    os.environ['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    os.umask(0o022)
    with ZipFile(sys.argv[0]) as z:
        data = {name: z.read('files/' + name) for name in FILES}
    with open('/run/lock/jezsolar-deploy.lock', 'a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        root = CURRENT.resolve(strict=True)
        if args.rollback:
            return rollback(root, data)
        check_idle()
        check_site(root)
        with tempfile.TemporaryDirectory(prefix='askue-daily-', dir='/tmp') as tmp:
            folder = Path(tmp)
            stage(folder, data)
            as_user(folder, 'askue_daily.py')
            print('SQLITE TEST OK')
            stats = meter_status(folder)
            if not args.apply:
                print('PREVIEW ONLY. Расписание и рабочие файлы не изменены.')
                return
            require(not any(stats[k] for k in ('blocked','pending','unreadable')) and
                    stats['seed_hash'] + stats['seed_name'] > 0, 'План требует сверки. Установка остановлена.')
            install(root, data)


if __name__ == '__main__':
    main()
