"""Pack an installation for one previously verified SSH destination."""
import argparse
from hashlib import sha256
from ipaddress import IPv4Address
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
WRAPPER = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "host=SSH_TARGET"
set "opts=-o StrictHostKeyChecking=yes -o ForwardAgent=no -o ConnectTimeout=15 -o ServerAliveInterval=30"
echo JezSolar DB / ACTION / %host%
COMMANDS
if errorlevel 1 goto fail
pause
exit /b 0
:fail
echo Check the message above. Do not send passwords.
pause
exit /b 1
"""
SEND = r"""set "file=jez-db-%RANDOM%-%RANDOM%-%RANDOM%.py"
scp.exe %opts% "%~dp0backup.py" "%host%:%file%"
if errorlevel 1 goto fail
ssh.exe %opts% -t "%host%" "trap 'rm -f ./%file%' EXIT; echo 'DIGEST  ./%file%' | sha256sum -c - && sudo /usr/bin/python3 -I -B ./%file% ACTION" """
STATUS = r'''ssh.exe %opts% -t "%host%" "sudo /usr/bin/python3 -I -B /usr/local/lib/jezsolar-db-backup/backup.py status"'''


def build(target, out):
    user, _, addr = target.partition('@')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}',user):
        raise ValueError('Check user')
    host = f'{user}@{IPv4Address(addr)}'
    data = (HERE/'backup.py').read_bytes()
    with ZipFile(out,'x',ZIP_DEFLATED) as archive:
        archive.writestr('backup.py',data)
        archive.writestr('START.txt',(HERE/'start.txt').read_text().replace('\n','\r\n').encode('utf-8-sig'))
        for name,action in [('01_CHECK','check'),('02_ENABLE','install'),('03_STATUS','status')]:
            cmds = STATUS if action=='status' else SEND.strip()
            body = WRAPPER.replace('COMMANDS',cmds).replace('SSH_TARGET',host)
            body = body.replace('DIGEST',sha256(data).hexdigest()).replace('ACTION',action)
            archive.writestr(name+'.cmd',body.replace('\n','\r\n').encode('ascii'))


if __name__=='__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--target', required=True)
    ap.add_argument('--out', required=True, type=Path)
    args = ap.parse_args()
    build(args.target,args.out)
