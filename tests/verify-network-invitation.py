"""Реальный вход двух быстрых профилей по приглашению и звонок из окна подтверждения."""
from pathlib import Path
import json
import runpy
import time

fast=runpy.run_path(str(Path(__file__).with_name("verify-fast-sync.py")))
air,wait,parallel=fast["air"],fast["wait_for"],fast["parallel"]


def verify(args,report,nodes,net,ids,passwords,call):
    a,b,c=nodes
    wait(lambda:c.cmd("catalog_version"),lambda n:n>0,"загрузка каталога первоначальным участником")
    initial=parallel(nodes,lambda e:e.cmd("network_storage"))
    issuer,=initial[c.name]["issuers"]
    for e in (a,b):
        assert initial[e.name]==dict(issuers=[],localMemberships=0,adminConfiguration=False)
    assert initial[c.name]["adminConfiguration"]
    report["initial"]=initial
    def invite(sender,guest):
        notice=sender.cmd("network_card",contact=ids[guest.name])
        assert "Приглашение подготовлено" in notice,notice
        ui=wait(lambda:guest.cmd("network_ui"),lambda v:v.get("sender")==ids[sender.name],"получение приглашения",120)
        assert ui["issuer"]==issuer and not guest.cmd("has_capture")
        assert not guest.cmd("network_storage")["issuers"]
        air["click"](guest,"[data-network-join]")
        wait(lambda:guest.cmd("network_ui"),lambda v:v["joined"],"подтверждение вступления")
        actual=guest.cmd("network_storage")
        assert actual==dict(issuers=[issuer],localMemberships=1,adminConfiguration=False)
        assert not guest.cmd("has_capture")
        print("PASS",sender.name,"->",guest.name,"приглашение принято и ключ подтверждён",flush=True)
    invite(c,b)
    assert not a.cmd("network_ui").get("sender") and not a.cmd("network_storage")["issuers"]
    # Приглашённый участник может пригласить следующего. Сохраняем очередь на время отсутствия адресата.
    a.cmd("offline")
    notice=b.cmd("network_card",contact=ids[a.name])
    assert "Приглашение подготовлено" in notice,notice
    a.cmd("online")
    assert a.cmd("unlock",password=passwords[a.name])==ids[a.name]
    arrived=wait(lambda:a.cmd("network_ui"),lambda v:v.get("sender")==ids[b.name],"доставка после возвращения",150)
    assert arrived["issuer"]==issuer and not a.cmd("network_storage")["issuers"]
    a.cmd("air_screen");a.copy("air.png",args.out/"network-invitation.png")
    air["click"](a,"[data-network-join]")
    wait(lambda:a.cmd("network_ui"),lambda v:v["joined"],"вход по приглашению")
    assert a.cmd("network_storage")==dict(issuers=[issuer],localMemberships=1,adminConfiguration=False)
    assert not any(parallel([a,b],lambda e:e.cmd("has_capture")).values())
    addresses={n:v["address"] for n,v in report["networks"].items()}
    signs={e.name:air["calls"][e.name] for e in (a,b)}
    out=args.out/"first-call";out.mkdir()
    report["firstCall"]=call(a,b,net,addresses,ids,signs,out,from_join=True)
    print("PASS звонок непосредственно после входа, звук и индикаторы в обе стороны",flush=True)
    c.cmd("lock_account")
    parallel([a,b],lambda e:e.cmd("offline"))
    changed={e.name:net(e,"rotate") for e in (b,a)}
    assert len(set(changed.values())|set(addresses.values()))==5
    wait(lambda:net(a,"ping",changed[b.name]),bool,"новые маршруты Yggdrasil",120)
    def reopen(e):
        e.cmd("online")
        assert e.cmd("unlock",password=passwords[e.name])==ids[e.name]
        assert e.cmd("network_storage")==dict(issuers=[issuer],localMemberships=1,adminConfiguration=False)
        e.cmd("rename_fast",name=air["names"][e.name],callsign=signs[e.name]+" снова")
    parallel([a,b],reopen)
    assert not net(a,"probe",addresses[c.name]) and not net(a,"probe",addresses[b.name]) and not net(b,"probe",addresses[a.name])
    others={a.name:b,b.name:a}
    signs={k:v+" снова" for k,v in signs.items()}
    parallel([a,b],lambda e:wait(lambda:e.cmd("contact_labels"),lambda rows:signs[others[e.name].name] in rows.get(ids[others[e.name].name],""),"обновление адреса через унаследованный каталог",180))
    out=args.out/"reconnected";out.mkdir()
    report["reconnectedCall"]=call(a,b,net,changed,ids,signs,out)
    report["final"]=parallel(nodes,lambda e:e.cmd("network_storage"))
    report.update(issuer=issuer,originalInviterLocked=c.cmd("is_locked"),singleContactVerification=True,offlineInvitationDelivered=True)
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print("PASS профиль приглашённого сохранил сеть после перезапуска и смены адресов",flush=True)
