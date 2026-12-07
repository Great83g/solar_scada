"""Apply the operator theme on a copy of the running release."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from station_release import BASE, CURRENT, PUBLIC, WEB, active, as_scada, check_web, checked_path, run, switch

HERE = Path(__file__).resolve().parent
TEMPLATES = Path("dashboard/templates/dashboard")


def apply_templates(stage, source):
    changed = False
    for new in sorted((source / "after").glob("*.html")):
        target = checked_path(stage, TEMPLATES / new.name)
        old = source / "before" / new.name
        content = target.read_bytes() if target.is_file() else None
        updated = new.read_bytes()
        if content == updated:
            continue
        if old.exists() and content is None:
            raise RuntimeError(f"На станции отсутствует шаблон {new.name}")
        if old.exists() and content != old.read_bytes():
            # Merge independent on-station edits, including newer forecast controls.
            merge = subprocess.run(["git", "merge-file", "-p", "--", target, old, new],
                                   stdout=subprocess.PIPE, check=False)
            if merge.returncode:
                raise RuntimeError(f"Совпадающие строки изменены в {new.name}. Действующий релиз сохранён.")
            updated = merge.stdout
        elif not old.exists() and content is not None:
            raise RuntimeError(f"В релизе уже есть другой {new.name}")
        if updated != content:
            target.write_bytes(updated)
            changed = True
    return changed


def deploy():
    if not CURRENT.is_symlink() or not active(WEB):
        raise RuntimeError("Не найден работающий веб-интерфейс JezSolar.")
    previous = CURRENT.resolve(strict=True)
    public = active(PUBLIC)
    stage = Path(tempfile.mkdtemp(prefix="tgs-theme-", dir=BASE / "releases"))
    switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        if not apply_templates(stage, HERE):
            shutil.rmtree(stage)
            print("TGS THEME OK (already installed)")
            return
        as_scada(stage, "-c", """import django; django.setup()
from django.template.loader import get_template, render_to_string
for name in ('live', 'forecast', 'forecast_chart', 'meteo', 'navigation_style'):
    get_template('dashboard/' + name + '.html')
nav = render_to_string('dashboard/navigation.html')
assert 'alt="TGS-SOLAR"' in nav and 'Academ-ai' not in nav and 'data:image/webp;base64,' in nav
""")
        switch(stage)
        switched = True
        run("systemctl", "restart", WEB)
        check_web()
        if public:
            run("systemctl", "is-active", "--quiet", PUBLIC)
    except BaseException:
        if switched:
            switch(previous)
            run("systemctl", "restart", WEB)
        shutil.rmtree(stage)
        raise
    print("Предыдущий релиз:", previous)
    print("TGS THEME OK")


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("Требуется sudo на сервере SCADA.")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy()
