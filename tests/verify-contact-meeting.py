"""Две смены адреса Yggdrasil в изолированных сетях и встреча через третий проверенный контакт."""
import argparse
from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import runpy
import secrets
import shlex
import time

here=Path(__file__).resolve().parent
fast=runpy.run_path(str(here/"verify-fast-sync.py"))
air,mesh,parallel,wait=fast["air"],fast["mesh"],fast["parallel"],fast["wait_for"]


def command(ssh,args,source=None):
    inp,out,err=ssh.exec_command(shlex.join(args),timeout=70)
    if source:
        inp.write(source)
        inp.flush()
        inp.channel.shutdown_write()
    body=out.read().decode()
    issue=err.read().decode(errors="replace")
    if out.channel.recv_exit_status():raise RuntimeError("Ошибка подготовки сети: "+issue[-1000:])
    return body


def verify_call(a,b,net,new,ids,signs,out,from_join=False):
    peer={a.name:b.name,b.name:a.name}
    if from_join:
        air["click"](a,"[data-network-call]")
    else:
        a.cmd("air_server")
        if ids[b.name] not in a.cmd("airview")["selected"]:
            air["click"](a,'[data-air-contact="'+ids[b.name]+'"]')
        air["action"](a,"create")
    invite=air["wait"](b,lambda s:s["phase"]=="invited" and all(v in s["text"] for v in signs.values()))
    assert not b.cmd("has_capture")
    b.cmd("air_screen");b.copy("air.png",out/"invitation-node2.png")
    air["action"](b,"accept")
    parallel([a,b],lambda e:air["wait"](e,lambda s:s["phase"]=="connected" and len(s["people"])==2))
    media=parallel([a,b],lambda e:net(e,"media"))
    assert all(edges==[[new[n],new[peer[n]]]] for n,edges in media.items()),media
    measurements={}
    frequencies={"node1":"Hz440","node2":"Hz880","node3":"Hz1220"}
    for tx,rx in ((a,b),(b,a)):
        hz,other=frequencies[tx.name],frequencies[rx.name]
        rx.cmd("record");tx.cmd("play_room")
        air["wait"](rx,lambda s:any(p["name"]==signs[tx.name] and p["speaking"] for p in s["people"]))
        time.sleep(2)
        m=rx.cmd("measure");tx.cmd("stop")
        assert m[hz]>700 and m[hz]>5*m[other],m
        measurements[tx.name+"-"+rx.name]=m
    air["action"](a,"leave")
    if b.cmd("airview")["phase"]!="closed":air["action"](b,"leave")
    assert not any(parallel([a,b],lambda e:e.cmd("has_capture")).values())
    return dict(mediaSockets=media,signedCallsigns=signs,invitation=invite["text"],audio=measurements)


