"""Fresh Yggdrasil identities, no peer entries, secure link and actual QR onboarding on three Ubuntu VMs."""
import argparse
from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import runpy
import secrets
import subprocess

here=Path(__file__).resolve().parent
base=runpy.run_path(str(here/"verify-contact-meeting.py"))
mesh,air,parallel,wait,command=(base[k] for k in ("mesh","air","parallel","wait","command"))


def main(connections,out,interface,routed,filter_mesh=False,invite_transport=False,chain=False):
    cfg=json.loads(connections.read_text(encoding="utf-8-sig"))
    out.mkdir(parents=True,exist_ok=False)
    ns="am"+secrets.token_hex(4)
    owner=secrets.token_hex(16)
    port=str(32000+secrets.randbelow(20000))
    vid=str(1+secrets.randbelow(16000000))
    fixture=(here/"meeting-network-guest.py").read_bytes()
    with ExitStack() as stack:
        admins={}
        nodes=[]
        for name in air["names"]:
            settings={"authTimeout":65,**cfg[name]}
            admins[name]=mesh["PinnedSSH"](settings)
            stack.callback(admins[name].close)
            endpoint=mesh["Endpoint"](name,settings)
            stack.callback(endpoint.ssh.close)
            nodes.append(endpoint)
        link_guest,qr_guest,host=nodes
        def net(e,op,*args):
            return json.loads(command(admins[e.name],["sudo","-n","/usr/bin/python3","-IB","-",ns,owner,e.name[-1],"1",op,*args],fixture))
        def physical(e):
            row,=json.loads(command(admins[e.name],["ip","-j","-4","addr","show","dev",interface]))
            return str(ipaddress.IPv4Address(next(v["local"] for v in row["addr_info"] if v["scope"]=="global")))
        hosts=parallel(nodes,physical)
        for e in nodes:stack.callback(net,e,"clean")
        nets=parallel(nodes,lambda e:net(e,"invite-routed" if invite_transport else "routed")) if routed else parallel(nodes,lambda e:net(e,"fresh-lan",*(hosts[v.name] for v in nodes),port,vid,interface))
        if filter_mesh:
            assert all(parallel(nodes,lambda e:net(e,"apply-fast-ingress")).values())
        addresses={n:v["address"] for n,v in nets.items()}
        assert len(set(addresses.values()))==3 and all(v["configuredPeers"]==0 for v in nets.values())
        for e in nodes[:2]:
            if invite_transport:
                assert nets[e.name]["distributionEntries"]==0 and not net(e,"ping",addresses[host.name])
            else:
                wait(lambda:net(e,"ping",addresses[host.name]),bool,"default Yggdrasil autopeering",90)
        if routed:
            assert len({v["subnet"] for v in nets.values()})==3 and all(not v["multicast"] for v in nets.values())
        print("PASS initial transport topology",flush=True)
        membership=net(host,"catalog-create")
        for e in nodes:stack.callback(e.close)
        parallel(nodes,lambda e:e.start("/opt/altnet-browser/altnet-browser",contact_air=True,network_namespace=ns,
                                       meeting_network=e is host,network_fixture=membership if e is host else None,invite_transport=invite_transport))
        passwords={e.name:secrets.token_urlsafe(24) for e in nodes}
        ids=parallel([host,qr_guest],lambda e:mesh["provision"](e,air["names"][e.name],passwords[e.name]))
        assert all(not v for v in parallel(nodes,lambda e:e.cmd("contact_labels")).values())
        for guest in (link_guest,qr_guest):
            assert guest.cmd("network_storage")==dict(issuers=[],localMemberships=0,adminConfiguration=False)
        wait(lambda:host.cmd("catalog_version"),lambda v:v>0,"issuer's signed catalog")
        report=dict(meshIngressFiltered=filter_mesh,routers=nets,initialContacts=0,initialGuestMemberships=0,linkBeforeRegistration=True,
                    linkOpenedBy="Ubuntu desktop URI handler" if routed else "native address bar",qrSource="rendered PNG",calls={})
        print("PASS three empty contact books, guests have no catalog or membership",flush=True)
        for guest,method in ((link_guest,"link"),(qr_guest,"qr")):
            inviter=link_guest if chain and method=="qr" else host
            if inviter is link_guest:
                host.cmd("offline")
            value=inviter.cmd("issue_link",qr=method=="qr")
            if invite_transport:
                assert net(guest,"lose-first-entry")
            if method=="qr":
                assert value.startswith("data:image/png;base64,")
                if invite_transport:
                    inspect = """const png=require('pngjs').PNG.sync.read(Buffer.from(require('fs').readFileSync(0,'utf8'),'base64'));
const code=require('jsqr')(new Uint8ClampedArray(png.data),png.width,png.height);
console.log(JSON.stringify({width:png.width, version:code?.data.startsWith('alt://join/v2/')?2:0}));"""
                    qr_check=json.loads(subprocess.check_output(["node","-e",inspect],input=value.split(",",1)[1],
                        text=True,cwd=here.parent/"ui"/"altnet-ui"))
                    assert qr_check["version"]==2,qr_check
                guest.cmd("open_join",png=value)
            else:
                assert value.startswith("alt://join/v2/" if invite_transport else "alt://join/v1/")
                assert guest.cmd("before_register",link=value,desktop=routed)
                ids[guest.name]=mesh["provision"](guest,air["names"][guest.name],passwords[guest.name])
                guest.cmd("open_join",pending=True)
            del value
            claim=wait(lambda:inviter.cmd("link_state"),lambda v:v.get("state")=="request","bound guest request",75)
            waiting=guest.cmd("link_state")
            assert waiting["code"]==claim["code"] and len(claim["code"])==6
            assert not guest.cmd("network_storage")["localMemberships"]
            assert not any(parallel([inviter,guest],lambda e:e.cmd("has_capture")).values())
            air["click"](inviter,"[data-link-approve]")
            wait(lambda:guest.cmd("link_state"),lambda v:v.get("joined"),"completed invitation and call button",90)
            assert guest.cmd("network_storage")==dict(issuers=[membership["issuer"]],localMemberships=1,adminConfiguration=False)
            folder=out/method
            folder.mkdir()
            signs={e.name:air["calls"][e.name] for e in (inviter,guest)}
            report["calls"][method]=base["verify_call"](guest,inviter,net,addresses,ids,signs,folder,from_join=True)
            if invite_transport:
                evidence=net(guest,"entry-evidence")
                assert evidence==dict(primary=False,backup=True)
                assert net(guest,"verified-backup")
                report.setdefault("invitationTransport",{})[method]=evidence
                guest.cmd("offline")
                wait(lambda:net(guest,"entry-evidence"),lambda v:not any(v.values()),"profile transport stopped")
                guest.cmd("online")
                assert guest.cmd("unlock",password=passwords[guest.name])==ids[guest.name]
                guest.cmd("contact_home")
                wait(lambda:net(guest,"entry-evidence"),lambda v:v==evidence,"reconnect after unlocking",75)
                wait(lambda:guest.cmd("catalog_version"),lambda v:v>0,"restored signed catalog")
                wait(lambda:net(guest,"ping",addresses[inviter.name]),bool,"reachable inviter after restart",75)
                forwarded=guest.cmd("issue_link",qr=False)
                module=runpy.run_path(str(here.parent/"browser/tor-browser/linux/join_link.py"))
                candidates=module["decode"](forwarded)[-1]
                assert len(candidates)==1 and candidates[0].startswith("tls://11.250.179.2:")
                report["invitationTransport"][method].update(reconnected=True,verifiedPeersReshared=len(candidates))
            print("PASS "+guest.name+" -> "+inviter.name+" "+method+" joined, consent, signed callsigns and duplex audio",flush=True)
        report["onwardInvitationWithOriginalClientOffline"]=chain
        report["builds"]=parallel(nodes,lambda e:command(admins[e.name],["cat","/opt/altnet-browser/BUILD-SHA256"]).strip())
        assert len(set(report["builds"].values()))==1
        (out/"result.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--interface",default="enp0s8")
    p.add_argument("--routed",action="store_true",help="Разные подсети без multicast с точками входа дистрибутива")
    p.add_argument("--invite-peers", action="store_true", help="Чистый клиент получает точки входа из ссылки, первый адрес недоступен")
    p.add_argument("--via-new-member", action="store_true", help="Третьего участника приглашает второй при закрытом первом клиенте")
    p.add_argument("--filter-mesh", action="store_true", help="Проверить вызов с включёнными правилами внешнего доступа")
    args=p.parse_args()
    invited=args.invite_peers or args.via_new_member
    main(args.connections,args.out,args.interface,args.routed or invited,args.filter_mesh,invited,args.via_new_member)
