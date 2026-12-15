"""Deploy a read-only SCADA page and a separate local traffic counter."""
import argparse
from datetime import datetime
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

import ledger
import meter
import public_release as public
import station_release as station


ROOT = Path('/usr/local/lib/jezsolar-traffic')
HOME = Path('/var/lib/jezsolar-traffic')
STATE = HOME / 'deployment.json'
SERVICE = 'jezsolar-traffic.service'
TIMER = 'jezsolar-traffic.timer'
UNITS = (SERVICE, TIMER)
SOURCES = ('meter.py', 'ledger.py', 'tick.py')
NAV = Path('dashboard/templates/dashboard/navigation.html')
URLS = Path('dashboard/urls.py')
GATE = Path('webapp/urls.py')
NEW = (Path('dashboard/traffic.py'), Path('dashboard/templates/dashboard/traffic.html'))
CHECK = r"""
import django, sys
from pathlib import Path
django.setup()
from types import SimpleNamespace
from django.test import RequestFactory
from django.urls import resolve, reverse
from dashboard import traffic
assert Path(traffic.__file__).resolve() == Path.cwd()/'dashboard/traffic.py'
path=reverse('dashboard:traffic')
assert path == '/traffic/' and resolve(path).func is traffic.overview
req=RequestFactory().get(path)
req.user=SimpleNamespace(is_authenticated=True)
req.resolver_match=resolve(path)
result=traffic.overview(req)
assert result.status_code==200 and 'Интернет-трафик'.encode() in result.content
assert b'href="/traffic/"' in result.content and 'no-store' in result['Cache-Control']
assert reverse('dashboard:askue')=='/askue/'
assert reverse('dashboard:forecast')=='/forecast/'
if sys.argv[1]=='live':
    assert 'Сегодня по часам'.encode() in result.content, 'Summary not visible from SCADA'
print('PAGE OK', path, sys.argv[1])
"""


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def system(*args):
    return subprocess.check_output(['systemctl', *args], text=True, timeout=90).strip()


def digest(path):
    require(path.is_file() and path.resolve() == path, 'Проверьте файл ' + str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hashes(local, site, extra=()):
    return {str(p): digest(p) for p in [local / NAV, local / URLS, site / GATE, *extra]}


def same_release(a, b, skip):
    # Refuse to switch back across unrelated changes, including an in-place update.
    def listing(folder):
        for root, dirs, names in os.walk(folder, followlinks=False, onerror=raise_error):
            dirs[:] = sorted(x for x in dirs if x != '__pycache__')
            for name in sorted(dirs + names):
                f = Path(root) / name
                rel = f.relative_to(folder)
                if rel in skip or f.suffix in ('.pyc', '.pyo'):
                    continue
                if f.is_symlink():
                    yield rel, 'symlink', os.readlink(f)
                elif f.is_dir():
                    yield rel, 'dir'
                else:
                    yield rel, digest(f)

    def raise_error(exc):
        raise exc

    require(list(listing(a)) == list(listing(b)), 'Содержимое релизов изменилось. Нужна сверка.')


def configure(local, site, files):
    url = station.checked_path(local, URLS)
    nav = station.checked_path(local, NAV)
    gate = station.checked_path(site, GATE)
    html, routes, public_routes = nav.read_text(), url.read_text(), gate.read_text()
    require(html.count('</nav>') == 1 and 'dashboard:askue' in html and 'dashboard:traffic' not in html,
            'Проверьте структуру меню SCADA.')
    require('traffic/' not in routes and 'traffic_overview' not in routes and 'urlpatterns' in routes,
            'Маршрут трафика уже занят.')
    require(public_routes.count('NAMES = {') == 1 and '"traffic"' not in public_routes,
            'Неизвестная конфигурация портала.')
    for p in NEW:
        target = station.checked_path(local, p)
        with target.open('xb') as handle:
            handle.write(files[p.name])
        target.chmod(0o644)
    nav.write_text(html.replace('</nav>', files['nav.inc'].decode() + '</nav>'))
    url.write_text(routes + files['urls.inc'].decode())
    gate.write_text(public_routes.replace('NAMES = {', 'NAMES = {"traffic", '))


def verify(local, site, live=False):
    mode = 'live' if live else 'staged'
    host = (public.CONF / 'station-name').read_text().strip()
    for module, path in [('site_settings', str(local)), ('webapp.settings', f'{site}:{local}')]:
        args = ['runuser', '-u', 'scada', '--', 'env', '-i', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8',
                f'PYTHONPATH={path}:{station.APP}', f'DJANGO_SETTINGS_MODULE={module}',
                f'JEZ_PUBLIC_NAME={host}', station.PY, '-B']
        if not live:
            subprocess.run([*args, '-m', 'django', 'check'], cwd=local, check=True, timeout=60)
        subprocess.run([*args, '-c', CHECK, mode], cwd=local, check=True, timeout=60)


def old_releases():
    require(station.CURRENT.is_symlink() and public.CURRENT.is_symlink(), 'Проверьте активные релизы.')
    return station.CURRENT.resolve(strict=True), public.CURRENT.resolve(strict=True)


def stage(parent, old):
    path = Path(tempfile.mkdtemp(prefix='traffic-', dir=parent))
    try:
        subprocess.run(['cp', '-a', '--reflink=auto', str(old) + '/.', path], check=True)
        require(path.stat().st_uid == 0, 'Неожиданный владелец релиза')
        path.chmod(0o755)
        return path
    except BaseException:
        shutil.rmtree(path)
        raise


def save_state(data):
    with tempfile.NamedTemporaryFile(mode='w', dir=HOME, delete=False) as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, STATE)


