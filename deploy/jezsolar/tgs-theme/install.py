"""Apply the operator theme on a copy of the running release."""
import fcntl
import os
from pathlib import Path
import shutil
import sys
import tempfile

from station_release import BASE, CURRENT, PUBLIC, WEB, active, as_scada, check_web, checked_path, run, switch
from equipment import update_equipment
from theme import FILES, TEMPLATES, navigation, recolour

HERE = Path(__file__).resolve().parent


def apply_templates(stage, source, equipment_only=False):
    changed = False
    assets = ("equipment_connection.html",) if equipment_only else ("tgs_logo.html", "tgs_brand_style.html")
    for filename in assets:
        target = checked_path(stage, TEMPLATES / filename)
        asset = (source / filename).read_bytes()
        if target.exists():
            if target.read_bytes() != asset:
                raise RuntimeError(f"На станции уже есть другая версия {filename}.")
        else:
            target.write_bytes(asset)
            changed = True

    if equipment_only:
        target = checked_path(stage, TEMPLATES / "live.html")
        old = target.read_bytes()
        new = update_equipment(old.decode("utf-8")).encode("utf-8")
        if new != old:
            target.write_bytes(new)
            changed = True
        return changed

    for name in ("navigation", *FILES):
        target = checked_path(stage, TEMPLATES / (name + ".html"))
        if not target.exists() and name not in ("navigation", "navigation_style"):
            continue
        content = target.read_bytes().decode("utf-8")
        updated = navigation(content) if name == "navigation" else recolour(name, content)
        if updated != content:
            target.write_bytes(updated.encode("utf-8"))
            changed = True
    return changed


def deploy(equipment_only=False):
    success = "EQUIPMENT ONLINE OK" if equipment_only else "TGS THEME OK"
    if not CURRENT.is_symlink() or not active(WEB):
        raise RuntimeError("Не найден работающий веб-интерфейс JezSolar.")
    previous = CURRENT.resolve(strict=True)
    public = active(PUBLIC)
    stage = Path(tempfile.mkdtemp(prefix="tgs-theme-", dir=BASE / "releases"))
    switched = False
    try:
        run("cp", "-a", str(previous) + "/.", stage)
        stage.chmod(0o755)
        if not apply_templates(stage, HERE, equipment_only):
            shutil.rmtree(stage)
            print(success + " (already installed)")
            return
        theme_check = """
from django.template.loader import get_template, render_to_string
for name in ('live', 'forecast', 'meteo'):
    get_template('dashboard/' + name + '.html')
nav = render_to_string('dashboard/navigation.html')
assert 'alt="TGS-SOLAR"' in nav and 'data:image/webp;base64,' in nav
assert '.tgs-logo' in render_to_string('dashboard/navigation_style.html')
"""
        equipment_check = """
from django.template.loader import render_to_string
live = render_to_string('dashboard/live.html')
assert 'equipment-online-pulse' in live and 'id="ammonit-connection"' in live and 'id="smartlogger-connection"' in live
"""
        check = equipment_check if equipment_only else theme_check
        as_scada(stage, "-c", "import django; django.setup()\n" + check)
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
    print(success)


if __name__ == "__main__":
    if os.geteuid() != 0:
        raise SystemExit("Требуется sudo на сервере SCADA.")
    os.umask(0o022)
    with open("/run/lock/jezsolar-deploy.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deploy(equipment_only=sys.argv[1:] == ["equipment"])
