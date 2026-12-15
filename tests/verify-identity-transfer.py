"""Verify an isolated UI enrollment and restart across the three Ubuntu nodes."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import runpy
import secrets


mesh=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))
CID="bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4"
MARKS={"fast":("Материал для быстрого профиля","Осторожно"),
       "anon":("Материал для анонимного профиля","Доверяю")}


def verify_marks(endpoint, profile):
    rows=endpoint.cmd("reputation_read",profile=profile)
    title,mark=MARKS[profile]
    assert len(rows)==1 and rows[0]["label"]==title and rows[0]["mark"]==mark
    assert CID in rows[0]["detail"]


def verify_contact(endpoint, profile, expected):
    endpoint.cmd("persona",profile=profile)
    labels=endpoint.cmd("contact_labels")
    assert expected in labels


def run(args):
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    overlays=json.loads(args.overlays.read_text(encoding="utf-8"))
    assert set(overlays)=={"node1","node2","node3"}
    report={"schema":"altnet-identity-transfer-three-ubuntu-v1","accepted":False,
            "isolatedSyntheticIdentities":True,"checks":{}}
    checks=report["checks"]
    args.out.mkdir(parents=True,exist_ok=False)
    with ExitStack() as stack:
        def connect(name, via=None):
            ep=mesh["Endpoint"](name,{"authTimeout":45,**config[name]},via)
            stack.callback(ep.close)
            ep.start("/opt/altnet-browser/altnet-browser",overlay=overlays[name])
            return ep
        a=connect("node1")
        b=connect("node2",a.ssh.get_transport() if config["node2"].get("privateHost") else None)
        p1,p2,p3=[secrets.token_urlsafe(24) for _ in range(3)]
        id1=mesh["provision"](a,"Источник",p1)
        id2=mesh["provision"](b,"Контакт",p2)
        assert re.fullmatch(r"[a-f0-9]{64}",id1) and id1!=id2
        fast_card=b.cmd("export")
        assert a.cmd("trust",token=fast_card,expected=id2,wrong=id1)
        other=b.cmd("persona",profile="anon")
        anon_card=b.cmd("export")
        a_anon=a.cmd("persona",profile="anon")
        assert a.cmd("trust",token=anon_card,expected=other["fingerprint"],wrong=a_anon["fingerprint"])
        assert a.cmd("storage_split_check",stage="capture")
        for profile in ("anon","fast"):
            label,mark=MARKS[profile]
            rows=a.cmd("reputation_set",profile=profile,cid=CID,label=label,
                       mark="caution" if mark=="Осторожно" else "trusted")
            assert len(rows)==1 and rows[0]["label"]==label and rows[0]["mark"]==mark, (profile,rows)
        assert a.cmd("storage_split_check",stage="compare")
        checks["splitCiphertextsPreserveContactBook"]=True
        checks["sourceContactsAndSeparatedMarks"]=True
        print("PASS исходные контакты и раздельные отметки",flush=True)
        c=connect("node3",a.ssh.get_transport() if config["node3"].get("privateHost") else None)
        request=c.cmd("enroll_request",deviceName="Новое устройство",password=p3)
        assert set(request)=={"request","code"}
        assert request["request"].startswith("alt-enroll-v2.")
        assert re.fullmatch(r"[a-f0-9]{64}",request["code"])
        assert request["code"] not in request["request"]
        checks["separateHighEntropySecretAndEncryptedRequest"]=True
        a.cmd("persona",profile="fast")
        response=a.cmd("approve",request=request["request"],code=request["code"])
        assert response.startswith("alt-approved-v2.")
        assert request["code"] not in response
        assert all(text not in response for text,_ in MARKS.values()) and fast_card not in response
        checks["encryptedResponse"]=True
        finished=c.cmd("finish",response=response,fingerprint=id1,password=p3)
        assert finished["fingerprint"]==id1
        for profile,contact in (("fast",id2),("anon",other["fingerprint"])):
            verify_contact(c,profile,contact)
            verify_marks(c,profile)
        before={p:c.cmd("persona",profile=p) for p in ("anon","fast")}
        checks["enrollmentContactsAndMarks"]=True
        print("PASS перенос контактов и отметок на node3",flush=True)
        c.cmd("restart")
        assert c.cmd("reject_password",password=secrets.token_urlsafe(24))
        assert c.cmd("unlock",password=p3)==id1
        for profile,contact in (("fast",id2),("anon",other["fingerprint"])):
            verify_contact(c,profile,contact)
            verify_marks(c,profile)
            after=c.cmd("persona",profile=profile)
            assert before[profile]["pid"]!=after["pid"]
            assert all(before[profile][key]==after[key] for key in ("profile","fingerprint","device"))
        checks["restartContactsMarksAndIdentity"]=True
        checks["wrongPasswordRejected"]=True
        report["accepted"]=True
        print("PASS повторный вход и сохранность после перезапуска",flush=True)
    (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("overlays",type=Path)
    parser.add_argument("out",type=Path)
    run(parser.parse_args())
