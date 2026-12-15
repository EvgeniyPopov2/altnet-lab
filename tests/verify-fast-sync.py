"""Настоящие быстрые профили на трёх ВМ: старые карточки, вход в живой Эфир и отложенное уведомление."""
import argparse
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
import secrets
import time

air=runpy.run_path(str(Path(__file__).with_name("verify-contact-air.py")))
mesh,parallel,action,click=air["mesh"],air["parallel"],air["action"],air["click"]

def wait_for(fn,test,description,timeout=105):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        result=fn()
        if test(result):return result
        time.sleep(.6)
    raise AssertionError((description,result))

def legacy(card):
    prefix="alt://contact/v1/"
    raw=card.removeprefix(prefix)
    obj=json.loads(base64.urlsafe_b64decode(raw+"="*(-len(raw)%4)))
    assert isinstance(obj,dict) and obj.get("air")
    return prefix+base64.urlsafe_b64encode(json.dumps(obj["chain"],separators=(",",":")).encode()).decode().rstrip("=")

def main(args):
    args.out.mkdir(parents=True,exist_ok=False)
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    names=air["names"]
    with ExitStack() as stack:
        nodes=[mesh["Endpoint"](n,{"authTimeout":60,**config[n]}) for n in names]
        for e in nodes:stack.callback(e.close)
        parallel(nodes,lambda e:e.start(args.browser,contact_air=True))
        passwords={e.name:secrets.token_urlsafe(24) for e in nodes}
        ids=parallel(nodes,lambda e:mesh["provision"](e,names[e.name],passwords[e.name]))
        cards=parallel(nodes,lambda e:legacy(e.cmd("export")))
        a,b,c=nodes
        for offset in (1,2):
            def trust(e):
                other=nodes[(nodes.index(e)+offset)%3]
                assert e.cmd("trust",token=cards[other.name],expected=ids[other.name],wrong=ids[e.name])
            parallel(nodes,trust)
        print("PASS first trust using only legacy cards without addresses",flush=True)
        sign="Маяк семь"
        a.cmd("rename_fast",name="Маяк",callsign=sign)
        parallel([b,c],lambda e:wait_for(lambda:e.cmd("contact_labels"),lambda v:sign in v.get(ids["node1"],""),"обновление позывного на "+e.name))
        print("PASS automatic signed callsign update on both contacts",flush=True)
        initial=a.cmd("qa_certificate")
        short=a.cmd("expire_qa_certificate")
        assert initial["validWeek"] and not short["validWeek"]
        renewed=wait_for(lambda:a.cmd("qa_certificate"),lambda v:v["validWeek"] and v["hash"] not in (initial["hash"],short["hash"]),"автоматическое продление сертификата")
        print("PASS native device certificate renewed while account remained open",flush=True)
        def enter(e):
            e.cmd("online")
            assert e.cmd("unlock",password=passwords[e.name])==ids[e.name]
        b.cmd("offline")
        def invite():
            a.cmd("air_server")
            click(a,'[data-air-contact="'+ids[b.name]+'"]')
            air["wait"](a,lambda s:s["selected"]==[ids[b.name]])
            action(a,"create")
            air["wait"](a,lambda s:"в очереди" in s["text"])
        invite()
        enter(b)
        invitation=air["wait"](b,lambda s:s["phase"]=="invited" and sign in s["text"])
        assert not b.cmd("has_capture")
        action(b,"accept")
        parallel([a,b],lambda e:air["wait"](e,lambda s:s["phase"]=="connected" and len(s["people"])==2))
        sockets=parallel([a,b],lambda e:e.cmd("air_routes"))
        c.cmd("rename_fast",name="Север",callsign="Ветер")
        time.sleep(7)
        assert parallel([a,b],lambda e:e.cmd("air_routes"))==sockets
        action(a,"leave")
        if b.cmd("airview")["phase"]!="closed":action(b,"leave")
        parallel([a,b],lambda e:e.cmd("contact_home"))
        parallel([a,b],lambda e:wait_for(lambda:e.cmd("contact_labels"),lambda v:"Ветер" in v.get(ids["node3"],""),"обновление после звонка"))
        print("PASS third contact renamed during call; both original media sockets preserved",flush=True)
        print("PASS offline guest returns, receives live invitation and explicitly joins",flush=True)
        assert not b.cmd("missed")
        b.cmd("offline")
        before=c.cmd("mail_counts").get("relay",0)
        invite()
        action(a,"leave")
        wait_for(lambda:c.cmd("mail_counts"),lambda v:v.get("relay",0)>before,"зашифрованное приглашение сохранено третьим участником")
        a.cmd("offline")
        c.cmd("offline")
        enter(c)
        enter(b)
        first=wait_for(lambda:b.cmd("missed"),lambda v:len(v)==1 and sign in v[0],"доставка через третьего участника")
        assert not b.cmd("has_capture")
        assert b.cmd("airview")["phase"]=="closed"
        b.cmd("air_screen");b.copy("air.png",args.out/"missed-node2.png")
        b.cmd("offline");enter(b)
        assert wait_for(lambda:b.cmd("missed"),bool,"сохранение уведомления")==first
        click(b,"[data-air-read]")
        wait_for(lambda:b.cmd("missed"),lambda v:not v,"прочитано")
        b.cmd("offline");enter(b)
        wait_for(lambda:b.cmd("mail_counts"),lambda v:v.get("seen",0)>=2,"сохранение прочитанного")
        time.sleep(4)
        assert b.cmd("missed")==[] and not b.cmd("has_capture")
        print("PASS sender offline, relay restarted, missed invitation persisted, acknowledged once",flush=True)
        report={"legacyCardsWithoutEndpoints":True,"autoUpdatedOn":["node2","node3"],"callsign":sign,"liveInvitation":invitation["text"],
                "certificateRenewed":renewed["hash"]!=initial["hash"],"preservedMediaSockets":sockets,
                "joinedAfterReconnect":True,"senderOfflineAtDelivery":True,"relayRestarted":True,"relay":"node3","recipient":"node2",
                "missed":first,"unreadSurvivedRestart":True,"readSurvivedRestart":True,"noCaptureBeforeAcceptance":True}
        (args.out/"result.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("connections",type=Path);p.add_argument("out",type=Path)
    p.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    main(p.parse_args())

