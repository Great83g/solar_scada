"""Portable JezSolar history package. Run with python3 <package>.zip --apply."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

def validate(bundle):
    hashes={}
    for line in bundle.read('SHA256SUMS').decode('ascii').splitlines():
        digest,name=line.split('  ',1)
        if len(digest)!=64 or name in hashes:
            raise ValueError('Некорректный список контрольных сумм')
        hashes[name]=digest
    if len(set(bundle.namelist()))!=len(bundle.namelist()) or set(bundle.namelist())!=set(hashes)|{'SHA256SUMS'}:
        raise ValueError('Состав ZIP отличается от проверенного')
    for name,expected in hashes.items():
        h=hashlib.sha256()
        with bundle.open(name) as stream:
            for b in iter(lambda: stream.read(1024*1024),b''):
                h.update(b)
        if h.hexdigest()!=expected:
            raise ValueError('Ошибка целостности файла '+name)
    return hashes

def feed(bundle,cmd,cwd=None):
    with bundle.open('scada_5min.csv') as data, subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE) as process:
        try:
            shutil.copyfileobj(data,process.stdin,length=1024*1024)
            process.stdin.close()
        except BrokenPipeError:
            pass
        code=process.wait()
        if code:
            raise SystemExit(code)

def main():
    parser=argparse.ArgumentParser(description='JezSolar. Архив FusionSolar за ноябрь 2025 — июнь 2026.')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--check',action='store_true',help='Пробная загрузка с откатом на сервере')
    modes.add_argument('--apply',action='store_true',help='Добавить проверенные данные в рабочую базу')
    modes.add_argument('--verify',action='store_true',help='Проверить файлы ZIP без подключения к БД')
    args=parser.parse_args()
    with ZipFile(sys.argv[0]) as bundle:
        print('Проверяю контрольные суммы пакета…',flush=True)
        hashes=validate(bundle)
        if args.verify:
            print('Файлы проверены. 221 222 записи, 6 инверторов, 8 месяцев.')
            return
        target=Path('/opt/solar_scada/jezsolar/current').resolve()
        py=Path('/opt/solar_scada/venv/bin/python')
        if not (target/'site_settings.py').is_file() or not py.is_file():
            raise SystemExit('Запустите импорт на Academ-ai с установленной панелью JezSolar.')
        mode='--apply' if args.apply else '--check'
        print('Сверяю с рабочим архивом станции…',flush=True)
        cmd=['sudo','-u','scada','env','DJANGO_SETTINGS_MODULE=site_settings',
             'PYTHONDONTWRITEBYTECODE=1',f'PYTHONPATH={target}:/opt/solar_scada/app',
             str(py),'-c',bundle.read('load_scada.py').decode(),mode,bundle.read('merge.sql').decode(),hashes['scada_5min.csv']]
        feed(bundle,cmd,target)
if __name__=='__main__':
    main()
