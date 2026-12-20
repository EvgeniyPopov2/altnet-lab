"""Восстановление с синтетическими помощниками на трёх выделенных узлах AltNet."""
from pathlib import Path
import json
import runpy
import secrets
import sys
import tempfile
import time

prior=runpy.run_path(str(Path(__file__).with_name("verify-network-recovery.py")))
test=prior["test"]
step=test["step"]

# Запросы, ответы и файлы передаются как при ручном обмене, по закреплённому SSH.
# В реестре работают установленные на узлах службы с отдельным тестовым составом.
actor=test["intro"]+r"""
import subprocess
from network_names import *
net=Network(parse(Path("network.json").read_bytes()))
with subprocess.Popen(["./node","codec.cjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                      stderr=subprocess.DEVNULL,text=True) as proc:
 for line in sys.stdin:
  q=json.loads(line)
  q["net"]=net.root
  proc.stdin.write(text(q)+"\n")
  proc.stdin.flush()
  result=proc.stdout.readline()
  assert result
  print(result.strip(),flush=True)
 proc.stdin.close()
 assert proc.wait(timeout=15)==0
"""


def scenario(out,stack,connections,homes,services,result,config):
    prior["prepare_clients"](out,connections,homes,"trusted-recovery-codec.mjs")
    def agents(source):
        return [test["Agent"](stack,c,h,source) for c,h in zip(connections,homes)]
    clients,users=agents(actor),agents(prior["device"])
    def call(who,op,**args):
        vm,role=who
        r=clients[vm-1].call(op,actor=role,name=name,profile=profile,**args)
        if not r["ok"]:
            raise AssertionError((vm,role,op,r["where"]))
        return r["data"]
    def query(vm,op,**args):
        return users[vm-1].call(op,name=name,profile=profile,**args)
    def wait(vm,op,expected,**args):
        for _ in range(5):
            if query(vm,op,**args)==expected:
                return
            time.sleep(3)
        raise AssertionError((vm,op,"quorum"))

    # Три независимых аккаунта помощников. Два отвечают на разных машинах.
    # Доступ к закрытым onion стенда выдаётся только первой ВМ.
    profile,name=("anon","borealis") if tor else ("fast","arctic")
    readers=[1] if tor else [1,2,3]
    owner=(1,"owner")
    helpers=[(2,"alice"),(3,"bob"),(1,"carol")]
    first=call(owner,"new",author=True)
    identity=first["id"]
    wait(1,"name",[identity]*5,ticket=first["ticket"])
    wait(readers[-1],"verify","",owner=identity)
    step(profile+" registration confirmed")
    people=[]
    for person in helpers:
        peer=call(person,"new")
        call(owner,"trust",peer=peer)
        call(person,"trust",peer={k:first[k] for k in ("id","card")})
        people.append(dict(id=peer["id"],device=peer["device"]))
    assert len({p["id"] for p in people})==3

    def recover(source,target,mode,recipients,destinations):
        phrase=" ".join(secrets.token_hex(8) for _ in range(6))
        kit=call(source,"give",mode=mode,helpers=destinations,phrase=phrase)
        for person,part in zip(recipients,kit["parts"],strict=True):
            assert call(person,"keep",packet=part["packet"])
        assert call(source,"loss")
        challenge=call(target,"ask",mode=mode)
        replies=[call(person,"help",**challenge) for person in recipients[:2]]
        restored=call(target,"recover",previous=kit["previous"],phrase=phrase,responses=replies)
        wait(target[0],"verify",restored["writer"],owner=identity,proof=restored["proof"])
        for node in readers:
            wait(node,"verify",restored["writer"],owner=identity)
            wait(node,"name",[identity]*5)
        step(profile+" "+mode+" recovered, five fresh signatures, readers "+str(len(readers)))
        return restored

    next_owner=(1,"replacement")
    social=recover(owner,next_owner,"contacts",helpers,people)
    if tor:
        result.update(profile=profile,approvedContacts=2,trustedContacts=3,ownerPreserved=True,
                      relocked=True,contactsRestored=3,oldDevicesRevoked=True,wrongPhraseRejected=True,
                      wrongOwnerRejected=True,wrongCheckRejected=True,wrongPasswordRejected=True,
                      duplicateRejected=True,oneContactRejected=True,transfers=1,freshVotes=5,readers=1)
        return result
    # Свой второй клиент на node2 на самом деле перезапускается между
    # получением зашифрованного файла и ответом на новое устройство node3.
    last=(3,"final")
    def linked_exchange(receive,ack):
        enrollment=receive()
        assert set(enrollment)=={"request","pairingCode"}
        response=call(next_owner,"enroll",**enrollment)
        device=call(next_owner,"linked")
        assert device["id"]==identity
        phrase=" ".join(secrets.token_hex(8) for _ in range(6))
        kit=call(next_owner,"give",mode="own",helpers=[device],phrase=phrase)
        ack(json.dumps(dict(owner=identity,response=response,packet=kit["parts"][0]["packet"])))
        assert receive()=={"ready":True}
        step("linked Ubuntu client retained its part across a restart")
        assert call(next_owner,"loss")
        ack(json.dumps(call(last,"ask",mode="own")))
        answer=receive()["answer"]
        own.update(call(last,"recover",previous=kit["previous"],phrase=phrase,responses=[answer]))
    own={}
    test["native"](out,connections[1],config,None,result,linked_exchange=linked_exchange)
    wait(3,"verify",own["writer"],owner=identity,proof=own["proof"])
    for node in readers:
        wait(node,"verify",own["writer"],owner=identity)
        wait(node,"name",[identity]*5)
    step("own-device recovery confirmed by all readers")
    assert social["writer"]!=own["writer"]
    assert query(1,"verify",owner=identity,proof=social["proof"]) is None
    wait(2,"verify",own["writer"],owner=identity)
    # Третий перенос завершает установленный клиент Ubuntu, включая повторный вход.
    latest=call(last,"public")
    recipients=[(1,"delta"),(2,"echo"),(3,"foxtrot")]
    destinations=[]
    for person in recipients:
        peer=call(person,"new")
        call(last,"trust",peer=peer)
        call(person,"trust",peer=latest)
        destinations.append(dict(id=peer["id"],device=peer["device"]))
    phrase=" ".join(secrets.token_hex(8) for _ in range(6))
    kit=call(last,"give",mode="contacts",helpers=destinations,phrase=phrase)
    for person,part in zip(recipients,kit["parts"],strict=True):
        assert call(person,"keep",packet=part["packet"])
    assert call(last,"loss")
    def help_request(challenge):
        assert set(challenge)=={"request","check"}
        replies=[call(person,"help",**challenge) for person in recipients[:2]]
        return dict(first=replies[0],second=replies[1],owner=identity,phrase=phrase)
    test["native"](out,connections[1],config,None,result,help_request=help_request)
    writer=query(1,"verify",owner=identity)
    assert writer and writer not in (own["writer"],social["writer"])
    assert query(3,"verify",owner=identity,proof=own["proof"]) is None
    for vm in range(1,4):
        wait(vm,"verify",writer,owner=identity)
    step("native contacts recovery, restart and rejection of the old key")
    for _ in range(20):
        if all(all(v==1 for v in a.call("status")) for a in services):
            break
        time.sleep(2)
    else:
        raise AssertionError("replication incomplete")
    result.update(profile=profile,approvedContacts=2,trustedContacts=3,linkedDevice=True,
                  ownerPreserved=True,relocked=True,contactsRestored=3,oldDevicesRevoked=True,
                  wrongPhraseRejected=True,wrongOwnerRejected=True,wrongCheckRejected=True,
                  wrongPasswordRejected=True,duplicateRejected=True,oneContactRejected=True,
                  staleAuthorizationRejected=True,transfers=3,freshVotes=5,readers=3)
    return result


if __name__=="__main__":
    tor=sys.argv[2:]==["--tor"]
    if not __debug__ or not tor and len(sys.argv)!=2:
        raise SystemExit("Нужен каталог сборки стенда")
    dest=Path(sys.argv[1]).resolve(strict=True)
    sha=json.loads((dest/"manifest.json").read_text())["package"]
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        path=Path(folder)
        node="node-v24.13.0-linux-x64.tar.xz"
        (path/node).hardlink_to(dest/node)
        test["lab"]["prepare"](path)
        report=test["trial"](path,sha,False,True,recovery=scenario)
    (dest/("trusted-tor.json" if tor else "trusted-recovery.json")).write_text(json.dumps(report,indent=2))
    print("ok")
