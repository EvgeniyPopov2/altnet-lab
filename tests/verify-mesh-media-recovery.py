"""Measure resumed speaker PCM in the same native mesh call on two dedicated lab VMs."""
import argparse
from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import re
import runpy
import secrets
import shlex
import time

lab = runpy.run_path(str(Path(__file__).with_name("verify-contact-air.py")))
mesh = lab["mesh"]
parallel = lab["parallel"]


def command(ssh, text):
    _, stdout, stderr = ssh.exec_command(text,timeout=20)
    result = stdout.read().decode()
    if stdout.channel.recv_exit_status():
        raise RuntimeError(stderr.read().decode()[-400:])
    return result


def media_socket(host):
    route = host.cmd("air_routes")["17911"]
    needle = r"\bino:" + re.escape(str(route["inode"])) + r"\b"
    lines = command(host.ssh,"ss -6Htnpe state established").splitlines()
    rows = [line for line in lines if re.search(needle,line)]
    if len(rows)!=1:
        raise RuntimeError("Could not identify a single authenticated test socket")
    ends = re.findall(r"\[([0-9a-f:]+)(?:%[\w.-]+)?\](?:%[\w.-]+)?:(\d+)",rows[0])
    if len(ends)!=2 or not any(port=="17911" for _,port in ends):
        raise RuntimeError("Unexpected media socket")
    ips = [ipaddress.IPv6Address(ip) for ip,_ in ends]
    if not all(ip in ipaddress.IPv6Network("200::/8") for ip in ips):
        raise RuntimeError("Test socket must be on the Yggdrasil node network")
    interface = route["interface"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}",interface):
        raise RuntimeError("Unexpected interface")
    return ips[0], ips[1], interface


def sustained_audio(endpoint):
    deadline = time.monotonic()+65
    while time.monotonic()<deadline:
        if endpoint.cmd("recovery_steady"):
            return time.monotonic()
        time.sleep(.1)
    raise RuntimeError("No sustained far-end PCM on "+endpoint.name)


def interrupt_media(nodes, duration):
    host = nodes[0]
    local,peer,interface = media_socket(host)
    table = "altnet_qa_"+secrets.token_hex(8)
    rules = [f"add table ip6 {table}"]
    for chain,selector,src,dst in (("input","iifname",peer,local),("output","oifname",local,peer)):
        rules.append(f"add chain ip6 {table} {chain} {{ type filter hook {chain} priority -250; policy accept; }}")
        for port in ("sport","dport"):
            rules.append(f'add rule ip6 {table} {chain} {selector} "{interface}" ip6 saddr {src} ip6 daddr {dst} tcp {port} 17911 counter drop')
    remove = "nft delete table ip6 "+table
    command(host.ssh,f"sudo -n systemd-run --quiet --on-active=95s --unit={table} /usr/sbin/{remove}")
    command(host.ssh,"printf %s "+shlex.quote("\n".join(rules)+"\n")+" | sudo -n nft -f -")
    cut = time.monotonic()
    try:
        time.sleep(12)
        parallel(nodes,lambda e:e.cmd("recovery_audio_start"))
        time.sleep(max(0,duration-(time.monotonic()-cut)))
        if any(parallel(nodes,lambda e:e.cmd("recovery_steady")).values()):
            raise RuntimeError("Audio continued during the intended cut")
        drops = command(host.ssh,"sudo -n nft list table ip6 "+table)
        if not any(int(v) for v in re.findall(r"counter packets (\d+)",drops)):
            raise RuntimeError("The fixture did not interrupt the active media pair")
    finally:
        command(host.ssh,"sudo -n "+remove)
    restored = time.monotonic()
    times = parallel(nodes,sustained_audio)
    parallel(nodes,lambda e:e.cmd("recovery_audio_stop"))
    return {node:round(stamp-restored,2) for node,stamp in times.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    args = parser.parse_args()
    config = json.loads(args.connections.read_text(encoding="utf-8-sig"))
    with ExitStack() as stack:
        nodes = []
        for name in ("node1","node2"):
            endpoint = mesh["Endpoint"](name,{"authTimeout":40,**config[name]})
            stack.callback(endpoint.close)
            nodes.append(endpoint)
        a,b = nodes
        parallel(nodes,lambda e:e.start(args.browser,contact_air=True))
        ids = parallel(nodes,lambda e:mesh["provision"](e,lab["names"][e.name],secrets.token_urlsafe(24)))
        cards = parallel(nodes,lambda e:e.cmd("export"))
        for e,other in ((a,b),(b,a)):
            assert e.cmd("trust",token=cards[other.name],expected=ids[other.name],wrong=ids[e.name])
        a.cmd("open_contact",id=ids[b.name])
        lab["click"](a,"[data-air-invite-contact]")
        lab["wait"](a,lambda view:view["phase"]=="choose")
        lab["action"](a,"create")
        lab["wait"](b,lambda view:view["phase"]=="invited")
        lab["action"](b,"accept")
        parallel(nodes,lambda e:lab["wait"](e,lambda view:view["phase"]=="connected",65))
        rooms = parallel(nodes,lambda e:e.cmd("air_room"))
        processes = parallel(nodes,lambda e:e.cmd("browser_pid"))
        parallel(nodes,lambda e:e.cmd("recovery_audio_start"))
        parallel(nodes,sustained_audio)
        parallel(nodes,lambda e:e.cmd("recovery_audio_stop"))
        report = []
        for duration in (42,54,66):
            times = interrupt_media(nodes,duration)
            assert parallel(nodes,lambda e:e.cmd("air_room"))==rooms
            assert parallel(nodes,lambda e:e.cmd("browser_pid"))==processes
            report.append(dict(cutSeconds=duration,duplexHeardWithinSeconds=times,roomAndProcessPreserved=True))
            args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")
            print(duration,times,flush=True)
            time.sleep(6)
        lab["action"](a,"leave")
        if any(max(row["duplexHeardWithinSeconds"].values())>10 for row in report):
            raise SystemExit("Recovery target of ten seconds exceeded")


if __name__=="__main__":
    main()

