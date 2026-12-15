"""Три клиента с пустой сетевой конфигурацией AltNet и личными подтверждёнными контактами."""
import argparse
from contextlib import ExitStack
from itertools import combinations
import json
from pathlib import Path
import runpy
import secrets
import time
import wave

base=Path(__file__).resolve().parent
mesh=runpy.run_path(str(base/"verify-identity-mesh.py"))
room=runpy.run_path(str(base/"verify-voice-room.py"))
parallel=room["parallel"]
names={"node1":"Маяк","node2":"Стриж","node3":"Север"}
calls={n:"Эфир "+name for n,name in names.items()}

def wait(e,fn,timeout=28):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        s=e.cmd("airview")
        if fn(s):return s
        time.sleep(.16)
    raise AssertionError((e.name,s))
def click(e,selector):
    return e.cmd("airclick",selector=selector)
def action(e,op):
    return click(e,'[data-air-action="'+op+'"]')
def checked(e, expected):
    def predicate(s):
        states={p["name"].removesuffix(" · Вы"):p["speaking"] for p in s["people"]}
        return s["phase"]=="connected" and set(states)==set(calls.values()) and {k for k,v in states.items() if v}=={calls[n] for n in expected}
    return wait(e,predicate)
def run(args):
    args.out.mkdir(parents=True,exist_ok=False)
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    with ExitStack() as stack:
        nodes=[]
        for n in names:
            e=mesh["Endpoint"](n,{"authTimeout":45,**config[n]});nodes.append(e);stack.callback(e.close)
        parallel(nodes,lambda e:e.start(args.browser,contact_air=True))
        ids=parallel(nodes,lambda e:mesh["provision"](e,names[e.name],secrets.token_urlsafe(24)))
        cards=parallel(nodes,lambda e:e.cmd("export"))
        a,b,c=nodes
        def trust(e,other):
            assert e.cmd("trust",token=cards[other.name],expected=ids[other.name],wrong=ids[e.name])
        parallel([a,c],lambda e:trust(e,b if e==a else a))
        trust(a,c)
        print("PASS confirmed contacts, guests know only host",flush=True)
        a.cmd("open_contact",id=ids[b.name])
        def open_picker():
            click(a,"[data-air-invite-contact]")
            wait(a,lambda s:s["phase"]=="choose" and s["selected"]==[ids[b.name]])
        open_picker()
        action(a,"create")
        wait(a,lambda s:"недоступен" in s["text"])
        assert b.cmd("airview")["phase"]=="closed" and not b.cmd("has_capture")
        action(a,"leave")
        trust(b,a)
        open_picker()
        action(a,"create")
        wait(b,lambda s:s["phase"]=="invited" and calls["node1"] in s["text"])
        assert c.cmd("airview")["phase"]=="closed"
        assert not any(parallel(nodes,lambda e:e.cmd("has_capture")).values())
        action(b,"decline");wait(a,lambda s:"отклонено" in s["text"]);action(a,"leave")
        open_picker()
        action(a,"create")
        wait(b,lambda s:s["phase"]=="invited")
        action(a,"leave")
        wait(b,lambda s:s["phase"]=="closed")
        print("PASS unknown sender, selective delivery, decline, withdrawal, no capture before consent",flush=True)
        a.cmd("air_server")
        wait(a,lambda s:s["phase"]=="choose" and not s["selected"])
        click(a,'[data-air-contact="'+ids[b.name]+'"]')
        if args.extend:
            action(a,"create")
            wait(b,lambda s:s["phase"]=="invited")
            assert not b.cmd("has_capture")
            action(b,"accept")
            wait(a,lambda s:s["phase"]=="connected" and len(s["people"])==2)
            wait(b,lambda s:s["phase"]=="connected")
            before=a.cmd("air_routes")
            assert len(before)==1,before
            click(a,'[data-air-action="more"]')
        click(a,'[data-air-contact="'+ids["node3"]+'"]')
        action(a,"create")
        invites=parallel([b,c],lambda e:wait(e,lambda s:s["phase"]=="invited"))
        assert all(all(name in s["text"] for name in calls.values()) for s in invites.values())
        b.cmd("air_screen");b.copy("air.png",args.out/"invitation.png")
        if args.extend:
            assert a.cmd("has_capture") and b.cmd("has_capture") and not c.cmd("has_capture")
        else:
            assert not any(parallel(nodes,lambda e:e.cmd("has_capture")).values())
        parallel([b,c],lambda e:action(e,"accept"))
        parallel(nodes,lambda e:checked(e,[]))
        links=parallel(nodes,lambda e:e.cmd("air_routes"))
        assert all(len(v)==2 for v in links.values()),links
        if args.extend:assert all(links["node1"].get(p)==v for p,v in before.items())
        print("PASS actual signed callsigns, three direct mesh connections",flush=True)
        # Synthetic stationary tones identify each speaker. Noise suppression
        # deliberately attenuates these tones; its speech test uses recorded typing.
        parallel(nodes,lambda e:e.cmd("air_test_tones"))
        cases={}
        for count in (1,2):
            for senders in combinations(names,count):
                tx=[e for e in nodes if e.name in senders]
                tag="-".join(senders)
                parallel(nodes,lambda e:e.cmd("record"))
                parallel(tx,lambda e:e.cmd("play_room"))
                views=parallel(nodes,lambda e:checked(e,senders))
                if len(senders)==2:
                    witness=next(e for e in nodes if e not in tx)
                    witness.cmd("air_screen");witness.copy("air.png",args.out/(tag+"-on-"+witness.name+".png"))
                time.sleep(5)
                def capture(e):
                    e.cmd("measure")
                    tmp=args.out/(tag+"-"+e.name+".raw");e.copy("received.raw",tmp)
                    dest=tmp.with_suffix(".wav")
                    with wave.open(str(dest),"wb") as f:
                        f.setparams((1,2,16000,0,"NONE","not compressed"));f.writeframes(tmp.read_bytes())
                    tmp.unlink()
                    return room["check_sound"](dest,set(senders)-{e.name})
                audio=parallel(nodes,capture)
                parallel(tx,lambda e:e.cmd("stop"))
                parallel(nodes,lambda e:checked(e,[]))
                cases[tag]={"audio":audio,"speakers":{k:[p["name"] for p in v["people"] if p["speaking"]] for k,v in views.items()}}
                print("PASS",tag,flush=True)
        parallel(nodes,lambda e:action(e,"leave"))
        time.sleep(.8);assert not any(parallel(nodes,lambda e:e.cmd("has_capture")).values())
        (args.out/"result.json").write_text(json.dumps({"openedFromContactAndServer":True,"routes":links,"unknownSenderBlocked":True,"withdrawalObserved":True,"originalSocketPreserved":bool(args.extend),"addedWhileTalking":args.extend,"staticConfigurationHidden":True,"callsigns":calls,"selectiveDelivery":True,"declineWithoutCapture":True,"guestsDidNotNeedToTrustEachOther":True,"scenarios":cases,"captureReleased":True},ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("connections",type=Path);p.add_argument("out",type=Path)
    p.add_argument("--browser",default="/opt/altnet-browser/altnet-browser")
    p.add_argument("--extend",action="store_true",help="Add the third contact to an existing call")
    run(p.parse_args())