def restart(address):
    system('restart', station.WEB, station.PUBLIC)
    station.check_web()
    public.check_service(address)


def print_status():
    data = ledger.report(HOME / 'ledger.sqlite3', int(time.time()))
    now = datetime.now(ledger.ZONE)
    active = system('show', TIMER, '-p', 'ActiveState', '--value')
    print('TIMER', active)
    print('LAST', datetime.fromtimestamp(data['last'], ledger.ZONE).isoformat(), 'gaps', data['gaps'])
    for name, keys in [('TODAY', [now.date().isoformat()]),
                       ('MONTH', [k for k in data['days'] if k.startswith(now.strftime('%Y-%m-'))])]:
        values = [data['days'][k] for k in keys if k in data['days']]
        if not values:
            print(name, 'нет интервалов')
            continue
        rx, tx = (sum(v) for v in zip(*values))
        print(f'{name} RX={rx:,} B  TX={tx:,} B  TOTAL={(rx+tx)/1000000:.4f} MB')
    require(active == 'active', 'Таймер счётчика остановлен.')
    require(not data['stale'], 'Данные устарели. Проверьте журнал jezsolar-traffic.service.')


def unit_absent(unit):
    result = subprocess.run(['systemctl','show',unit,'-p','LoadState','--value'],
                            text=True, capture_output=True, timeout=15)
    return result.returncode in (0, 4) and result.stdout.strip() == 'not-found'


def preview(interface, files, apply):
    for folder in ROOT.parents:
        require(folder.resolve() == folder and folder.stat().st_uid == 0 and not folder.stat().st_mode & 0o022,
                'Нужен защищённый системный каталог ' + str(folder))
    require(not ROOT.exists() and not ROOT.is_symlink(), 'Код счётчика уже существует. Проверьте --status.')
    require(not HOME.is_symlink() and HOME.resolve() == HOME, 'Недопустимый путь состояния')
    if HOME.exists():
        require(HOME.is_dir() and HOME.stat().st_uid == 0 and not HOME.stat().st_mode & 0o022
                and not STATE.exists() and (HOME / 'removed.json').is_file(),
                'Каталог состояния уже существует. Проверьте --status.')
    for unit in UNITS:
        p = station.UNITS / unit
        require(not p.exists() and not p.is_symlink() and not p.with_name(unit+'.d').exists()
                and unit_absent(unit),
                'Уже есть настройка ' + unit)
    gid = grp.getgrnam('scada').gr_gid
    meter.preflight(interface)
    require(meter._read(interface) is None, 'Имя счётчика уже занято.')
    # Only an isolated test namespace sees the synthetic loopback packets.
    subprocess.run(['unshare', '--net', '--', '/usr/bin/python3', '-I', '-B',
                    str(Path(sys.argv[0]).resolve()), '--namespace-smoke'], check=True, timeout=40)
    print('ROUTE OK', interface, flush=True)
    old = old_releases()
    address = public.endpoint()
    station.check_web()
    public.check_service(address)
    original = code_hashes(*old)
    new = []
    try:
        new.append(stage(station.BASE / 'releases', old[0]))
        new.append(stage(public.ROOT, old[1]))
        configure(*new, files)
        verify(*new)
        require(old == old_releases() and original == code_hashes(*old), 'Релиз изменился во время проверки.')
        if not apply:
            print('PREVIEW OK. Рабочие службы, таблицы и релизы не изменены.')
            return
        print('PREVIEW OK. Сохраняю предыдущие релизы.', flush=True)
        deploy(interface, files, gid, address, old, new, original)
    finally:
        for path in new:
            if path not in old_releases() and not STATE.exists():
                shutil.rmtree(path)


