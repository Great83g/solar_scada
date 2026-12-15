"""Stage both web releases. Only the new metering tables receive data."""
import fcntl
from getpass import getpass
import ipaddress
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import public_release as public
from station_release import (APP, BASE, CURRENT, PY, PUBLIC, WEB, UNITS, active, as_scada, check_web,
                             checked_path, run, save_unit, switch)

HERE = Path(__file__).resolve().parent
MOUNT = "mnt-jezsolaraskue.mount"
SERVICE = "jezsolar-askue.service"
TIMER = "jezsolar-askue.timer"
MOUNTPOINT = Path("/mnt/jezsolaraskue")
CONFIG = Path("/etc/jezsolar-askue")
CREDS = CONFIG / "credentials"
VERIFY = """import django
django.setup()
from django.urls import resolve, reverse
from django.test import RequestFactory
from types import SimpleNamespace
from jezsolar_askue.models import Receipt
from jezsolar_askue.views import overview
from jezsolar_askue.reader import parse
from pathlib import Path
import os
path = reverse("dashboard:askue")
assert path == "/askue/" and resolve(path).func is overview
for mode in ["report", "local"]:
    req = RequestFactory().get(path, {"mode":mode})
    req.user = SimpleNamespace(is_authenticated=True)
    result=overview(req)
    assert result.status_code==200 and b'askue-data' in result.content and b'/askue/' in result.content
print("ASKUE PAGE OK")
"""
CHECK_INBOX = """from pathlib import Path
from jezsolar_askue.reader import parse, LIMIT, InvalidReport
p=Path('/mnt/jezsolaraskue')
files=[f for f in p.iterdir() if f.suffix.lower()=='.xlsx' and not f.name.startswith(('~$','.')) and not f.is_symlink() and f.is_file()]
for f in sorted(files,reverse=True):
    if f.stat().st_size>LIMIT: continue
    try:
        with f.open('rb') as fd: day, hours = parse(fd.read(LIMIT+1))
    except InvalidReport: continue
    print('ASKUE SMB OK',day,len(hours),'hours')
    break
else:
    raise SystemExit("Нет корректного XLSX. Загрузите историю через 02_HISTORY на машине Outlook.")
"""
STATUS = """import django
django.setup()
from jezsolar_askue.models import Receipt, FolderCheck, MeterHour
from django.db.models import Sum
rec=Receipt.objects.filter(status='active').order_by('-day').first()
check=FolderCheck.objects.filter(pk=1).first()
print('Reports:',Receipt.objects.filter(status='active').count(),'conflicts:',Receipt.objects.filter(status='conflict').count(),'rejected:',Receipt.objects.filter(status='rejected').count())
if rec:
    print('Latest:',rec.day,rec.hours.count(),'hours',rec.hours.aggregate(out=Sum('exported'),received=Sum('imported')))
if not rec or rec.hours.count()!=24 or not check or check.message or not check.files:
    raise SystemExit("Импорт пока не подтверждён. Проверьте журнал и повторите через минуту.")
"""


def configure(stage, site):
    for file in (HERE / "jezsolar_askue").rglob("*"):
        if not file.is_file():
            continue
        dest = checked_path(stage, file.relative_to(HERE))
        if dest.exists() and dest.read_bytes()!=file.read_bytes():
            raise RuntimeError("В релизе уже другая версия АСКУЭ. Отмена.")
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(file,dest)
    settings = checked_path(stage,"site_settings.py")
    if '"jezsolar_askue" not in INSTALLED_APPS' not in settings.read_text():
        with settings.open('a') as f:
            f.write('\nif "jezsolar_askue" not in INSTALLED_APPS:\n    INSTALLED_APPS = [*INSTALLED_APPS, "jezsolar_askue"]\n')
    urls=checked_path(stage, "dashboard/urls.py")
    if "jezsolar_askue" not in urls.read_text():
        with urls.open('a') as f:
            f.write('\nfrom django.urls import path as askue_path\nfrom jezsolar_askue.views import overview as askue_overview\nurlpatterns += [askue_path("askue/", askue_overview, name="askue")]\n')
    nav=checked_path(stage,"dashboard/templates/dashboard/navigation.html")
    html=nav.read_text()
    if 'dashboard:askue' not in html:
        if html.count('</nav>')!=1:
            raise RuntimeError("Неизвестная навигация SCADA")
        link=(HERE/'nav.txt').read_text()
        nav.write_text(html.replace('</nav>',link+'</nav>'))
    routes=checked_path(site,"webapp/urls.py")
    text=routes.read_text()
    if '"askue"' not in text:
        if text.count('NAMES = {')!=1:
            raise RuntimeError("Неизвестная конфигурация публичного сайта")
        routes.write_text(text.replace('NAMES = {','NAMES = {"askue", '))


