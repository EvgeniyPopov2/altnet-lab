"""Три изолированных собственных устройства: подписанный roster и отзыв."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets

mesh=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))
CID_B="bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"
CID_C="bafybeihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku"

def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    overlays=json.loads(args.overlays.read_text(encoding="utf-8"))
    assert set(overlays)=={"node1","node2","node3"}
    args.out.mkdir(parents=True,exist_ok=False)
    report={"schema":"altnet-own-roster-manual-three-ubuntu-v1","syntheticProfiles":True,
            "manualEncryptedPackage":True,"automaticNetworkDelivery":False,"checks":{},"accepted":False}
    checks=report["checks"]
    with ExitStack() as stack:
        def connect(name,via=None):
            ep=mesh["Endpoint"](name,{"authTimeout":90,"bannerTimeout":60,**config[name]},via)
            stack.callback(ep.close);ep.start("/opt/altnet-browser/altnet-browser",overlay=overlays[name]);return ep
        a=connect("node1");p1,p2,p3=[secrets.token_urlsafe(24) for _ in range(3)]
        identity=mesh["provision"](a,"Основное",p1)
        b=connect("node2",a.ssh.get_transport() if config["node2"].get("privateHost") else None)
        req=b.cmd("enroll_request",deviceName="Второе",password=p2);a.cmd("persona",profile="fast")
        response=a.cmd("approve",request=req["request"],code=req["code"])
        assert b.cmd("finish",response=response,fingerprint=identity,password=p2)["fingerprint"]==identity
        aid=a.cmd("persona",profile="anon")["device"];bid=b.cmd("persona",profile="anon")["device"]
        b.cmd("reputation_set",profile="anon",cid=CID_B,label="Локальные данные B",mark="trusted")
        c=connect("node3",a.ssh.get_transport() if config["node3"].get("privateHost") else None)
        req=c.cmd("enroll_request",deviceName="Третье",password=p3);a.cmd("persona",profile="fast")
        response=a.cmd("approve",request=req["request"],code=req["code"])
        assert c.cmd("finish",response=response,fingerprint=identity,password=p3)["fingerprint"]==identity
        cid=c.cmd("persona",profile="anon")["device"]
        a.cmd("persona",profile="anon")
        packet=a.cmd("device_sync_create",profile="anon",device=bid)
        assert b.cmd("device_sync_receive",profile="anon",device=aid,packet=packet)
        devices=b.cmd("devices");assert any(d["id"]==cid and not d["revoked"] for d in devices)
        assert any(r["label"]=="Локальные данные B" for r in b.cmd("reputation_read",profile="anon"))
        checks["extensionPreservesLocalChanges"]=True
        print("этап: новое устройство подтверждено и локальные данные сохранены",flush=True)
        c.cmd("reputation_set",profile="anon",cid=CID_C,label="Получено от C",mark="caution")
        packet=c.cmd("device_sync_create",profile="anon",device=bid)
        assert b.cmd("device_sync_receive",profile="anon",device=cid,packet=packet)
        assert {"Локальные данные B","Получено от C"}.issubset({r["label"] for r in b.cmd("reputation_read",profile="anon")})
        # A also retains a signed event from C; only the separate roster packet
        # remains available after C is revoked, without erasing that history.
        packet=c.cmd("device_sync_create",profile="anon",device=aid)
        assert a.cmd("device_sync_receive",profile="anon",device=cid,packet=packet)
        checks["acceptedOldDeviceData"]=True
        a.cmd("persona",profile="anon");a.cmd("revoke",id=cid)
        packet=a.cmd("device_roster_create",profile="anon",device=bid)
        assert packet.startswith("alt-device-roster-v1.")
        outcome=b.cmd("device_sync_receive_may_defer",profile="anon",device=aid,packet=packet)
        assert outcome=="saved"
        b.cmd("persona",profile="anon");assert any(d["id"]==cid and d["revoked"] for d in b.cmd("devices"))
        assert {"Локальные данные B","Получено от C"}.issubset({r["label"] for r in b.cmd("reputation_read",profile="anon")})
        checks["revocationAppliedWithoutLosingPreviouslyAcceptedData"]=True
        b.cmd("restart");assert b.cmd("unlock",password=p2)==identity
        b.cmd("persona",profile="anon");assert any(d["id"]==cid and d["revoked"] for d in b.cmd("devices"))
        assert {"Локальные данные B","Получено от C"}.issubset({r["label"] for r in b.cmd("reputation_read",profile="anon")})
        checks["revocationAndDataSurviveRestart"]=True
        report["accepted"]=all(checks.values())
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("connections",type=Path);p.add_argument("overlays",type=Path);p.add_argument("out",type=Path)
    run(p.parse_args())
