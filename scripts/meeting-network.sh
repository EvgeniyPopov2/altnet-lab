#!/bin/sh
# Dedicated Yggdrasil identity. Only the point-to-point veth participates in peering.
set -eu
ns=altnet-meeting
link=alt-meet-link
state=/var/lib/altnet-meeting
owned=/run/altnet-meeting-net.owned
umask 077
case "$1" in
 down)
    [ -f "$owned" ] || exit 0
    ip netns del "$ns"
    rm -f "$owned"
    exit 0 ;;
 up) ;;
 *) exit 2 ;;
esac
test ! -e "/run/netns/$ns"
test ! -e "/sys/class/net/$link"
install -d -m 0700 "$state"
if [ ! -f "$state/router.json" ]; then
    /usr/sbin/yggdrasil -genconf -json | python3 -c 'import json,sys
c=json.load(sys.stdin)
c.update(IfName="meet-ygg", Peers=[], Listen=["tcp://127.0.0.1:18001"], MulticastInterfaces=[dict(Regex="^uplink$",Beacon=True,Listen=True,Port=0)],AdminListen="none",NodeInfoPrivacy=True)
json.dump(c,sys.stdout)' > "$state/router.new"
    mv "$state/router.new" "$state/router.json"
fi
if [ ! -d "$state/tls" ]; then
    stage=$(mktemp -d "$state/tls.XXXXXXXX")
    trap 'rm -f "$stage/key.pem" "$stage/cert.pem" "$stage/access"; rmdir "$stage"' EXIT
    openssl req -x509 -newkey ed25519 -nodes -days 1825 -subj '/CN=AltNet Meeting' -keyout "$stage/key.pem" -out "$stage/cert.pem"
    openssl rand -hex 32 > "$stage/access"
    mv "$stage" "$state/tls"
    trap - EXIT
fi
ip netns add "$ns"
touch "$owned"
trap 'ip netns del "$ns"; rm -f "$owned"' EXIT
ip link add "$link" type veth peer name uplink netns "$ns"
ip -n "$ns" link set lo up
ip -n "$ns" link set uplink up
ip link set "$link" up
trap - EXIT