def install_share(host):
    if not shutil.which('mount.cifs') and not Path('/sbin/mount.cifs').exists():
        print("Требуется cifs-utils для чтения общей папки.",flush=True)
        run("apt-get","install","-y","--no-install-recommends","cifs-utils")
    content=(HERE/MOUNT).read_text().replace("FILE_SERVER",host).encode()
    if (UNITS/MOUNT).exists() and (UNITS/MOUNT).read_bytes()!=content:
        raise RuntimeError("Уже есть другое подключение общей папки.")
    if CONFIG.is_symlink() or CREDS.is_symlink() or MOUNTPOINT.is_symlink():
        raise RuntimeError("Недопустимая ссылка вместо каталога АСКУЭ")
    CONFIG.mkdir(mode=0o700,exist_ok=True)
    if CONFIG.stat().st_uid or CONFIG.stat().st_mode & 0o077:
        raise RuntimeError("Каталог настроек должен быть закрыт и принадлежать root.")
    if MOUNTPOINT.is_mount() and not active(MOUNT):
        raise RuntimeError("Папка уже смонтирована другим способом")
    if not MOUNTPOINT.is_mount() and MOUNTPOINT.exists() and any(MOUNTPOINT.iterdir()):
        raise RuntimeError("Локальная папка монтирования занята.")
    for attempt in range(2):
        if not CREDS.exists() or attempt:
            password=getpass("Пароль Windows для JezAskueRO (ввод скрыт): ")
            if not password or any(c in password for c in '\r\n\x00'):
                raise RuntimeError('Не введён пароль чтения.')
            with tempfile.NamedTemporaryFile(mode='w',dir=CONFIG,delete=False) as f:
                f.write("username=JezAskueRO\npassword="+password+"\n")
            os.replace(f.name,CREDS)
        save_unit(UNITS/MOUNT,content)
        run('systemctl','daemon-reload')
        if subprocess.run(['systemctl','start',MOUNT]).returncode==0:
            break
        if attempt:
            raise RuntimeError("Проверьте доступ к SMB через VPN и пароль JezAskueRO.")
    flags = run("findmnt","-n","-o","OPTIONS","--mountpoint",str(MOUNTPOINT),stdout=subprocess.PIPE,text=True).stdout.strip().split(',')
    unc = run("findmnt","-n","-o","SOURCE","--mountpoint",str(MOUNTPOINT),stdout=subprocess.PIPE,text=True).stdout.strip()
    if unc.lower()!=f"//{host}/JezSolarASKUE".lower() or not {'ro','nodev','nosuid','noexec'}<=set(flags):
        raise RuntimeError("Не подтверждено подключение папки в режиме чтения.")


def check_public(local,site):
    host=(public.CONF/"station-name").read_text().strip()
    run("runuser","-u","scada","--","env",f"JEZ_PUBLIC_NAME={host}",f"PYTHONPATH={site}:{local}:{APP}",
        "DJANGO_SETTINGS_MODULE=webapp.settings",PY,"-B","-c",VERIFY,cwd=local)


def staging(base, previous):
    path=Path(tempfile.mkdtemp(dir=base,prefix="askue-"))
    run("cp","-a",str(previous)+"/.",path)
    path.chmod(0o755)
    return path


def install():
    if os.geteuid()!=0 or not CURRENT.is_symlink() or not public.CURRENT.is_symlink() or not active(WEB) or not active(PUBLIC):
        raise RuntimeError("Нужны sudo и работающие веб-службы JezSolar.")
    old=CURRENT.resolve(strict=True)
    old_public=public.CURRENT.resolve(strict=True)
    address=public.endpoint()
    public.check_service(address)
    host=str(ipaddress.IPv4Address((HERE/'server.txt').read_text().strip()))
    for unit in (SERVICE,TIMER):
        if (UNITS/unit).exists() and (UNITS/unit).read_bytes()!=(HERE/unit).read_bytes():
            raise RuntimeError(f"Установлен другой {unit}.")
    local=staging(BASE/'releases',old)
    site=staging(public.ROOT,old_public)
    changed=False
    had_timer=active(TIMER)
    enabled=subprocess.run(["systemctl","is-enabled","--quiet",TIMER]).returncode==0
    try:
        configure(local,site)
        install_share(host)
        as_scada(local,'-c',CHECK_INBOX)
        as_scada(local,'-m','django','check')
        as_scada(local,'-m','django','migrate','jezsolar_askue','--noinput')
        as_scada(local,'-c',VERIFY)
        check_public(local,site)
        if old!=CURRENT.resolve() or old_public!=public.CURRENT.resolve():
            raise RuntimeError("Веб-релиз обновился во время установки")
        print("Previous web releases:",old,old_public,flush=True)
        if had_timer:
            run('systemctl','stop',TIMER)
        for unit in (SERVICE,TIMER):
            save_unit(UNITS/unit,(HERE/unit).read_bytes())
        run('systemctl','daemon-reload')
        changed=True
        switch(local)
        public.switch(site)
        run("systemctl","restart",WEB,PUBLIC)
        check_web()
        public.check_service(address)
        # Fresh installations alone can opt into reading an entire empty history.
        state = Path('/var/lib/jezsolar-askue')
        if not state.exists():
            run('install','-d','-o','scada','-m','0700',str(state))
        as_scada(local, '-c', '''import django
django.setup()
from django.core.management import call_command
from jezsolar_askue.models import Receipt
call_command("import_askue", initial_load=not Receipt.objects.exists())''')
        run('systemctl','enable','--now',TIMER)
        run('systemctl','is-active','--quiet',TIMER)
    except BaseException:
        if changed:
            if not enabled:
                subprocess.run(['systemctl','disable','--now',TIMER])
            switch(old)
            public.switch(old_public)
            run("systemctl","restart",WEB,PUBLIC)
        if had_timer and not active(TIMER):
            run('systemctl','start',TIMER)
        raise
    finally:
        for link,stage in [(CURRENT,local),(public.CURRENT,site)]:
            if link.resolve()!=stage:
                shutil.rmtree(stage)
    as_scada(local,'-c',STATUS)
    print("JEZSOLAR ASKUE OK")


if __name__=="__main__":
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        install()
