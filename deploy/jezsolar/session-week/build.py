"""Package the public-only session update for an existing Windows SSH client."""
import argparse
from hashlib import sha256
from io import BytesIO
from ipaddress import IPv4Address
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
CMD = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "target=SSH_TARGET"
set "opts=-o StrictHostKeyChecking=yes -o ForwardAgent=no -o ConnectTimeout=15"
set "file=jez-week-%RANDOM%-%RANDOM%-%RANDOM%.pyz"
echo JezSolar - public sessions for 7 days - %target%
scp.exe %opts% "%~dp0JezSolarSession.pyz" "%target%:%file%"
if errorlevel 1 goto fail
ssh.exe %opts% -t "%target%" "trap 'rm -f ./%file%' EXIT; echo 'DIGEST  ./%file%' | sha256sum -c - && sudo /usr/bin/python3 -I -B ./%file%"
if errorlevel 1 goto fail
pause
exit /b 0
:fail
echo Update not confirmed. Check the messages above.
pause
exit /b 1
"""


def build(target, out):
    username, _, address = target.partition('@')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', username):
        raise ValueError('Invalid user')
    host = f"{username}@{IPv4Address(address)}"
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as payload:
        payload.write(HERE/'install.py', '__main__.py')
        payload.write(HERE.parent/'mobile/install.py', 'public_release.py')
    body = buffer.getvalue()
    script = CMD.replace('SSH_TARGET', host).replace('DIGEST', sha256(body).hexdigest())
    with ZipFile(out, 'x', ZIP_DEFLATED) as bundle:
        bundle.writestr('01_SESSION_7_DAYS.cmd', script.replace('\n','\r\n').encode('ascii'))
        bundle.writestr('JezSolarSession.pyz', body)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    build(args.target, args.out)
