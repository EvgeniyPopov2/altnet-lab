"""После сверки обычных карточек сменить оформление и передать его по Yggdrasil."""
import argparse,base64,hashlib,json,runpy,secrets,time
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
                nodes[i].launch(files,installed=manifest,showcase_port=17938 if i==1 and args.open_site else None,
                                private_publisher=i==0 and bool(args.fast_copies))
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
            if args.fast_copies:
                car=args.fast_copies.read_bytes()
                assert hashlib.sha256(car).hexdigest()=="bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3"
                def status(ep):return ep.cmd("fast_status",cid=args.cid)
                for ep in (b,c):
                    row=status(ep)
                    assert not row["cached"] and not row["has"] and not row["automatic"]
                assert a.cmd("fast_publish",cid=args.cid,car=base64.b64encode(car).decode())
                assert c.cmd("fast_join")
                passed("optInFromNativePanel")
                def copied(row):
                    return row["has"] and row["automatic"] and row["used"]==len(car) and not row["cached"]
                wait(lambda:status(c),lambda row:copied(row) and row["stored"]==1,"verified automatic copy",180)
                wait(lambda:status(a),lambda row:row["copies"]==1,"distinct keeper",120)
                passed("oneVerifiedCopy")
                assert a.cmd("offline")
                c.cmd("restart")
                assert c.cmd("unlock",password=passwords[2])==ids[2]
                wait(lambda:c.cmd("reputation_network_ready",contact=ids[1]),bool,"keeper restarted")
                wait(lambda:status(c),copied,"copy retained")
                row=status(b)
                assert not row["cached"] and not row["has"] and not row["automatic"]
                passed("keeperRestartedAuthorOfflineReaderEmpty")
                assert b.cmd("open_showcase",id=ids[0],cid=args.cid)
                row=status(b)
                assert row["cached"] and not row["has"] and not row["automatic"]
                passed("readViaKeeperWithoutStaticRoute")
                assert b.cmd("return_to_card")
                passed("backToProfileWithoutRestart")
                b.cmd("restart")
                assert b.cmd("unlock",password=passwords[1])==ids[1]
                row=status(b)
                assert row["cached"] and not row["has"] and not row["automatic"]
                passed("readerRetainedOnlyCache")
                assert a.cmd("online")
                assert a.cmd("unlock",password=passwords[0])==ids[0]
                passed("authorSignedBackIn")
                wait(lambda:a.cmd("reputation_network_ready",contact=ids[1]),bool,"author back")
                assert b.cmd("fast_join")
                passed("readerOptedInAfterRestart")
                wait(lambda:status(b),lambda row:row["has"] and row["used"]==len(car) and row["stored"]==1,"second copy")
                wait(lambda:status(a),lambda row:row["copies"]==2 and row["relief"]==0,"two distinct keepers")
                passed("twoKeepersAfterAuthorRestart")
                # Резерв 1 ГиБ превышает объём временной ФС. Реальный диск не заполняется.
                for op,expected in (("fast_pressure",1),("fast_release",0)):
                    assert c.cmd(op)
                    wait(lambda:status(c),lambda row:copied(row) and row["reserve"]==expected*2**30,op)
                    wait(lambda:status(a),lambda row:row["copies"]==2 and row["relief"]==expected,"load report")
                    passed("pressureVisible" if expected else "reliefClearedBothCopiesRetained")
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
    method=parser.add_mutually_exclusive_group()
    method.add_argument("--fast-copies",type=Path,help="Архив atlas.car для проверки автоматических копий без статического маршрута")
    method.add_argument("--open-site",action="store_true",help="Проверить также карточку с запущенным тестовым издателем node1")
    main(parser.parse_args())