def main(args):
    cfg=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    args.out.mkdir(parents=True,exist_ok=False)
    ns="am"+secrets.token_hex(4)
    owner=secrets.token_hex(16)
    octet=str(1+secrets.randbelow(248))
    port=str(32000+secrets.randbelow(20000))
    fixture=(here/"meeting-network-guest.py").read_bytes()
    report={}
    with ExitStack() as stack:
        admins={}
        nodes=[]
        for name in air["names"]:
            config={"authTimeout":65,**cfg[name]}
            admins[name]=mesh["PinnedSSH"](config)
            stack.callback(lambda n=name:admins[n].close())
            endpoint=mesh["Endpoint"](name,config)
            stack.callback(endpoint.ssh.close)
            nodes.append(endpoint)
        a,b,c=nodes
        def net(e,op,*extra):
            return json.loads(command(admins[e.name],["sudo","-n","/usr/bin/python3","-I","-B","-",ns,owner,e.name[-1],octet,op,*extra],fixture))
        def host(e):
            rows=json.loads(command(admins[e.name],["ip","-j","-4","address","show","dev",args.lab_interface]))
            addr,=[v["local"] for v in rows[0]["addr_info"] if v["scope"]=="global"]
            return str(ipaddress.IPv4Address(addr))
        hosts=parallel(nodes,host)
        for e in nodes:stack.callback(net,e,"clean")
        old=parallel(nodes,lambda e:net(e,"setup",*(hosts[v.name] for v in nodes),port))
        if args.service_failover or args.network_invitation:net(a,"directory-wire")
        # Сначала запускаются слушатели, чтобы не ждать штатного таймера повторного подключения Yggdrasil.
        for e in reversed(nodes):old[e.name]["address"]=net(e,"start")
        report["networks"]=parallel(nodes,lambda e:net(e,"topology",old[nodes[(nodes.index(e)+1)%3].name]["subnet"]))
        assert all(not any(v[k] for k in ("defaultRoute","multicast","peerLanRoutable")) for v in report["networks"].values())
        assert len({v["subnet"] for v in report["networks"].values()})==3
        def mesh_up(e,targets):
            for dest in targets:
                wait(lambda:net(e,"ping",dest),bool,"маршрут Yggdrasil на "+e.name,135)
        parallel(nodes,lambda e:mesh_up(e,[old[v.name]["address"] for v in nodes if v!=e]))
        print("PASS three independent IPv4 subnets, multicast disabled, Yggdrasil reachable",flush=True)
        for e in nodes:stack.callback(e.close)
        if args.initial_browser and args.browser!="/opt/altnet-browser/altnet-browser":
            raise ValueError("Для проверки обновления требуется установленная итоговая сборка")
        fixture_membership=net(c,"catalog-create") if args.service_failover and args.introduce_backup else None
        parallel(nodes,lambda e:e.start(args.initial_browser or args.browser,contact_air=True,network_namespace=ns,
                                        meeting_directory=args.directory,meeting_network=args.service_failover or (args.network_invitation and e is c),network_fixture=fixture_membership))
        if args.service_failover:
            assert all(v==0 for v in parallel(nodes,lambda e:e.cmd("catalog_version")).values())
        passwords={e.name:secrets.token_urlsafe(24) for e in nodes}
        ids=parallel(nodes,lambda e:mesh["provision"](e,air["names"][e.name],passwords[e.name]))
        cards=parallel(nodes,lambda e:e.cmd("export"))
        for offset in (1,2):
            def trust(e):
                peer=nodes[(nodes.index(e)+offset)%3].name
                assert e.cmd("trust",token=cards[peer],expected=ids[peer],wrong=ids[e.name])
            parallel(nodes,trust)
        del cards
        print("PASS pairwise fingerprints confirmed once",flush=True)
        if args.network_invitation:
            scenario=runpy.run_path(str(here/"verify-network-invitation.py"))
            scenario["verify"](args,report,nodes,net,ids,passwords,verify_call)
            return
        if args.service_failover:
            scenario=runpy.run_path(str(here/"verify-directory-failover.py"))
            scenario["verify"](args,report,nodes,net,admins,ids,verify_call,command)
            return
        if args.directory:
            scenario=runpy.run_path(str(here/"verify-directory-voice.py"))
            scenario["verify"](args,report,nodes,net,admins,stack,ids,passwords,cfg,verify_call)
            return
        if args.keep_clients_open:
            assert not args.initial_browser
            c.cmd("offline")
        else:
            parallel(nodes,lambda e:e.cmd("offline"))
        if args.initial_browser:
            parallel(nodes,lambda e:e.cmd("use_installed_browser"))
            report["contactsPreservedAcrossUpgrade"]=True
        changed={e.name:net(e,"rotate") for e in (b,a)}
        new={**changed,c.name:old[c.name]["address"]}
        assert len(set(new.values())|{v["address"] for v in old.values()})==5
        report["newAddresses"]=new
        parallel(nodes,lambda e:mesh_up(e,[new[v.name] for v in nodes if v!=e]))
        def enter(e):
            e.cmd("online")
            assert e.cmd("unlock",password=passwords[e.name])==ids[e.name]
        if args.keep_clients_open:
            parallel([a,b],lambda e:wait(lambda:net(c,"probe",new[e.name]),bool,"активный клиент слушает новый адрес",45))
            report["clientsStayedOpenDuringAddressChange"]=True
        else:
            parallel([a,b],enter)
        if args.keep_clients_open:
            signs={e.name:air["calls"][e.name] for e in (a,b)}
        else:
            signs={a.name:"Маяк на востоке",b.name:"Стриж на западе"}
            parallel([a,b],lambda e:e.cmd("rename_fast",name=air["names"][e.name],callsign=signs[e.name]))
        peer={a.name:b.name,b.name:a.name}
        assert not any(parallel([a,b],lambda e:net(e,"probe",old[peer[e.name]]["address"])).values())
        assert not any(parallel([a,b],lambda e:net(e,"probe",new[c.name])).values())
        assert all(parallel([a,b],lambda e:net(e,"probe",new[peer[e.name]])).values())
        revisions=parallel([a,b],lambda e:e.cmd("account_revision"))
        time.sleep(8)
        if args.keep_clients_open:
            assert revisions==parallel([a,b],lambda e:e.cmd("account_revision"))
        else:
            before=parallel([a,b],lambda e:e.cmd("contact_labels"))
            assert all(signs[peer[n]] not in v[ids[peer[n]]] for n,v in before.items())
        print("PASS both old addresses unreachable, updated clients cannot discover each other with node3 closed",flush=True)
        threshold=int(command(admins[c.name],["date","+%s"]))+145
        enter(c)
        if args.keep_clients_open:
            after=parallel([a,b],lambda e:wait(lambda:e.cmd("account_revision"),lambda rev:rev>revisions[e.name],"автоматическая запись новой карточки",150))
            report["backgroundBookRevisions"]={"before":revisions,"after":after}
        else:
            parallel([a,b],lambda e:wait(lambda:e.cmd("contact_labels"),lambda v:signs[peer[e.name]] in v.get(ids[peer[e.name]],""),"поиск через node3: "+e.name,150))
        matches=wait(lambda:c.cmd("meeting_count",after=threshold),lambda v:v>=1,"совпадение меток на node3")
        report["matchedSlotsOnNode3"]=matches
        c.cmd("offline")
        assert not net(a,"probe",new[c.name])
        print("PASS encrypted rendezvous matched at node3, signed peer cards refreshed, intermediary client stopped",flush=True)
        report.update(verify_call(a,b,net,new,ids,signs,args.out),initialTrustOnly=True,
                      oldAddressesUnreachable=True,mediatorOfflineDuringVoice=True)
        (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print("PASS direct voice on the new addresses, duplex audio, callsigns and microphone consent",flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path);parser.add_argument("out",type=Path)
    parser.add_argument("--directory",action="store_true",help="Проверить независимую службу встречи")
    parser.add_argument("--network-invitation",action="store_true",help="Вход двух новых участников через персональное приглашение и прямой звонок")
    parser.add_argument("--service-failover",action="store_true",help="Проверить автоматический каталог и остановить основную службу на время звонка")
    parser.add_argument("--introduce-backup",action="store_true",help="Опубликовать резерв после отказа основной в отдельном тестовом каталоге")
    parser.add_argument("--save-node3",help="UUID node3 в VirtualBox для проверки полной недоступности ВМ")
    parser.add_argument("--vboxmanage",default="VBoxManage")
    parser.add_argument("--keep-clients-open",action="store_true",help="Поменять адреса при открытых клиентах")
    parser.add_argument("--lab-interface",default="enp0s8")
    parser.add_argument("--initial-browser",help="Прежняя версия для первоначального знакомства в тестовых профилях")
    parser.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    main(parser.parse_args())

