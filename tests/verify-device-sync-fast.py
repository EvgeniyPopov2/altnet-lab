"""Три изолированных клиента: автообмен своих устройств по Yggdrasil."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets
import time

mesh=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))
CID="bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"

def wait(fn,predicate,label,timeout=300):
    end=time.monotonic()+timeout;last=None
    while time.monotonic()<end:
        try:
            last=fn()
            if predicate(last):return last
        except (RuntimeError,TimeoutError):pass
        time.sleep(2)
    raise AssertionError(label+": "+str(last)[:200])

def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    installed=json.loads(args.installed_manifest.read_text()) if getattr(args,"installed_manifest",None) else None
    native=runpy.run_path(str(Path(__file__).with_name("device-sync-stage.py"))) if installed or getattr(args,"dist",None) else None
    if installed:
        files={k:Path(__file__).with_name(k).read_bytes() for k in (
            "ubuntu-workspace.py","ubuntu-password-driver.py","tor-native-ui.py","ubuntu-identity-guest.py","ubuntu-voice-room.py")}
    elif native:
        files=native["bundle"](args.dist)
    else:
        overlays=json.loads(args.overlays.read_text(encoding="utf-8"))
        assert set(overlays)=={"node1","node2","node3"}
    args.out.mkdir(parents=True,exist_ok=False)
    report={"schema":"altnet-own-device-auto-three-ubuntu-v1","syntheticProfiles":True,"network":"Yggdrasil",
            "separatePacketAndTransportKeys":True,"checks":{},"accepted":False}
    checks=report["checks"]
    with ExitStack() as stack:
        def connect(name,via=None):
            ep=(native["DeviceEndpoint"] if native else mesh["Endpoint"])(name,{"authTimeout":90,"bannerTimeout":60,**config[name]},via)
            stack.callback(ep.close);ep.ssh.get_transport().set_keepalive(15)
            if native:
                ep.launch(files,installed=installed)
                report["buildSha256"]=installed["package"] if installed else ep.stage.hashes["omni.ja"]
            else:ep.start("/opt/altnet-browser/altnet-browser",contact_air=True,overlay=overlays[name])
            return ep
        a=connect("node1");b=connect("node2",a.ssh.get_transport() if config["node2"].get("privateHost") else None)
        p1,p2,p3=[secrets.token_urlsafe(24) for _ in range(3)]
        if installed:p3=p1
        id1=mesh["provision"](a,"Источник",p1);id2=mesh["provision"](b,"Общий контакт",p2)
        print("этап: два профиля созданы",flush=True)
        if installed:
            assert b.cmd("linked_quick",password=p2,pin=str(100000+secrets.randbelow(900000)))==id2
            checks["nativePinRejectResumeLockPassword"]=True
            print("PIN, полная блокировка и возврат по паролю проверены",flush=True)
        card1=a.cmd("export");card2=b.cmd("export")
        assert a.cmd("trust",token=card2,expected=id2,wrong=id1)
        assert b.cmd("trust",token=card1,expected=id1,wrong=id2)
        a.cmd("reputation_set",profile="fast",cid=CID,label="Исходная",mark="trusted")
        c=connect("node3",a.ssh.get_transport() if config["node3"].get("privateHost") else None)
        request=c.cmd("enroll_request",deviceName="Второе устройство",password=p3,qr=bool(native))
        a.cmd("persona",profile="fast")
        if native:
            response=a.cmd("approve",images=request["images"],code=request["code"])
            assert c.cmd("finish",images=response,fingerprint=id1,password=p3)["fingerprint"]==id1
            report["pngFrames"]=[len(request["images"]),len(response)]
            checks["pairingFromReversedPngFrames"]=True
        else:
            response=a.cmd("approve",request=request["request"],code=request["code"])
            assert c.cmd("finish",response=response,fingerprint=id1,password=p3)["fingerprint"]==id1
        print("этап: второе устройство подключено",flush=True)
        own_a=a.cmd("persona",profile="fast");own_c=c.cmd("persona",profile="fast")
        assert own_a["device"]!=own_c["device"]
        # Relay must know both authenticated devices; each still uses its own key.
        new_card=a.cmd("export");assert b.cmd("trust",token=new_card,expected=id1,wrong=id2)
        if installed:
            assert a.cmd("linked_enable") and c.cmd("linked_enable")
        assert a.cmd("device_sync_auto",enabled=True);assert c.cmd("device_sync_auto",enabled=True)
        print("этап: автоматический обмен включён",flush=True)
        wait(lambda:a.cmd("device_sync_auto_status",device=own_c["device"]),lambda s:s.get("route")=="connected","маршрут node1-node3")
        wait(lambda:c.cmd("device_sync_auto_status",device=own_a["device"]),lambda s:s.get("route")=="connected","обратный маршрут")
        checks["discoveredThroughAuthenticatedRelay"]=True
        print("этап: маршрут найден через Yggdrasil",flush=True)
        # Identical separately signed initial books must not make a false conflict.
        wait(lambda:a.cmd("device_sync_auto_status",device=own_c["device"]),lambda s:s.get("state")=="accepted","первая доставка")
        if installed:
            for ep in (a,c):wait(lambda:ep.cmd("linked_notice"),bool,"уведомление о входе",90)
            checks["bothLoginAlerts"]=True
        assert a.cmd("device_sync_conflicts")==0 and c.cmd("device_sync_conflicts")==0
        checks["identicalBaselineNoFalseConflict"]=True
        print("этап: исходные данные доставлены",flush=True)
        a.cmd("reputation_set",profile="fast",cid=CID,label="Изменение с первого",mark="caution")
        wait(lambda:c.cmd("reputation_read",profile="fast"),lambda rows:any(r["label"]=="Изменение с первого" for r in rows),"автоматическая доставка на node3")
        c.cmd("reputation_set",profile="fast",cid=CID,label="Ответ со второго",mark="trusted")
        wait(lambda:a.cmd("reputation_read",profile="fast"),lambda rows:any(r["label"]=="Ответ со второго" for r in rows),"ответ на node1")
        checks["bidirectionalAutomaticChange"]=True
        print("этап: изменения доставлены в обе стороны",flush=True)
        assert c.cmd("offline")
        a.cmd("reputation_set",profile="fast",cid=CID,label="Пока устройство выключено",mark="caution")
        wait(lambda:a.cmd("device_sync_auto_status",device=own_c["device"]),lambda s:s.get("state")=="pending","очередь офлайн")
        assert c.cmd("online");assert c.cmd("unlock",password=p3)==id1
        wait(lambda:c.cmd("reputation_read",profile="fast"),lambda rows:any(r["label"]=="Пока устройство выключено" for r in rows),"получение после входа")
        if installed:
            wait(lambda:a.cmd("linked_notice"),bool,"уведомление при возвращении",90)
        checks["offlineQueueAndReturn"]=True
        print("этап: офлайн и возвращение",flush=True)
        c.cmd("restart");assert c.cmd("unlock",password=p3)==id1
        assert any(r["label"]=="Пока устройство выключено" for r in c.cmd("reputation_read",profile="fast"))
        if installed:
            wait(lambda:a.cmd("linked_notice"),bool,"уведомление после перезапуска",100)
            checks["repeatUnlockNotification"]=True
        checks["restartPreservesState"]=True
        print("этап: перезапуск проверен",flush=True)
        # Stop both automatic routes before making independent edits.
        assert a.cmd("device_sync_auto",enabled=False);assert c.cmd("device_sync_auto",enabled=False)
        a.cmd("reputation_set",profile="fast",cid=CID,label="Ветка первого",mark="trusted")
        c.cmd("reputation_set",profile="fast",cid=CID,label="Ветка второго",mark="blocked")
        assert a.cmd("device_sync_auto",enabled=True);assert c.cmd("device_sync_auto",enabled=True)
        wait(lambda:a.cmd("device_sync_conflicts"),lambda n:n>0,"конфликт node1")
        wait(lambda:c.cmd("device_sync_conflicts"),lambda n:n>0,"конфликт node3")
        assert any(r["label"]=="Ветка первого" for r in a.cmd("reputation_read",profile="fast"))
        assert any(r["label"]=="Ветка второго" for r in c.cmd("reputation_read",profile="fast"))
        checks["concurrentEditsPreservedAsConflict"]=True
        assert a.cmd("device_sync_resolve")
        wait(lambda:c.cmd("reputation_read",profile="fast"),lambda rows:any(r["label"]=="Ветка первого" for r in rows),"передача выбранного варианта")
        wait(lambda:c.cmd("device_sync_conflicts"),lambda n:n==0,"разрешение конфликта на втором устройстве")
        checks["explicitConflictResolutionDelivered"]=True
        print("этап: выбор пользователя доставлен",flush=True)
        if native:
            assert c.cmd("offline")
            a.cmd("persona",profile="fast")
            assert any(d["id"]==own_c["device"] and d["revoked"] for d in a.cmd("revoke",id=own_c["device"],both=bool(installed)))
            updated=a.cmd("export")
            b.cmd("persona",profile="fast")
            assert b.cmd("trust",token=updated,expected=id1,wrong=id2)
            assert any("Отозвано" in text for text in b.cmd("peer_devices",id=id1))
            a.cmd("restart")
            assert a.cmd("unlock",password=p1)==id1
            assert any(d["id"]==own_c["device"] and d["revoked"] for d in a.cmd("devices"))
            assert any(r["label"]=="Ветка первого" for r in a.cmd("reputation_read",profile="fast"))
            checks["revocationVisibleToContactAndSurvivesRestart"]=True
            print("этап: отзыв и повторный вход проверены",flush=True)
        report["accepted"]=all(checks.values())
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections",type=Path);p.add_argument("overlays",type=Path,nargs="?");p.add_argument("out",type=Path)
    p.add_argument("--dist",type=Path,help="Fresh UI build for isolated QR and native sync acceptance")
    p.add_argument("--installed-manifest",type=Path)
    run(p.parse_args())
