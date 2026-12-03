#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Запустите установщик через sudo.'; exit 1; }
src=$(cd "$(dirname "$0")" && pwd)
base=/opt/solar_scada/jezsolar/meteo
units=/etc/systemd/system
test -x /opt/solar_scada/venv/bin/python
test -d /opt/solar_scada/app/config
id scada >/dev/null
exec 9>/run/lock/jezsolar-meteo-install.lock
flock 9
install -d -m 0755 "$base"
stage=$(mktemp -d "$base/.stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/release"
install -m 0644 "$src/collector.py" "$src/channels.csv" "$stage/release/"
chmod 0755 "$stage/release"
revision=$(cd "$stage/release" && sha256sum collector.py channels.csv | sha256sum | cut -d' ' -f1)
if [[ ! -d "$base/$revision" ]]; then
    mv "$stage/release" "$base/$revision"
fi
ln -s "$base/$revision" "$stage/current"
mv -Tf "$stage/current" "$base/current"
install -m 0644 "$src/jezsolar-meteo.service" "$src/jezsolar-meteo.timer" "$units/"
systemctl daemon-reload
systemctl enable --now jezsolar-meteo.timer
result=0
systemctl start jezsolar-meteo.service || result=$?
journalctl -u jezsolar-meteo.service -n 27 --no-pager
systemctl list-timers jezsolar-meteo.timer --no-pager
exit "$result"
