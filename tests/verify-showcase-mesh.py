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
    movies=[]
    if args.movie and not args.large:
        import subprocess
        movies=json.loads(subprocess.check_output(["node","tests/movie-fixture.mjs"]+(["--encode"] if args.encode else ["--vp9"] if args.video_hub else [])+(["--stream-hd"] if args.stream_hd else []),cwd=root.parent/"ui/altnet-ui",timeout=60))
        if not args.encode:
            clean_root=subprocess.check_output(["node","tests/movie-clean-root.mjs"],input=json.dumps(movies).encode(),
                cwd=root.parent/"ui/altnet-ui",timeout=60).decode()
    if args.progressive:
        import subprocess
        fixture=["node","tests/showcase-media.mjs"]
        if args.stream_video:fixture.append("--stream")
        if args.keeper_album:fixture.append("--album")
        if args.playback_cut:fixture.append("--continuity")
        header,media=subprocess.check_output(fixture,cwd=root.parent/"ui/altnet-ui",timeout=60).split(b"\n",1)
        small,large=(8,24) if args.keeper_album else (1,3)
        assert len(header)==59 and small*1024**2<len(media)<large*1024**2
        args.cid=header.decode("ascii")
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
                                private_publisher=i==0 and bool(args.fast_copies or args.progressive))
                return mesh["provision"](nodes[i],"Станция "+str(i+1),passwords[i])
            ids=list(pool.map(register,range(3)))
            assert len(set(ids))==3
            passed('nativeRegistration')
            cards=list(pool.map(lambda p:p.cmd("export"),nodes))
            def trust(i):
                for j in range(3):
                    if i!=j and not (args.neighbors and {i,j}=={0,2}):
                        assert nodes[i].cmd("trust",token=cards[j],wrong=ids[i],expected=ids[j])
            list(pool.map(trust,range(3)))
            del cards
            passed('initialFingerprintExchange')
            for ep in (a,c):
                wait(lambda:ep.cmd("reputation_network_ready",contact=ids[1]),bool,"ready")
            def transfer_file(ep,task,index=0):
                in_channel=args.channels and task not in ("keep","held","volunteer","trust-copy")
                assert ep.cmd("offline_files",task=task,peer=ids[index],helper="auto" if args.auto_custody else devices[2],count=file_count,channel=in_channel)
                passed(ep.name+"-"+task)
            def check_files(channel):
                transfer=transfer_file
                transfer(a,"send",1)
                if not args.auto_custody:transfer(c,"keep")
                transfer(a,"proof",1)
                a.cmd("offline")
                passed("senderClosed")
                c.cmd("restart")
                assert c.cmd("unlock",password=passwords[2])==ids[2]
                wait(lambda:c.cmd("reputation_network_ready",contact=ids[1]),bool,"хранитель")
                transfer(c,"held")
                if channel:
                    transfer(b,"receive")
                else:
                    transfer(b,"paused")
                    b.cmd("restart")
                    assert b.cmd("unlock",password=passwords[1])==ids[1]
                    wait(lambda:b.cmd("reputation_network_ready",contact=ids[2]),bool,"получатель")
                    transfer(b,"resume")
                report.update(accepted=True,bytes=file_count*12+1,sourceOffline=True,channel=channel,automatic=args.auto_custody,stream=args.stream_attachment)
            if args.offline_files:
                devices=[next(d["id"] for d in ep.cmd("devices") if d["own"] and not d["revoked"]) for ep in nodes]
                file_count=5700000 if args.stream_attachment else 5592404 if args.large_attachment else 68000 if args.channels else 920000
                if args.auto_custody:
                    transfer_file(c,"volunteer")
                    transfer_file(a,"trust-copy",2)
                    transfer_file(b,"trust-copy",2)
                if not args.channels:
                    check_files(False)
                    return
            if args.attachments:
                devices=[next(d["id"] for d in ep.cmd("devices") if d["own"] and not d["revoked"]) for ep in nodes]
                def transfer(endpoint,task,index=0):
                    result=endpoint.cmd("attachments",task=task,peer=ids[index]+"/"+devices[index])
                    passed(endpoint.name+"-"+task)
                    return result
                assert transfer(a,"send",1)
                assert transfer(c,"outside")
                count=transfer(b,"pause")
                b.cmd("restart")
                assert b.cmd("unlock",password=passwords[1])==ids[1]
                wait(lambda:b.cmd("reputation_network_ready",contact=ids[0]),bool,"после перезапуска")
                assert count==transfer(b,"resume")
                assert transfer(a,"stop",1)
                assert transfer(c,"send",0) and transfer(a,"receive",2)
                assert transfer(c,"block")
                wait(lambda:c.cmd("reputation_network_ready",contact=ids[1]),bool,"оставшийся контакт")
                assert transfer(a,"denied",2)
                report.update(accepted=True,retainedParts=count,parts=5,bytes=816001,autoResumed=True,blocked=True)
                return
            if args.resources:
                def metrics(ep):return ep.cmd("network_meter")["resources"]
                samples=[wait(lambda:metrics(ep),lambda r:r and r["cpu"] is not None and r["free"] is not None,"замеры ресурсов",30) for ep in nodes]
                for r in samples:
                    assert r["ram"]>0 and 0<=r["available"]<=r["ram"] and r["cores"]>0
                    assert r["weak"]==(r["ram"]<=4096 or r["cores"]<=2)==("eco" in r["flags"])
                    assert not r["weak"] or 0<r["limit"]<=512
                passed("automaticEconomyByHardware")
                peak=b.cmd("pressure_cpu")
                assert peak["cpu"]>=85 and peak["limit"]>0
                recovered=wait(lambda:metrics(b),lambda r:"cpu" not in r["flags"] and not r["hold"],"восстановление CPU",40)
                report["cpuProtection"]=dict(baseline=samples,peak=peak,normal=recovered)
                passed("cpuSlowdownAndRecovery")
            def has(ep):
                return ep.cmd("has_showcase",id=ids[0],cid=args.cid,hub=args.video_hub)
            if args.neighbors:
                assert a.cmd("fast_unknown",known=ids[1],other=ids[2])
                assert c.cmd("fast_unknown",known=ids[1],other=ids[0])
                passed("onlyEdges12And23")
            if args.movie:
                def publish(ep):
                    assert ep.cmd("fast_join")
                    return ep.cmd("movie_publish",movies=movies,encode=args.encode,large=args.large)
                if args.mirror:
                    publication=publish(a)
                    if args.large:
                        args.cid=publication["cid"]
                        report["movieBytes"]=publication["size"]
                        assert report["movieBytes"]>64*1024**2
                        passed("largeWebM")
                        print("WebM bytes",report["movieBytes"],flush=True)
                        a.cmd("restart")
                        assert a.cmd("unlock",password=passwords[0])==ids[0]
                        wait(lambda:a.cmd("reputation_network_ready",contact=ids[1]),bool,"издатель снова доступен")
                        passed("publisherRestarted")
                    else:args.cid=publication
                    assert c.cmd("fast_join")
                    passed("onePublisher")
                    if args.encode:passed("oneMP4To360p720p1080p")
                else:
                    args.cid,copy=list(pool.map(publish,[a,c]))
                    assert args.cid==copy and len(copy)==59
                    passed("twoPublishersSameIndex")
                if not args.large and not args.encode:
                    assert args.cid==clean_root
                    passed("matchedTagFreeVolumes")
            assert not has(b) and (args.neighbors or not has(c))
            assert a.cmd("edit_showcase",cid=args.cid,hub=args.video_hub)==ids[0]
            passed("primaryEditedWithoutChangingIdentity")
            def received(ep):
                wait(lambda:has(ep),bool,"updated contact through mesh",180)
            list(pool.map(received,[b] if args.neighbors else [b,c]))
            passed("signedShowcaseOnlyAtHelper" if args.neighbors else "automaticSignedShowcaseBothContacts")
            if args.mirror:
                # Только адрес из подписанной карточки. Файлы переданы лишь node1.
                if args.large:
                    progress=c.cmd("movie_mirror",cid=args.cid,interrupt=True)
                    assert 0<progress["present"]<progress["total"] and progress["total"]>=9
                    report["stopped"]=progress
                    if args.resources:
                        usage=c.cmd("network_meter")["budget"]["received"]
                        report["firstVolume"]=dict(present=progress["present"],received=usage)
                        assert usage>=progress["present"]*8388608
                    print("Verified volumes",progress,flush=True)
                    passed("stoppedAfterVerifiedParts")
                    if args.network_center:
                        def meter(ep):return ep.cmd("network_meter")
                        def air(ep,phase):
                            wait(lambda:ep.cmd("airview"),lambda row:row["phase"]==phase,"Эфир "+phase,55)
                        def action(ep,op):
                            ep.cmd("airclick",selector='[data-air-action="'+op+'"]')
                        a.cmd("air_server")
                        air(a,"choose")
                        a.cmd("airclick",selector='[data-air-contact="'+ids[2]+'"]')
                        action(a,"create")
                        air(c,"invited")
                        action(c,"accept")
                        for ep in (a,c):
                            air(ep,"connected")
                            assert meter(ep)["call"]
                        time.sleep(1.5)
                        before=[meter(a)["outgoing"],meter(c)["incoming"]]
                        assert min(before)>0 and not meter(b)["call"]
                        time.sleep(4)
                        assert before==[meter(a)["outgoing"],meter(c)["incoming"]]
                        assert all(meter(ep)["call"] for ep in (a,c))
                        report["voicePriority"]=dict(before=before,seconds=4)
                        passed("bothDirectionsQuietDuringCall")
                        # Комната поддерживает несколько участников. Оба покидают её явно.
                        action(a,"leave")
                        if c.cmd("airview")["phase"]!="closed":action(c,"leave")
                        wait(lambda:meter(a),lambda row:not row["call"],"выход отправителя",15)
                        wait(lambda:meter(c),lambda row:not row["call"],"выход получателя",15)
                        wait(lambda:meter(c),lambda row:not row["call"] and row["incoming"]>before[1],"автопродолжение после выхода",60)
                        assert not meter(a)["call"] and meter(a)["outgoing"]>before[0]
                        passed("automaticResumeAfterCall")
                        if args.resources:
                            assert c.cmd("fast_pressure")
                            critical=wait(lambda:meter(c),lambda row:row["resources"]["full"],"пауза приёма при нехватке места",22)
                            # Показания и очередь опрашиваются независимо, раз в пять секунд.
                            # Засекаем остановку в самой очереди и проверяем отсутствие трафика.
                            started=time.monotonic()
                            wait(lambda:meter(c),lambda row:row["resources"]["full"] and row["queueState"]=="paused","автопауза очереди",7)
                            delay=round(time.monotonic()-started,2)
                            time.sleep(1)
                            stalled=meter(c)
                            time.sleep(3)
                            check=meter(c)
                            assert check["incoming"]==stalled["incoming"] and not stalled["paused"]
                            assert check["resources"]["full"] and check["queueState"]=="paused"
                            assert c.cmd("fast_release")
                            normal=wait(lambda:meter(c),lambda row:not row["resources"]["full"] and row["incoming"]>stalled["incoming"],"продолжение после возврата места",55)
                            report["diskProtection"]=dict(low=critical["resources"],normal=normal["resources"],queueDelay=delay,bytesAfter=normal["incoming"]-stalled["incoming"])
                            passed("resumeAfterReserveReleased")
                        share=a.cmd("network_control",action="sharing",paused=True)
                        assert share["outgoing"]>0 and meter(a)["muted"]
                        time.sleep(1.5)
                        frozen=meter(a)["outgoing"]
                        time.sleep(2)
                        assert frozen==meter(a)["outgoing"]
                        received=c.cmd("network_control",action="hours",paused=True)
                        assert received["incoming"]>0 and meter(c)["scheduled"] and not meter(c)["paused"]
                        a.cmd("network_control",action="sharing",paused=False)
                        assert not meter(a)["muted"]
                        report["graphBytes"]=[share["outgoing"],received["incoming"]]
                        passed("scheduleAndIndependentUploadPause")
                        if args.resources:
                            c.cmd("network_control",action="budget",mode="normal",limit=1)
                            budget=meter(c)["budget"]
                            assert budget["blocked"] and budget["received"]>=8*1024**2 and budget["mode"]=="normal"
                            assert meter(a)["budget"]["sent"]>0 and not meter(a)["budget"]["blocked"]
                    c.cmd("restart")
                    assert c.cmd("unlock",password=passwords[2])==ids[2]
                    wait(lambda:c.cmd("reputation_network_ready",contact=ids[0]),bool,"контакт доступен")
                    if args.network_center:
                        assert meter(c)["scheduled"] and not meter(c)["paused"]
                        before=meter(c)["incoming"]
                        time.sleep(3)
                        assert meter(c)["incoming"]==before
                        c.cmd("network_control",action="hours",paused=False)
                        passed("scheduleHeldAcrossRestart")
                        if args.resources:
                            assert meter(c)["budget"]==budget and not meter(c)["scheduled"]
                            time.sleep(3)
                            assert meter(c)["incoming"]==before
                            c.cmd("network_control",action="budget",mode="normal",limit=0)
                            assert not meter(c)["budget"]["blocked"]
                            passed("monthHeldAcrossRestart")
                    result=c.cmd("movie_resume",cid=args.cid)
                    assert result["same"] and progress["present"]<=result["count"]<progress["total"]
                    assert result["bytes"]>0 and 0<progress["speed"]<=2048*1024
                    if args.network_center and args.resources:
                        row=meter(c)
                        assert row["budget"]["received"]>budget["received"] and "eco" not in row["resources"]["flags"]
                        report["monthly"]=dict(before=budget,after=row["budget"])
                        passed("monthlyResumeAndEcoOverride")
                    report["receivedAfterRestart"]=result["bytes"]
                    passed("pauseRateLimitAndAutomaticStart")
                    report["reusedVolumes"]=result["count"]
                    passed("resumedAfterProcessRestart")
                else:assert c.cmd("movie_mirror",cid=args.cid)==args.cid
                passed("mirrorByLinkWithoutInputFiles")
            def summary(mark):
                expected={k:int(k==mark) for k in ("trusted","caution","blocked")}
                assert b.cmd("reputation_network_summary",cid=args.cid)==expected
            def send(ep,label,mark,count,withdraw=False):
                if not withdraw:ep.cmd("reputation_set",profile="fast",cid=args.cid,label=label,mark=mark)
                assert ep.cmd("reputation_network_send",label=label,contact=ids[1],withdraw=withdraw)
                wait(lambda:b.cmd("reputation_network_count"),lambda v:v==count,"receipt")
                summary(mark)
            if args.video_hub:
                assert c.cmd("video_hub",cid=args.cid,task="listed")
                passed("signedChannelOnKeeper")
                report["view"]=b.cmd("video_hub",cid=args.cid,task="start")
                passed("subscribedSavedAndPlayed")
                if args.communities:
                    assert a.cmd("community",cid=args.cid,task="announce")
                    passed("ownerAnnounced")
                    assert c.cmd("community",cid=args.cid,task="leave")
                    passed("previewJoinedAndLeft")
                    assert b.cmd("community",cid=args.cid,task="join")
                    passed("joinedAndLocatedOwnersMovie")
                    if args.channels:
                        assert a.cmd("community",cid=args.cid,task="grant",peer=ids[1])
                        passed("invitedOneDevice")
                        assert b.cmd("community",cid=args.cid,task="received")
                        assert c.cmd("community",cid=args.cid,task="outside")
                        passed("writerFilteredAndThirdExcluded")
                        if args.offline_files:
                            check_files(True)
                            return
                b.cmd("restart")
                assert b.cmd("unlock",password=passwords[1])==ids[1]
                report["resumed"]=b.cmd("video_hub",cid=args.cid,task="resume")
                assert abs(report["resumed"]["fromSeconds"]-report["view"]["pausedSeconds"])<.35
                passed("subscriptionAndProgressAfterRestart")
                if args.communities:
                    assert b.cmd("community",cid=args.cid,task="reopen")
                    passed("communityAfterRestart")
                    if args.channels:
                        assert b.cmd("community",cid=args.cid,task="restored")
                        passed("channelsAfterRestart")
                        wait(lambda:b.cmd("reputation_network_ready",contact=ids[0]),bool,"ready")
                        assert b.cmd("community",cid=args.cid,task="reply")
                        assert a.cmd("community",cid=args.cid,task="review")
                        passed("approvedWriterMessage")
                        if args.group:
                            def group(endpoint,task,peer=None):
                                assert endpoint.cmd("community",cid=args.cid,task=task,peer=peer)
                                passed("chat-"+task+"-"+str(nodes.index(endpoint)+1))
                            group(a,"mesh2" if args.keepers else "live2",ids[1])
                            group(b,"connect")
                            group(a,"mesh3" if args.keepers else "live3",ids[2])
                            group(c,"connect")
                            if args.keepers:
                                for ep in (b,c):group(ep,"volunteer")
                                for ep in (b,c):group(ep,"paired")
                            group(a,"speak1")
                            group(b,"speak2")
                            group(c,"speak3")
                            for ep in nodes:group(ep,"see-all")
                            a.cmd("restart")
                            assert a.cmd("is_locked")
                            if args.keepers:group(b,"checkpoint")
                            group(b,"offline2")
                            if args.keepers:
                                group(c,"direct2")
                                group(b,"rollback")
                                b.cmd("restart")
                                assert b.cmd("is_locked")
                                group(c,"answer3")
                                assert b.cmd("unlock",password=passwords[1])==ids[1]
                                group(b,"direct3")
                                group(b,"recover")
                                assert a.cmd("is_locked")
                                passed("twoWayAndHistoryWithOwnerLocked")
                            assert a.cmd("unlock",password=passwords[0])==ids[0]
                            for ep in nodes:group(ep,"see-return")
                            if args.keepers:
                                for ep in nodes:group(ep,"reconciled")
                        assert a.cmd("community",cid=args.cid,task="revoke",peer=ids[1])
                        assert b.cmd("community",cid=args.cid,task="revoked")
                        passed("accessRevoked")
                        if args.group:
                            group(a,"after-revoke")
                            group(c,"see-final")
                            if args.keepers:group(c,"no-pair")
                            group(b,"revoked")
                    assert a.cmd("community",cid=args.cid,task="withdraw")
                    assert b.cmd("community",cid=args.cid,task="removed")
                    passed("withdrawnByOwner")
                report["accepted"]=True
                return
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
            if args.stream_hd:
                monitor=runpy.run_path(str(root/'ubuntu-workspace.py'))
                b.stdin.write(json.dumps(dict(op="open_showcase",id=ids[0],cid=args.cid,
                                              movie=True,encode=True,playback=True,fixedHD=args.fixed_hd))+"\n")
                b.stdin.flush()
                def receive(ep):
                    row=json.loads(ep.stdout.readline())
                    if "error" in row:raise RuntimeError(row["error"][:160])
                    return row
                assert receive(b)=={"playing":True}
                start_play=time.monotonic()
                if args.fixed_hd:
                    passed("manualFullHDRequested")
                    m=receive(b)["ok"]
                    m.pop("series")
                    report["playback"]=m
                    report["dualReads"]=b.cmd("movie_sources")
                    print(m,flush=True)
                    assert m["manual"] and m["options"]==4 and report["dualReads"]>0
                    assert m["counts"].get("1080",0)>850 and m["heights"][-1][1]==1080
                    monitor["check_playback"](m)
                    passed("manualFullHDWithAudio")
                    report["accepted"]=True
                    return
                passed("autoVideoPlaying")
                # Не предполагаем, что зеркало продолжает выдачу после первых
                # запросов. Выбираем участника с наибольшим объёмом за окно.
                def sent(ep):return ep.cmd("fast_status",cid=args.cid)["sent"]
                base=[sent(ep) for ep in (a,c)]
                time.sleep(6)
                sizes=[sent(ep)-old for ep,old in zip((a,c),base)]
                target,other=(a,c) if sizes[0]>=sizes[1] else (c,a)
                report["cutSelection"]=dict(bytes=sizes,selected=target.name)
                print(report["cutSelection"],flush=True)
                target.stdin.write(json.dumps(dict(op="fast_cut_range",playback=True))+"\n")
                target.stdin.flush()
                assert receive(target)=={"armed":True}
                verdict=json.loads(target.stdout.readline())
                if "ok" not in verdict:
                    trial=receive(b)["ok"]
                    trial.pop("series")
                    report["uncutPlayback"]=trial
                    raise RuntimeError("Выбранный хранитель не передавал данные в момент проверки")
                delta=verdict["ok"]
                cut=time.monotonic()-start_play
                passed("keeperDisconnected")
                before=sent(other)
                m=monitor["continuity"](receive(b)["ok"],cut)
                report["playback"]=m
                report["dualReads"]=b.cmd("movie_sources")
                report["transport"]=dict(chargedDelta=delta,afterCut=sent(other)-before)
                print(m,report["transport"],flush=True)
                assert delta>=96*1024 and report["transport"]["afterCut"]>256*1024 and report["dualReads"]>0
                monitor["check_auto_video"](m)
                monitor["check_continuity"](m)
                assert m["counts"].get("1080",0)>24
                passed("autoFullHDWithAudio")
                report["accepted"]=True
                return
            if args.movie:
                assert b.cmd("open_showcase",id=ids[0],cid=args.cid,movie=True,encode=args.encode,large=args.large)
                passed("largePlaybackThenSeek73" if args.large else "playLowThenSeekHigh")
                wait(lambda:b.cmd("movie_sources"),lambda n:n>0,"two simultaneous sources",45)
                report["dualReads"]=b.cmd("movie_sources")
                passed("differentBlocksFromTwoOwners")
            if args.keeper_rate:
                # node1 — автор, node3 — первый доброволец. Сначала node2 читает
                # сайт без своей копии, затем тоже становится хранителем.
                def status(ep):return ep.cmd("fast_status",cid=args.cid)
                def copied(row):
                    return row["has"] and row["automatic"] and row["used"]==len(media) and row["stored"]==1
                report["bytes"]=len(media)
                report["receipts"]=[]
                def confirm(ep,count):
                    assert a.cmd("fast_status",cid=args.cid)["rendered"]==count-1
                    assert ep.cmd("fast_join")
                    started=time.monotonic()
                    saved=None
                    while time.monotonic()-started<120:
                        if saved is None and copied(status(ep)):saved=time.monotonic()
                        row=status(a)
                        if row["rendered"]==count and row["copies"]==count and saved is not None:
                            report["receipts"].append(dict(keeper=ep.name,storedSeconds=round(saved-started,3),
                                displayLagSeconds=round(time.monotonic()-saved,3)))
                            print(report["receipts"][-1],flush=True)
                            return
                        time.sleep(.25)
                    raise TimeoutError("automatic copy confirmation")
                assert a.cmd("fast_publish",cid=args.cid,car=base64.b64encode(media).decode(),
                             generated=hashlib.sha256(media).hexdigest(),album=args.keeper_album)
                wait(lambda:status(a),lambda row:row["published"],"author")
                assert a.cmd("fast_watch")
                confirm(c,1)
                passed("firstReceiptInOpenPanel")
                assert not status(b)["has"] and not status(b)["cached"]
                if args.playback_cut:
                    # Две независимые закреплённые копии исключают случай, когда
                    # читатель выбирает только автора и хранитель ничего не передаёт.
                    confirm(b,2)
                    assert not status(a)["cached"] and not status(a)["has"]
                    assert b.cmd("edit_showcase",cid=args.cid)==ids[1]
                    wait(lambda:a.cmd("has_showcase",id=ids[1],cid=args.cid),bool,"карточка второго хранителя",120)
                    passed("twoKeepersReady")
                    monitor=runpy.run_path(str(root/'ubuntu-workspace.py'))
                    a.stdin.write(json.dumps(dict(op="open_demand",id=ids[1],cid=args.cid,
                                                  progressive=True,playback=True))+"\n")
                    a.stdin.flush()
                    def packet(ep):
                        row=json.loads(ep.stdout.readline())
                        if "error" in row:raise RuntimeError(row["error"][:160])
                        return row
                    assert packet(a)=={"playing":True}
                    seen=time.monotonic()
                    passed("videoPlaying")
                    time.sleep(6)
                    c.stdin.write(json.dumps(dict(op="fast_cut_range",playback=True))+"\n")
                    c.stdin.flush()
                    assert packet(c)=={"armed":True}
                    delta=packet(c)["ok"]
                    at=time.monotonic()-seen
                    passed("keeperDisconnected")
                    sent=status(b)["sent"]
                    report["playback"]=monitor["continuity"](packet(a)["ok"],at)
                    report["transport"]=dict(chargedDelta=delta,afterCut=status(b)["sent"]-sent)
                    print(report["playback"],report["transport"],flush=True)
                    assert delta>=96*1024 and report["transport"]["afterCut"]>256*1024
                    monitor["check_continuity"](report["playback"])
                    passed("playbackContinued")
                    report["accepted"]=True
                    return
                assert b.cmd("open_showcase",id=ids[0],cid=args.cid,progressive=True,streaming=True,measure=True)
                played=wait(lambda:status(b),lambda row:row["samples"]>=2,"real media measurements",20)
                report["playback"]={key:played[key] for key in ("samples","choices","best","other")}
                passed("progressivePhotosVideoAndTwoSeeks")
                assert b.cmd("return_to_card")
                confirm(b,2)
                passed("secondReceiptInOpenPanel")
                # Прочитать те же проверенные блоки с двух независимых копий.
                # Автор локально публикует архив, но не имеет закреплённой копии.
                from keeper_sample import sample
                blocks,size,digest=sample(media,args.cid)
                before=[status(ep)["sent"] for ep in (b,c)]
                assert a.cmd("fast_measure",cid=args.cid,ids=blocks[:2])>=2*65536
                wait(lambda:status(a),lambda row:row["dual"]>0 and row["samples"]>=2,"split from both holders",20)
                for i in range(24):
                    assert a.cmd("fast_measure",cid=args.cid,ids=[blocks[i%len(blocks)]])>=65536
                    if i>=5 and status(a)["choices"]>0:break
                row=wait(lambda:status(a),lambda r:r["comparison"] and r["choices"]>0,"holder selected by speed",12)
                report["comparison"]={key:row[key] for key in ("samples","choices","best","other","dual")}
                report["served"]=[status(ep)["sent"]-old for ep,old in zip((b,c),before)]
                assert all(n>0 for n in report["served"]) and row["best"]>row["other"]>0
                assert all(copied(status(ep)) for ep in (b,c))
                passed("twoKeepersComparedByVerifiedTransfer")
                if args.adaptive:
                    count=len(blocks)
                    prior=row["parallel"]
                    started=time.monotonic()
                    answer=a.cmd("fast_batch",cid=args.cid,ids=blocks)
                    elapsed=round(time.monotonic()-started,3)
                    assert answer==[size,digest]
                    updated=wait(lambda:status(a),lambda r:r["parallel"]==prior+count,"split range",15)
                    split=updated["split"]
                    assert sum(split)==count and min(split)>0
                    report["adaptive"]=dict(blocks=count,bytes=size,split=split,seconds=elapsed,
                        reassigned=updated["reassigned"],digestMatched=True)
                    passed("verifiedRangeFromTwoKeepers")
                    # Оставляем второй экземпляр на диске, но просим снять с него нагрузку.
                    assert c.cmd("fast_pressure")
                    wait(lambda:status(a),lambda r:r["relief"]==1,"relief",40)
                    previous=status(c)["sent"]
                    assert a.cmd("fast_batch",cid=args.cid,ids=blocks)==[size,digest]
                    assert status(a)["parallel"]==prior+count and status(c)["sent"]==previous
                    assert c.cmd("fast_release")
                    wait(lambda:status(a),lambda r:r["relief"]==0,"relief cleared",40)
                    passed("completeRangeWithOnlyOneAvailableKeeper")
                    if args.interrupt:
                        # Перекрываем передачу на node3 во время следующей выборки.
                        # Данные и хеш получаем из одной операции клиента на node1.
                        old=status(a)["reassigned"]
                        c.stdin.write(json.dumps({"op":"fast_cut_range"})+"\n")
                        c.stdin.flush()
                        assert json.loads(c.stdout.readline())=={"armed":True}
                        started=time.monotonic()
                        pending=pool.submit(a.cmd,"fast_batch",cid=args.cid,ids=blocks)
                        reply=json.loads(c.stdout.readline())
                        if "ok" not in reply:raise RuntimeError(str(reply.get("error","нет ответа"))[:160])
                        cut=reply["ok"]
                        at=time.monotonic()
                        assert pending.result(timeout=115)==[size,digest]
                        finished=time.monotonic()
                        updated=wait(lambda:status(a),lambda row:row["reassigned"]>old,"возврат порции",12)
                        rec=updated["recovery"]
                        report["interrupted"]=dict(rec,seconds=round(finished-started,3),afterCut=round(finished-at,3),
                            bytes=size,digestMatched=True,chargedDelta=cut)
                        print("Range after interruption",report["interrupted"],flush=True)
                        assert cut>=1280*1024 and rec["discardedBytes"]>0 and rec["retained"]>0
                        assert rec["blocks"]==count and rec["requested"]==count+rec["reassigned"]
                        assert updated["reassigned"]-old==rec["reassigned"] and 0<rec["reassigned"]<count
                        passed("recoveredDuringReadWithoutRestart")
            elif args.neighbors:
                car=media if args.progressive else args.fast_copies.read_bytes()
                digest=hashlib.sha256(car).hexdigest()
                if not args.progressive:assert digest=="bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3"
                def status(ep):return ep.cmd("fast_status",cid=args.cid)
                def grant(ep,key,enabled=True):
                    assert ep.cmd("fast_neighbor",key=key,enabled=enabled)
                assert a.cmd("fast_publish",cid=args.cid,car=base64.b64encode(car).decode(),generated=digest if args.progressive else None)
                assert b.cmd("fast_join") and c.cmd("fast_join")
                grant(a,"extend")
                grant(b,"assist")
                wait(lambda:status(b),lambda x:x["has"] and x["stored"]==1 and x["assist"],"first keeper")
                wait(lambda:status(a),lambda x:x["copies"]==1 and not x["indirect"],"one direct")
                empty=status(c)
                assert not any(empty[k] for k in ("accept","has","cached","via","used"))
                passed("noIndirectCopyWithoutRecipientConsent")
                grant(c,"accept")
                wait(lambda:status(c),lambda x:x["via"]==1 and x["stored"]==1 and x["has"]
                     and x["used"]==len(car) and not x["cached"],"recommended copy",150)
                wait(lambda:status(a),lambda x:x["copies"]==1 and x["indirect"],"reported separately",120)
                assert a.cmd("fast_confirmed_ui")
                passed("oneDirectAndOneIndirect")
                assert c.cmd("fast_pressure")
                wait(lambda:status(a),lambda x:not x["indirect"] and x["copies"]==1,"indirect keeper under pressure")
                assert status(c)["has"] and status(c)["used"]==len(car)
                assert c.cmd("fast_release")
                wait(lambda:status(a),lambda x:x["indirect"] and x["copies"]==1,"indirect keeper recovered")
                passed("pressureAndReleaseWithoutRemovingCopy")
                grant(b,"assist",False)
                wait(lambda:status(a),lambda x:x["copies"]==1 and not x["indirect"],"helper withdrew")
                assert status(c)["has"]
                passed("withdrawnHelpPreservesFiles")
                grant(b,"assist")
                wait(lambda:status(a),lambda x:x["copies"]==1 and x["indirect"],"reconfirmed without new transfer")
                assert status(c)["stored"]==1
                assert a.cmd("offline")
                c.cmd("restart")
                assert c.cmd("unlock",password=passwords[2])==ids[2]
                wait(lambda:c.cmd("reputation_network_ready",contact=ids[1]),bool,"indirect keeper back")
                assert c.cmd("fast_unknown",known=ids[1],other=ids[0])
                retained=status(c)
                assert retained["has"] and retained["accept"] and not retained["cached"]
                assert b.cmd("fast_remove_fixture",cid=args.cid)
                empty=status(b)
                assert not empty["has"] and not empty["cached"] and empty["used"]==0
                passed("noAuthorNoLocalCopyOnlyIndirectAfterRestart")
                opened=b.cmd("open_showcase",id=ids[0],cid=args.cid,progressive=args.progressive,streaming=args.stream_video)
                assert opened
                if args.stream_video:
                    report["sitePartial"]=opened
                    assert 0<opened["present"]<opened["total"] and 0<opened["speed"]<=128*1024
                    assert not status(b)["cached"]
                    passed("verifiedPartWithoutCompleteCache")
                    assert b.cmd("return_to_card")
                    b.cmd("restart")
                    assert b.cmd("unlock",password=passwords[1])==ids[1]
                    proof=b.cmd("site_resume",cid=args.cid)
                    assert proof["same"] and proof["isolated"] and proof["bytes"]>0
                    assert opened["present"]<=proof["reused"]<opened["total"]
                    report["siteReceipt"]=proof
                    passed("automaticPrivateSiteAfterRestart")
                assert status(b)["cached"] and not status(b)["has"]
                if args.progressive:
                    report["mediaBytes"]=len(car)
                    passed("verifiedProgressiveReadThenExplicitSave")
                    if args.stream_video:passed("streamAndSeekBothDirections")
                passed("readViaIndirectKeeper")
                if not args.stream_video:assert b.cmd("return_to_card")
            elif args.demand:
                car=args.fast_copies.read_bytes()
                assert hashlib.sha256(car).hexdigest()=="bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3"
                def status(ep):return ep.cmd("fast_status",cid=args.cid)
                for ep in (b,c):
                    row=status(ep)
                    assert not row["cached"] and not row["has"] and not row["automatic"]
                assert a.cmd("fast_publish",cid=args.cid,car=base64.b64encode(car).decode())
                wait(lambda:status(a),lambda row:row["published"] and row["target"]==2,"обычный спрос")
                passed("initialTargetTwo")
                report["readSeconds"]=[]
                for ep,op in [(b,"open_showcase"),(c,"open_demand")]:
                    before=time.monotonic()
                    assert ep.cmd(op,id=ids[0],cid=args.cid)
                    report["readSeconds"].append(round(time.monotonic()-before,2))
                    row=status(ep)
                    assert row["cached"] and not row["has"] and not row["automatic"]
                    assert ep.cmd("return_to_card")
                    if ep==b:assert status(a)["target"]==2
                wait(lambda:status(a),lambda row:row["target"]==3 and row["copies"]==0,"два читателя")
                passed("twoReadersTargetThreeNoImplicitStorage")
                for ep in (b,c):assert ep.cmd("fast_join")
                wait(lambda:status(a),lambda row:row["target"]==3 and row["copies"]==2,"два добровольца")
                for ep in (b,c):
                    row=status(ep)
                    assert row["stored"]==1 and row["has"] and row["used"]==len(car)
                passed("twoRealKeepersOnly")
                for op,expected in (("fast_pressure",1),("fast_release",0)):
                    assert c.cmd(op)
                    wait(lambda:status(a),lambda row:row["copies"]==2 and row["relief"]==expected,"перераспределение")
                    assert status(c)["has"] and status(c)["stored"]==1
                    passed("overloadReported" if expected else "retainedOnRelease")
                a.cmd("restart")
                assert a.cmd("unlock",password=passwords[0])==ids[0]
                wait(lambda:status(a),lambda row:row["copies"]==2 and row["target"]==2,"новый сеанс")
                passed("readDemandClearedAfterRestart")
            elif args.fast_copies:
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
    except BaseException:
        # Нештатное закрытие гостя отменяет и досрочный успех проверки плеера.
        report['accepted']=False
        raise
    finally:
        with args.out.open('x') as f:json.dump(report,f,indent=2)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resources",action="store_true",help="Проверить нагрузку CPU и резерв диска на одноразовых ВМ")
    parser.add_argument("--network-center",action="store_true",help="Проверить паузы и приоритет звонка во время --movie --mirror --large")
    for arg in ("connections","manifest","out"):parser.add_argument(arg,type=Path)
    parser.add_argument("--cid",default="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq")
    method=parser.add_mutually_exclusive_group()
    method.add_argument("--movie",action="store_true",help="Два хранителя и выбор качества видео")
    method.add_argument("--progressive",action="store_true",help="Использовать тестовый сайт с тремя фотографиями и видео")
    method.add_argument("--fast-copies",type=Path,help="Архив atlas.car для проверки автоматических копий без статического маршрута")
    method.add_argument("--open-site",action="store_true",help="Проверить также карточку с запущенным тестовым издателем node1")
    parser.add_argument("--neighbors",action="store_true",help="Цепочка node1 → node2 → node3. Проверка отдельного согласия и чтения без автора")
    parser.add_argument("--demand",action="store_true",help="Проверить спрос по чтению разными владельцами и реакцию на заполнение хранилища")
    parser.add_argument("--fixed-hd",action="store_true",help="Вручную выбрать 1080p, оставив обоих хранителей доступными")
    parser.add_argument("--stream-hd",action="store_true",help="Автовыбор из трёх дорожек после отключения одного хранителя")
    parser.add_argument("--playback-cut",action="store_true",help="Отключить хранителя при воспроизведении ролика со звуком")
    parser.add_argument("--interrupt",action="store_true",help="Оборвать передачу в одноразовом профиле node3 во время выборки")
    parser.add_argument("--adaptive",action="store_true",help="Сравнить SHA-256 диапазона у двух хранителей и после просьбы разгрузить одного")
    parser.add_argument("--keeper-album",action="store_true",help="Восемь страниц вместо одной в проверке --keeper-rate")
    parser.add_argument("--keeper-rate",action="store_true",help="Измерить подтверждения у автора и выбор по скорости двух хранителей")
    parser.add_argument("--stream-video",action="store_true",help="Потоковое видео с перемоткой при --progressive")
    parser.add_argument("--mirror",action="store_true",help="Второй хранитель получает ролик по ссылке от первого")
    parser.add_argument("--encode",action="store_true",help="Подготовить три версии из одного исходника 1080p")
    parser.add_argument("--large",action="store_true",help="Большая запись, остановка, перезапуск, дозагрузка и перемотка")
    parser.add_argument("--video-hub",action="store_true",help="Подписка и продолжение просмотра после перезапуска")
    parser.add_argument("--keepers",action="store_true",help="Взаимное хранение и история без владельца")
    parser.add_argument("--group",action="store_true",help="Автоматический групповой чат, очередь и отзыв")
    parser.add_argument("--channels",action="store_true",help="Именной доступ и модерация каналов")
    parser.add_argument("--communities",action="store_true",help="Объявление сервера через карточку и вступление")
    parser.add_argument("--auto-custody",action="store_true",help="Автоматический хранитель с квотой в сетевом центре")
    parser.add_argument("--stream-attachment",action="store_true",help="Потоковая обработка и запись в Downloads")
    parser.add_argument("--large-attachment",action="store_true",help="Вложение на 342 части, чуть меньше 64 МиБ")
    parser.add_argument("--offline-files",action="store_true",help="Вложения от отключённого отправителя")
    parser.add_argument("--attachments",action="store_true",help="Вложения, пауза, перезапуск, сторонний контакт")
    args=parser.parse_args()
    if (args.auto_custody or args.stream_attachment) and (not args.offline_files or (args.movie and not args.channels) or args.large_attachment):
        parser.error("Use --offline-files alone or with --channels, without --large-attachment")
    if args.large_attachment and not args.offline_files:parser.error("--large-attachment requires --offline-files")
    if args.keepers and not args.group:parser.error("--keepers requires --group")
    if args.group and not args.channels:parser.error("--group requires --channels")
    if args.channels and not args.communities:parser.error("--channels requires --communities")
    if args.communities and not args.video_hub:parser.error("--communities requires --video-hub")
    if args.video_hub and not (args.movie and args.mirror and not args.encode and not args.large):
        parser.error("--video-hub requires --movie --mirror without encoding or large fixture")
    if args.fixed_hd and not args.stream_hd:parser.error("--fixed-hd requires --stream-hd")
    if args.stream_hd and not (args.encode and args.mirror and args.movie and not args.large):
        parser.error("--stream-hd requires --movie --mirror --encode")
    if args.large and (not args.mirror or args.encode):parser.error("--large requires --movie --mirror without --encode")
    if args.encode and not args.mirror:parser.error("--encode requires --mirror")
    if args.mirror and not args.movie:parser.error("--mirror requires --movie")
    if args.resources and not args.network_center:parser.error("--resources requires --network-center")
    if args.network_center and not (args.large and args.movie and args.mirror):parser.error("--network-center requires --movie --mirror --large")
    if args.stream_video and not args.progressive:parser.error("--stream-video requires --progressive")
    if args.demand and (not args.fast_copies or args.neighbors):parser.error("--demand requires only --fast-copies")
    if args.playback_cut and (args.adaptive or args.interrupt or not args.keeper_album):
        parser.error("--playback-cut requires --keeper-rate --keeper-album without --adaptive or --interrupt")
    if args.interrupt and not (args.adaptive and args.keeper_album):parser.error("--interrupt requires --adaptive --keeper-album")
    if args.adaptive and not args.keeper_rate:parser.error("--adaptive requires --keeper-rate")
    if args.keeper_album and not args.keeper_rate:parser.error("--keeper-album requires --keeper-rate")
    if args.keeper_rate and (not args.stream_video or args.neighbors):parser.error("--keeper-rate requires --stream-video and direct contacts")
    if args.progressive and not args.keeper_rate:args.neighbors=True
    if args.neighbors and not (args.fast_copies or args.progressive):parser.error("--neighbors requires --fast-copies")
    main(args)
