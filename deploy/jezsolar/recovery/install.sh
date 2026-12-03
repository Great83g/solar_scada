#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 ]]
here=$(cd "$(dirname "$0")" && pwd)
target=$(readlink -e /opt/solar_scada/jezsolar/current)
[[ -f "$target/dashboard/management/commands/reconcile_jezsolar.py" ]]
group=$(id -gn scada)
schema_sql=$(cat "$here/schema.sql")
install -d -m 0750 -o root -g "$group" /var/lib/jezsolar-recovery /var/lib/jezsolar-recovery/incoming
site() (
    cd "$target"
    sudo -u scada env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$target:/opt/solar_scada/app" DJANGO_SETTINGS_MODULE=site_settings RECOVERY_SCHEMA_SQL="$schema_sql" /opt/solar_scada/venv/bin/python "$@"
)
site -m django shell -c 'exec(compile(__import__("sys").stdin.read(), "check_database.py", "exec"))' < "$here/check_database.py"
site -m django shell -c '
import sys
from django.db import connection, transaction
with transaction.atomic(), connection.cursor() as cur:
    cur.execute("SELECT current_database()")
    if cur.fetchone()[0] != "solar_scada":
        raise SystemExit("Ожидалась БД solar_scada")
    cur.execute(sys.stdin.read())
' < "$here/schema.sql"
site -m django reconcile_jezsolar --check-only
for ext in service timer; do
    install -m 0644 "$here/jezsolar-recovery.$ext" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now jezsolar-recovery.timer
systemctl start --no-block jezsolar-recovery.service
systemctl list-timers jezsolar-recovery.timer --no-pager
