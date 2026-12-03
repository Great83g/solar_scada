#!/usr/bin/env bash
set -euo pipefail
mode=full
if [[ $1 == --dashboard-only ]]; then
    mode=dashboard
    revision=$2
else
    archive=$(realpath "$1")
    logger=$2
    revision=$3
fi
[[ $EUID == 0 && $revision =~ ^[a-f0-9]{40}$ ]]
src=$(cd "$(dirname "$0")/../.." && pwd)
app=/opt/solar_scada/app
py=/opt/solar_scada/venv/bin/python
base=/opt/solar_scada/jezsolar
data=/var/lib/jezsolar-archive
units=/etc/systemd/system
test -d "$app/dashboard"
if [[ $mode == full ]]; then
    "$py" -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$logger"
    test -f "$archive"
fi
exec 9>/run/lock/jezsolar-deploy.lock
flock -n 9 || { echo 'Другой запуск установки уже выполняется.'; exit 1; }
install -d -m 0755 "$base" "$base/releases"
install -d -m 0750 -g "$(id -gn scada)" "$data"
stage=$(mktemp -d "$base/.stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
release="$base/releases/$revision"
if [[ ! -d $release ]]; then
    mkdir -p "$stage/site/dashboard/templates/dashboard"
    cp -R "$src/dashboard/." "$stage/site/dashboard/"
    install -m 0644 "$src/tools/jezsolar_db_pilot.py" "$stage/site/collector.py"
    install -m 0644 "$src/tools/jezsolar_archive.py" "$stage/site/import_archive.py"
    install -m 0644 "$src/deploy/jezsolar/"site_{urls,settings}.py "$stage/site/"
    chmod -R a+rX "$stage/site"
    mv "$stage/site" "$release"
fi
as_site() {
    (cd "$release"; sudo -u scada env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$release:$app" DJANGO_SETTINGS_MODULE=site_settings "$py" "$@")
}
as_site -m django check
as_site -c 'import django, psycopg; django.setup(); from django.db import connection; from dashboard.live import ARCHIVE_HISTORY; c=connection.cursor(); c.execute("SELECT current_database()"); assert c.fetchone()[0]=="solar_scada", "Проверь БД"; c.close()'
dashboard=jezsolar-dashboard.service
if ! systemctl is-active --quiet "$dashboard" && [[ -n $(ss -H -ltn 'sport = :8003') ]]; then
    echo 'Порт 8003 занят другим процессом.'; exit 1
fi
if [[ -e $units/$dashboard ]] && ! cmp -s "$src/deploy/jezsolar/$dashboard" "$units/$dashboard"; then
    echo 'На сервере есть другая конфигурация jezsolar-dashboard.service. Проверьте её перед заменой.'; exit 1
fi
if [[ $mode == dashboard ]]; then
    previous=$(readlink -e "$base/current")
    systemctl is-active --quiet "$dashboard"
    # Exercise both modes on the station database before replacing the running code.
    as_site - <<'CHECK_CHART'
import json
from types import SimpleNamespace
import django
django.setup()
from django.test import RequestFactory
from dashboard.live import data, overview
for step in (10, 60):
    request = RequestFactory().get("/data/", {"date": "2026-07-01", "interval": step}, HTTP_HOST="localhost")
    request.user = SimpleNamespace(is_authenticated=True)
    reply = data(request)
    reply_data = json.loads(reply.content)
    assert reply.status_code == 200 and reply_data["interval_minutes"] == step, reply_data.get("error")
    assert any(row["kw"] is not None for row in reply_data["history"])
    assert reply_data["energy_hours"] > 0
    assert "1 час" in overview(request).content.decode()
CHECK_CHART
    ln -s "$release" "$stage/new-current"
    mv -Tf "$stage/new-current" "$base/current"
    if systemctl restart "$dashboard"; then
        for attempt in {1..20}; do
            code=$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:8003/data/ || true)
            if [[ $code == 403 ]]; then
                echo 'График SCADA обновлён. Обновите вкладку 18003.'
                exit 0
            fi
            sleep 1
        done
    fi
    ln -s "$previous" "$stage/restore"
    mv -Tf "$stage/restore" "$base/current"
    systemctl restart "$dashboard"
    echo 'Проверка запуска не прошла. Восстановлена предыдущая версия.'
    exit 1
fi
# Reuse the site's previous telemetry timer if it already exists.
service=jezsolar-telemetry.service
timer=jezsolar-telemetry.timer
old_timer=$(systemctl show -p FragmentPath --value "$timer" || true)
old_service=$(systemctl show -p FragmentPath --value "$service" || true)
if [[ -n $old_timer || -n $old_service ]]; then
    [[ -n $old_timer && -n $old_service ]] || { echo 'Неполный комплект существующего таймера.'; exit 1; }
    systemctl cat "$service" | grep -Eq 'jezsolar_db_pilot\.py|/jezsolar/current/collector\.py|/usr/local/lib/jezsolar-telemetry/collector\.py' || {
        echo 'У существующего таймера иной сборщик. Требуется сверка перед включением.'; exit 1; }
else
    install -m 0644 "$src/deploy/jezsolar/$service" "$units/$service"
    install -m 0644 "$src/deploy/jezsolar/$timer" "$units/$timer"
fi
if [[ ! -e /etc/jezsolar-logger.conf ]]; then
    printf 'SMARTLOGGER_HOST=%s\n' "$logger" > "$stage/logger.conf"
    install -m 0600 "$stage/logger.conf" /etc/jezsolar-logger.conf
elif grep -Fqx "SMARTLOGGER_HOST=$logger" /etc/jezsolar-logger.conf; then
    :
elif grep -Fq '/etc/jezsolar-logger.conf' "$units/$service" 2>/dev/null; then
    echo 'Другой адрес в /etc/jezsolar-logger.conf. Проверьте настройки.'; exit 1
fi
ln -s "$release" "$stage/new-current"
mv -Tf "$stage/new-current" "$base/current"
install -m 0644 "$src/deploy/jezsolar/$dashboard" "$units/$dashboard"
systemctl daemon-reload
systemctl enable --now "$timer"
# The timer stays enabled even if the logger is temporarily offline during the import.
if ! systemctl start "$service"; then
    echo 'Текущий опрос завершился с пропусками; проверяю архив, таймер продолжит опросы.'
    journalctl -u "$service" -n 5 --no-pager
fi
systemctl enable "$dashboard"
systemctl restart "$dashboard"
public_status=0
for attempt in {1..20}; do
    public_status=$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:8003/data/ || true)
    [[ $public_status == 403 ]] && break
    sleep 1
