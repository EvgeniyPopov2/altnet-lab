"""После сверки обычных карточек сменить оформление и передать его по Yggdrasil."""
import argparse,json,runpy,secrets,time
from pathlib import Path
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor

root=Path(__file__).resolve().parent
lab=runpy.run_path(str(root/'device-sync-stage.py'))
mesh=lab['mesh']
wait=runpy.run_path(str(root/'verify-reputation-network.py'))['wait']

def main(args):
    manifest=json.loads(args.manifest.read_text())
    config=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    assert not args.out.exists() and manifest['package']
    files={p:(root/p).read_bytes() for p in ('ubuntu-workspace.py','ubuntu-password-driver.py',
           'tor-native-ui.py','ubuntu-identity-guest.py','ubuntu-voice-room.py')}
    checks={}
    report=dict(installed=manifest['package'],testOnly=True,route="Yggdrasil",checks=checks,accepted=False)
    start=time.monotonic()
    def passed(key):
        checks[key]=round(time.monotonic()-start,2)
        print(key,checks[key],flush=True)
    try:
        with ExitStack() as stack,ThreadPoolExecutor(3) as pool:
            nodes=[]
            for name in ('node1','node2','node3'):
                ep=lab['DeviceEndpoint'](name,{**config[name],'authTimeout':80})
                stack.callback(ep.close)
                nodes.append(ep)
            a,b,c=nodes
            passwords=[secrets.token_urlsafe(27) for _ in nodes]
            def register(i):
                nodes[i].launch(files,installed=manifest,showcase_port=17938 if i==1 and args.open_site else None)
                return mesh["provision"](nodes[i],"Станция "+str(i+1),passwords[i])
            ids=list(pool.map(register,range(3)))
            assert len(set(ids))==3
            passed('nativeRegistration')
            cards=list(pool.map(lambda p:p.cmd("export"),nodes))
            def trust(i):
                for j in range(3):
                    if i!=j:
                        assert nodes[i].cmd("trust",token=cards[j],wrong=ids[i],expected=ids[j])
            list(pool.map(trust,range(3)))
            del cards
            passed('initialFingerprintExchange')
            for ep in (a,c):
                wait(lambda:ep.cmd("reputation_network_ready",contact=ids[1]),bool,"ready")
            def has(ep):
                return ep.cmd("has_showcase",id=ids[0],cid=args.cid)
            assert not has(b) and not has(c)
            assert a.cmd("edit_showcase",cid=args.cid)==ids[0]
            passed("primaryEditedWithoutChangingIdentity")
            def received(ep):
                wait(lambda:has(ep),bool,"updated contact through mesh",180)
            list(pool.map(received,[b,c]))
            passed("automaticSignedShowcaseBothContacts")
            def summary(mark):
                expected={k:int(k==mark) for k in ("trusted","caution","blocked")}
                assert b.cmd("reputation_network_summary",cid=args.cid)==expected
            def send(ep,label,mark,count,withdraw=False):
                if not withdraw:ep.cmd("reputation_set",profile="fast",cid=args.cid,label=label,mark=mark)
                assert ep.cmd("reputation_network_send",label=label,contact=ids[1],withdraw=withdraw)
                wait(lambda:b.cmd("reputation_network_count"),lambda v:v==count,"receipt")
                summary(mark)
            send(a,"Полевой атлас","trusted",1)
            passed("trusted")
            send(a,"Полевой атлас","caution",2)
            passed("revised")
            send(a,"Полевой атлас",None,3,True)
            passed("withdrawn")
            send(c,"Северный атлас","trusted",4)
            passed("thirdOwner")
            b.cmd("restart")
            assert b.cmd("unlock",password=passwords[1])==ids[1]
            assert has(b)
            assert b.cmd("reputation_network_count")==4
            summary("trusted")
            passed("retainedAfterRestart")
            if args.open_site:
                assert b.cmd("open_showcase",id=ids[0],cid=args.cid)
                passed("signedVoteAndVerifiedSiteFromCard")
        report['accepted']=True
    finally:
        with args.out.open('x') as f:json.dump(report,f,indent=2)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("connections","manifest","out"):parser.add_argument(arg,type=Path)
    parser.add_argument("--cid",default="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq")
    parser.add_argument("--open-site",action="store_true",help="Проверить также карточку с запущенным тестовым издателем node1")
    main(parser.parse_args())
