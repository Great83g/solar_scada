"""Produce a private, site-specific Windows package. Never commit its output."""
import argparse
from hashlib import sha256
from io import BytesIO
from ipaddress import IPv4Address
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BOOT = '''from pathlib import Path
import runpy, sys, tempfile, zipfile
with tempfile.TemporaryDirectory(prefix='askue-release-') as tmp:
    with zipfile.ZipFile(sys.argv[0]) as archive:
        archive.extractall(tmp)
    sys.path.insert(0,tmp)
    sys.dont_write_bytecode=True
    runpy.run_path(str(Path(tmp)/'install.py'),run_name='__main__')
'''


def payload(server):
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as p:
        p.writestr('__main__.py', BOOT)
        p.writestr('server.txt', server)
        nav = (ROOT/'dashboard/templates/dashboard/navigation.html').read_text()
        link, = [x for x in nav.splitlines() if 'dashboard:askue' in x]
        p.writestr('nav.txt',link+'\n')
        for src, dst in [('camera-settings','station'),('mobile','public')]:
            p.write(HERE.parent/src/'install.py', dst+'_release.py')
        for path in HERE.iterdir():
            if path.name=='install.py' or path.suffix in ('.timer','.service','.mount'):
                p.write(path,path.name)
        for path in sorted((ROOT/'jezsolar_askue').rglob('*')):
            if path.suffix in ('.html','.py') and path.is_file():
                p.write(path,path.relative_to(ROOT))
    return out.getvalue()


def windows(s):
    return s.replace('\r\n','\n').replace('\n','\r\n').encode('utf-8-sig')


def build(args):
    server = str(IPv4Address(args.server))
    for mail in (args.mailbox,args.sender,args.target):
        if not re.fullmatch(r'[\w.+-]+@[\w.-]+',mail):
            raise ValueError('Check email address')
    pkg = payload(server)
    xlsx = args.sample.read_bytes()
    if not xlsx.startswith(b'PK') or args.sample.suffix.lower()!='.xlsx':
        raise ValueError('Expected a metering report')
    private = dict(FILE_SERVER=server, SOURCE_MAILBOX=args.mailbox, REPORT_SENDER=args.sender,
                   TARGET_MAILBOX=args.target,SAMPLE_HASH=sha256(xlsx).hexdigest(),
                   PACKAGE_DIGEST=sha256(pkg).hexdigest())

    def fill(text):
        for before,after in private.items():
            text=text.replace(before,after)
        return windows(text)

    with ZipFile(args.out,'w',ZIP_DEFLATED) as z:
        z.writestr('СТАРТ.txt',fill((HERE/'start.txt').read_text()))
        z.writestr('JezSolarAskue.pyz',pkg)
        z.writestr('sample/'+args.sample.name, xlsx)
        for cmd,script in [('00_ACCOUNT','account'),('01_SHARE','share'),('02_TEST_FOLDER','test-folder'),('03_INSTALL_SCADA','install-scada')]:
            if cmd.startswith('03'):
                raw = (HERE.parent/'intech-history'/'refresh.ps1').read_text()
                raw = raw.replace('JezSolarHistory','JezSolarAskue').replace('Open Forecast > 07.12.2026 > General forecast.', 'Open JezSolar > ASKUE.')
            else:
                raw = (HERE/(script+'.ps1')).read_text()
            z.writestr(script+'.ps1',fill(raw))
            z.writestr(cmd+'.cmd',(
                '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0'
                +script+'.ps1"\r\nset "rc=%errorlevel%"\r\nif not "%rc%"=="0" echo ERROR - see the message above.\r\npause\r\nexit /b %rc%\r\n').encode('ascii'))


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    for key in ('server','mailbox','sender','target','sample','out'):
        ap.add_argument('--'+key,required=True,type=Path if key in ('sample','out') else str)
    build(ap.parse_args())