done
[[ $public_status == 403 ]] || { journalctl -u "$dashboard" -n 15 --no-pager; exit 1; }
hash=$(sha256sum "$archive" | cut -d' ' -f1)
stored="$data/$hash.zip"
if [[ ! -f $stored ]]; then
    install -m 0640 -g "$(id -gn scada)" "$archive" "$data/.$hash.tmp"
    mv "$data/.$hash.tmp" "$stored"
fi
echo 'Сбор запущен. Читаю архив и проверяю строки в PostgreSQL...'
as_site -u "$release/import_archive.py" "$stored"
as_site - <<'VERIFY'
import django
django.setup()
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.db import connection
from django.test import RequestFactory
from types import SimpleNamespace
from dashboard.live import data
import json
local = ZoneInfo("Asia/Almaty")
with connection.cursor() as c:
    c.execute("""SELECT min(observed_at) FROM telemetry_jezsolar_archive_rows
                 WHERE dataset='station_10min.csv' AND station_kw IS NOT NULL""")
    day = c.fetchone()[0].astimezone(local).date().isoformat()
request = RequestFactory().get("/data/", {"date": day}, HTTP_HOST="127.0.0.1")
request.user = SimpleNamespace(is_authenticated=True)
reply = data(request)
assert reply.status_code == 200
history = json.loads(reply.content)["history"]
if not any(row.get("source") == "archive" and row["kw"] is not None for row in history):
    raise SystemExit("Проверка отображения архива в SCADA не прошла")
with connection.cursor() as c:
    c.execute("""SELECT slot_start, count(*), max(observed_at) FROM telemetry_jezsolar_pilot
                 WHERE unit_id BETWEEN 1 AND 6 GROUP BY slot_start ORDER BY slot_start DESC LIMIT 1""")
    row = c.fetchone()
    if row:
        print(f"Последняя онлайн-запись: {row[2].astimezone(local):%F %T}, {row[1]}/6")
    if not row or row[1] != 6 or datetime.now(local) - row[2] > timedelta(minutes=15):
        raise SystemExit("Архив сохранён. Свежий полный онлайн-опрос пока не подтверждён.")
VERIFY
systemctl is-enabled "$timer" "$dashboard"
systemctl is-active "$timer" "$dashboard"
systemctl list-timers "$timer" --no-pager
echo 'Архив и онлайн проверены. SCADA: http://127.0.0.1:18003/'
