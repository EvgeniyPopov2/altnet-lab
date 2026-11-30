#!/bin/sh
# Установка правил для машин AltNet, принимающих участников из внешних сетей.
set -eu
[ "$(id -u)" = 0 ]
dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
unit=altnet-fast-ingress.service
src="$dir/$unit"
[ -f "$src" ] || src="$dir/../systemd/$unit"
test -f "$src"
test -f "$dir/fast-ingress.py"
if ! command -v nft >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nftables
fi
install -D -m644 "$dir/fast-ingress.py" /usr/local/lib/altnet/fast-ingress.py
install -D -m644 "$src" "/etc/systemd/system/$unit"
install -d -m755 /etc/systemd/system/yggdrasil.service.d
cat > /etc/systemd/system/yggdrasil.service.d/50-altnet-ingress.conf <<'UNIT'
[Unit]
Requires=altnet-fast-ingress.service
After=altnet-fast-ingress.service
UNIT
systemctl daemon-reload
systemctl enable "$unit"
systemctl reload-or-restart "$unit"
