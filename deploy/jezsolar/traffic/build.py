"""Reproducible installer. No server addresses or credentials are built in."""
from hashlib import sha256
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def build(out):
    nav = (ROOT / 'dashboard/templates/dashboard/navigation.html').read_text()
    link, = [line for line in nav.splitlines() if 'dashboard:traffic' in line]
    routes = (ROOT / 'dashboard/urls.py').read_text()
    start = routes.index('from .traffic import overview')
    files = {
        '__main__.py': HERE / 'install.py',
        'station_release.py': HERE.parent / 'camera-settings/install.py',
        'public_release.py': HERE.parent / 'mobile/install.py',
        'traffic_meter.py': ROOT / 'tests/traffic_meter.py',
        'traffic.py': ROOT / 'dashboard/traffic.py',
        'traffic.html': ROOT / 'dashboard/templates/dashboard/traffic.html',
        'nav.inc': (link + '\n').encode(),
        'urls.inc': ('\n' + routes[start:]).encode(),
    }
    for name in ('meter.py', 'ledger.py', 'tick.py', 'jezsolar-traffic.service', 'jezsolar-traffic.timer'):
        files[name] = HERE / name
    with ZipFile(out, 'x') as archive:
        for name, source in files.items():
            body = source if isinstance(source, bytes) else source.read_bytes()
            if name.endswith('.py'):
                compile(body, name, 'exec')
            archive.writestr(ZipInfo(name), body, compress_type=ZIP_DEFLATED)
    print(sha256(Path(out).read_bytes()).hexdigest(), out)


if __name__ == '__main__':
    build(sys.argv[1])
