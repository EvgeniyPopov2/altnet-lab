"""Три изолированные ВМ: ручной обмен шифрованными пакетами своих устройств."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import runpy
import secrets

mesh=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))
CID="bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"

def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    overlays=json.loads(args.overlays.read_text(encoding="utf-8"))
    assert set(overlays)=={"node1","node2","node3"}
    args.out.mkdir(parents=True,exist_ok=False)
    report={"schema":"altnet-own-device-manual-three-ubuntu-v1","syntheticProfiles":True,
            "manualEncryptedPackage":True,"automaticNetworkDelivery":False,"checks":{},"accepted":False}
    checks=report["checks"]
    with ExitStack() as stack:
        def connect(name,via=None):
            endpoint=mesh["Endpoint"](name,{"authTimeout":90,"bannerTimeout":60,**config[name]},via)
            stack.callback(endpoint.close)
            endpoint.start("/opt/altnet-browser/altnet-browser",overlay=overlays[name])
            return endpoint
        a=connect("node1")
        b=connect("node2",a.ssh.get_transport() if config["node2"].get("privateHost") else None)
        password1,password2,password3=[secrets.token_urlsafe(24) for _ in range(3)]
        id1=mesh["provision"](a,"Источник",password1)
        id2=mesh["provision"](b,"Контакт",password2)
        assert re.fullmatch(r"[a-f0-9]{64}",id1) and id1!=id2
        c=connect("node3",a.ssh.get_transport() if config["node3"].get("privateHost") else None)
        request=c.cmd("enroll_request",deviceName="Своё устройство",password=password3)
        a.cmd("persona",profile="fast")
        response=a.cmd("approve",request=request["request"],code=request["code"])
        assert c.cmd("finish",response=response,fingerprint=id1,password=password3)["fingerprint"]==id1
        own_a=a.cmd("persona",profile="anon");own_c=c.cmd("persona",profile="anon")
        assert own_a["fingerprint"]==own_c["fingerprint"] and own_a["device"]!=own_c["device"]
        contact=b.cmd("persona",profile="anon");card=b.cmd("export")
        a.cmd("persona",profile="anon")
        assert a.cmd("trust",token=card,expected=contact["fingerprint"],wrong=own_a["fingerprint"])
        rows=a.cmd("reputation_set",profile="anon",cid=CID,label="Первый вариант",mark="trusted")
        assert any(row["label"]=="Первый вариант" for row in rows)
        packet=a.cmd("device_sync_create",profile="anon",device=own_c["device"])
        assert packet.startswith("alt-device-sync-v2.") and "Первый вариант" not in packet and card not in packet
        assert c.cmd("device_sync_receive",profile="anon",device=own_a["device"],packet=packet)
        assert contact["fingerprint"] in c.cmd("contact_labels")
        assert any(row["label"]=="Первый вариант" for row in c.cmd("reputation_read",profile="anon"))
        checks["encryptedContactAndMarkToNewDevice"]=True
        print("PASS первый зашифрованный пакет",flush=True)
        rows=c.cmd("reputation_set",profile="anon",cid=CID,label="Ответное изменение",mark="caution")
        assert any(row["label"]=="Ответное изменение" for row in rows)
        reply=c.cmd("device_sync_create",profile="anon",device=own_a["device"])
        assert a.cmd("device_sync_receive",profile="anon",device=own_c["device"],packet=reply)
        assert any(row["label"]=="Ответное изменение" for row in a.cmd("reputation_read",profile="anon"))
        checks["bidirectionalChange"]=True
        assert a.cmd("reputation_delete",profile="anon",label="Ответное изменение")
        removed=a.cmd("device_sync_create",profile="anon",device=own_c["device"])
        assert c.cmd("device_sync_receive",profile="anon",device=own_a["device"],packet=removed)
        assert c.cmd("reputation_read",profile="anon")==[]
        assert c.cmd("device_sync_receive",profile="anon",device=own_a["device"],packet=packet)
        assert c.cmd("reputation_read",profile="anon")==[]
        checks["deletionSurvivesOldPacket"]=True
        c.cmd("restart");assert c.cmd("unlock",password=password3)==id1
        assert c.cmd("reputation_read",profile="anon")==[]
        c.cmd("persona",profile="anon")
        assert contact["fingerprint"] in c.cmd("contact_labels")
        checks["restartPreservesState"]=True
        report["accepted"]=all(checks.values())
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path);parser.add_argument("overlays",type=Path);parser.add_argument("out",type=Path)
    run(parser.parse_args())