def deploy(interface, files, gid, address, old, new, original):
    HOME.mkdir(mode=0o750, exist_ok=True)
    os.chown(HOME, 0, gid)
    HOME.chmod(0o750)
    info = dict(interface=interface, old=list(map(str, old)), new=list(map(str, new)),
                original=original, hashes=code_hashes(*new, [new[0] / p for p in NEW]))
    save_state(info)
    print('BACKUP', *old, flush=True)
    switched = False
    placed = []
    try:
        ROOT.mkdir(mode=0o755)
        for key in (*SOURCES, *UNITS):
            dest = (station.UNITS if key in UNITS else ROOT) / key
            with dest.open('xb') as f:
                placed.append(dest)
                f.write(files[key].replace(b'@INTERFACE@', interface.encode()) if key == SERVICE else files[key])
            dest.chmod(0o644)
            info['hashes'][str(dest)] = digest(dest)
        save_state(info)
        system('daemon-reload')
        for unit in UNITS:
            require(system('show',unit,'-p','FragmentPath','--value') == str(station.UNITS/unit)
                    and not system('show',unit,'-p','DropInPaths','--value'), 'Проверьте ' + unit)
        system('start', SERVICE)
        first = ledger.report(HOME / 'ledger.sqlite3', int(time.time()))['last']
        time.sleep(3)
        system('start', SERVICE)
        require(ledger.report(HOME / 'ledger.sqlite3', int(time.time()))['last'] > first, 'Нет второго замера')
        verify(*new, live=True)
        system('enable', '--now', TIMER)
        require(system('is-active', TIMER) == 'active', 'Таймер не запустился.')
        require(old == old_releases() and code_hashes(*old) == original, 'Сменился активный релиз.')
        switched = True
        station.switch(new[0])
        public.switch(new[1])
        restart(address)
        verify(*new, live=True)
        print_status()
        print('TRAFFIC OK /traffic/ · Обновление раз в минуту.')
    except BaseException:
        try:
            if switched:
                station.switch(old[0])
                public.switch(old[1])
                restart(address)
        finally:
            if old_releases() == old:
                cleanup(interface, placed)
        raise


def cleanup(interface, placed):
    if station.UNITS / TIMER in placed and not unit_absent(TIMER):
        system('disable', '--now', TIMER)
    if station.UNITS / SERVICE in placed:
        subprocess.run(['systemctl', 'stop', SERVICE], check=False)
        meter.remove(interface)
    for p in reversed(placed):
        p.unlink()
    if ROOT.exists():
        ROOT.rmdir()
    system('daemon-reload')
    os.replace(STATE, HOME / 'removed.json')
    print('ROLLBACK OK. История счётчика сохранена.')


def rollback():
    require(STATE.resolve() == STATE and STATE.stat().st_uid == 0, 'Проверьте манифест.')
    info = json.loads(STATE.read_text())
    old, new = (tuple(map(Path,info[k])) for k in ('old','new'))
    require(old_releases() == new and info['original'] == code_hashes(*old),
            'После установки менялись релизы. Автоматический откат запрещён.')
    for name, sha in info['hashes'].items():
        require(digest(Path(name)) == sha, 'Файл изменён после установки ' + name)
    same_release(old[0], new[0], (NAV, URLS, *NEW))
    same_release(old[1], new[1], (GATE,))
    address = public.endpoint()
    try:
        station.switch(old[0])
        public.switch(old[1])
        restart(address)
    except BaseException:
        station.switch(new[0])
        public.switch(new[1])
        restart(address)
        raise
    cleanup(info['interface'], [ROOT / k for k in SOURCES] + [station.UNITS / k for k in UNITS])


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    for action in ('preview', 'apply', 'status', 'rollback', 'namespace-smoke'):
        modes.add_argument('--'+action, action='store_true')
    parser.add_argument('--interface')
    args = parser.parse_args()
    os.environ['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    os.umask(0o022)
    if args.namespace_smoke:
        from traffic_meter import namespace_smoke
        return namespace_smoke()
    require(os.geteuid() == 0, 'Требуется sudo.')
    if args.status:
        return print_status()
    with open('/run/lock/jezsolar-deploy.lock', 'a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.rollback:
            return rollback()
        require(args.interface, 'Укажите --interface для внешнего интерфейса.')
        with ZipFile(sys.argv[0]) as z:
            files = {k: z.read(k) for k in z.namelist()}
        preview(args.interface, files, args.apply)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit('СТОП. ' + str(error))
