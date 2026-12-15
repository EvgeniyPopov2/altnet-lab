"""Сетевое обнаружение из пустого профиля и фактический отказ службы на node1."""
import json
from pathlib import Path
import runpy
import time

fast=runpy.run_path(str(Path(__file__).with_name("verify-fast-sync.py")))
air,parallel,wait=fast["air"],fast["parallel"],fast["wait_for"]
unit="altnet-meeting.service"


def verify(args,report,nodes,net,admins,ids,call,command):
    a,b,c=nodes
    endpoints=[a,b]
    def admin(node,*cmd):
        return command(admins[node.name],["sudo","-n",*cmd]).strip()
    def active(node):
        return admin(node,"systemctl","show","--value","-p","ActiveState",unit)
    if args.introduce_backup:assert net(c,"catalog-size")==1
    assert active(a)==active(b)=="active"
    previous={n:v["address"] for n,v in report["networks"].items()}
    baseline=parallel(nodes,lambda e:wait(lambda:e.cmd("catalog_version"),lambda rev:rev>0,"подписанный каталог на "+e.name,90))
    assert len(set(baseline.values()))==1
    report.update(coldStartCatalogVersions=baseline,staticDirectoryListVisible=False,initialTrustOnly=True)
    assert c.cmd("lock_account") and c.cmd("is_locked")
    wait(lambda:net(a,"probe",previous[c.name]),lambda ok:not ok,"служба контакта на node3 закрыта")
    parallel(endpoints,lambda e:net(e,"watch-directory"))
    stopped=False
    try:
        for phase in ("primary","failover"):
            out=args.out/phase
            out.mkdir()
            if phase=="failover":
                stopped=True
                admin(a,"systemctl","stop",unit)
                assert active(a)=="inactive" and active(b)=="active"
            before=parallel(endpoints,lambda e:net(e,"directory-counts"))
            new={e.name:net(e,"rotate") for e in (b,a)}
            assert len(set(new.values())|set(previous.values()))==5
            others={a.name:b.name,b.name:a.name}
            parallel(endpoints,lambda e:wait(lambda:net(e,"probe",new[others[e.name]]),bool,"новый маршрут на "+e.name,150))
            assert not any(parallel(endpoints,lambda e:net(e,"probe",previous[others[e.name]])).values())
            signs={a.name:"Маяк "+("после отказа" if stopped else "до отказа"),b.name:"Стриж "+("после отказа" if stopped else "до отказа")}
            parallel(endpoints,lambda e:e.cmd("rename_fast",name=air["names"][e.name],callsign=signs[e.name]))
            if stopped and args.introduce_backup:
                assert net(c,"catalog-size")==1
                wait(lambda:net(a,"directory-counts")[0],lambda value:value>before[a.name][0],"попытка обращения к отключённому основному узлу")
                assert all(e.cmd("catalog_version")==baseline[e.name] for e in endpoints)
                assert net(c,"catalog-add")
            start=time.monotonic()
            labels=parallel(endpoints,lambda e:wait(lambda:e.cmd("contact_labels"),lambda labels:signs[others[e.name]] in labels.get(ids[others[e.name]],""),"автоматическая замена подписанного адреса",180))
            elapsed=round(time.monotonic()-start,1)
            versions=parallel(endpoints,lambda e:e.cmd("catalog_version"))
            counters=parallel(endpoints,lambda e:net(e,"directory-counts"))
            i=1 if stopped else 0
            assert all(v[i]>before[n][i] for n,v in counters.items()),(before,counters)
            if stopped and args.introduce_backup:assert all(v>baseline[n] for n,v in versions.items())
            assert all(signs[others[n]] in labels[n][ids[others[n]]] for n in labels)
            assert not net(a,"probe",previous[c.name]) and c.cmd("is_locked")
            print("PASS",phase,"обнаружены новые адреса через подтверждённую службу",versions,flush=True)
            (out/"discovery.json").write_text(json.dumps(dict(versions=versions,old=previous,new=new,primaryService=active(a),backupService=active(b),
                               connectionAttemptsBefore=before,connectionAttemptsAfter=counters),indent=2),encoding="utf-8")
            result=call(a,b,net,new,ids,signs,out)
            assert active(a)==("inactive" if stopped else "active") and active(b)=="active"
            report[phase]=dict(result,catalogVersions=versions,primaryService=active(a),backupService=active(b),
                               secondsUntilContactLabels=elapsed,connectionAttemptsBefore=before,connectionAttemptsAfter=counters)
            previous.update(new)
            print("PASS",phase,"двусторонний звук и индикаторы говорящих",flush=True)
    finally:
        if stopped:
            admin(a,"systemctl","start",unit)
            assert active(a)=="active"
    report["primaryRestored"]=active(a)=="active"
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
