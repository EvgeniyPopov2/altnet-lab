#!/bin/sh
# Установка отдельной службы из комплекта AltNet Keeper для Ubuntu/Linux.
set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
[ "$(id -u)" -eq 0 ] || { echo "Для установки нужны права администратора." >&2; exit 1; }
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
[ -f "$dir/keeper_service.py" ] && [ -f "$dir/altnet-keeper.service" ] || exit 1
python3 -IB -c 'import cryptography, sqlite3, ssl, sys; assert sys.version_info >= (3,10) and ssl.HAS_TLSv1_3'
[ -x /usr/sbin/ip ] && [ -d /run/systemd/system ] || exit 1
name=altnet-keeper
state=/var/lib/altnet-keeper
lib=/usr/local/lib/altnet-keeper
unit=/etc/systemd/system/altnet-keeper.service
if ! getent passwd "$name" >/dev/null; then
    [ ! -e "$state" ] && [ ! -e "$unit" ] && [ ! -e "$lib" ] || exit 1
    useradd --system --no-create-home --user-group --home-dir "$state" --shell /usr/sbin/nologin "$name"
else
    [ "$(getent passwd "$name" | cut -d: -f6-7)" = "$state:/usr/sbin/nologin" ] || exit 1
    [ "$(id -Gn "$name")" = "$name" ] && [ "$(id -u "$name")" -ne 0 ] || exit 1
fi
for path in "$state" "$lib" "$unit" /etc/altnet-keeper; do [ ! -L "$path" ] || exit 1; done
install -d -o "$name" -g "$name" -m 0700 "$state"
install -d -o root -g root -m 0755 "$lib" /etc/altnet-keeper
install -m 0644 "$dir/keeper_service.py" "$lib/keeper_service.py"
install -m 0644 "$dir/altnet-keeper.service" "$unit"
if [ ! -e /etc/altnet-keeper/limits ]; then
    printf 'QUOTA_MIB=1024\nBUDGET_MIB=4096\n' >/etc/altnet-keeper/limits
fi
cd /
if [ ! -f "$state/publisher" ]; then
    runuser -u "$name" -- python3 -IB "$lib/keeper_service.py" init
fi
systemctl daemon-reload
systemctl enable altnet-keeper.service
systemctl restart altnet-keeper.service
sleep 2
systemctl is-active --quiet altnet-keeper.service
