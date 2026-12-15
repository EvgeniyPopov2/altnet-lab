#!/usr/bin/env bash
set -euo pipefail
umask 022

SRC=/etc/default/altnet-peers.sources
OUT=/etc/default/discovery.peers.anon
[ -s "$SRC" ] || exit 0
work=$(mktemp -d)
staged=
cleanup() {
  rm -f -- "$work/peers"
  rmdir -- "$work"
  if [[ -n "$staged" ]]; then rm -f -- "$staged"; fi
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

# Сохраняем адрес настроенного Tor и раздельные SOCKS-сеансы для запросов.
tor_host=127.0.0.1
tor_port=9050
tor_config=${TORSOCKS_CONF_FILE:-/etc/tor/torsocks.conf}
if [[ -r "$tor_config" ]]; then
  while read -r directive value _; do
    case "$directive" in
      TorAddress) tor_host=$value ;;
      TorPort) tor_port=$value ;;
    esac
  done < "$tor_config"
fi
[[ -n "$tor_host" && "$tor_port" =~ ^[0-9]{1,5}$ ]] && (( 10#$tor_port >= 1 && 10#$tor_port <= 65535 )) || exit 1
if [[ "$tor_host" == *:* && "$tor_host" != \[* ]]; then tor_host="[$tor_host]"; fi
proxy="socks5h://$tor_host:$tor_port"

SUCCESS=0
while read -r url || [[ -n "$url" ]]; do
  url="$(echo "$url" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
  [ -z "$url" ] && continue
  case "$url" in \#*) continue;; esac
  isolation=$(< /proc/sys/kernel/random/uuid)
  if timeout --kill-after=3s 70s curl --disable --proxy "$proxy" --noproxy '' \
      --proxy-user "$isolation:altnet" --proto '=http,https' --proto-redir '=http,https' \
      -fsSL --connect-timeout 10 --max-time 20 --retry 2 --retry-delay 2 --retry-max-time 60 \
      --output "$work/peers" -- "$url"; then
    SUCCESS=1
    break
  fi
done < "$SRC"

[ "$SUCCESS" -eq 1 ] || exit 0

PEERS_CSV="$(awk '/^\/(dns4|dns6|ip4|ip6|onion3)\// { sub(/\r$/, ""); printf "%s%s", sep, $0; sep="," }' "$work/peers")"
[ -n "$PEERS_CSV" ] || exit 0

staged=$(mktemp "${OUT}.XXXXXXXX")
printf 'PEERS="%s"\n' "$PEERS_CSV" > "$staged"

if [ ! -f "$OUT" ] || ! cmp -s "$staged" "$OUT"; then
  chmod 0644 "$staged"
  mv -T -- "$staged" "$OUT"
  staged=
  systemctl try-reload-or-restart discovery@anon.service || true
fi
