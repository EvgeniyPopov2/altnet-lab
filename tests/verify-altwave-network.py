"""Проверка реального обмена музыкой в изолированных профилях Ubuntu."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import secrets
import subprocess
import time

tests = Path(__file__).resolve().parent
lab = runpy.run_path(str(tests/"verify-mailbox-3vm.py"))
qa = lab["qa"]
ssh = runpy.run_path(str(tests/"verify-identity-mesh.py"))["PinnedSSH"]
nodes = ("node1", "node2", "node3")
command = qa["command"]
start = time.monotonic()


def log(*args):
    print(round(time.monotonic()-start,1), *args, flush=True)


def guest(stage, home, profile, mode, album, soak, cinema=False):
    d = stage.directory
    assert re.fullmatch(r"/dev/shm/altnet-gecko-child-qa\.[A-Za-z0-9]{8}",d)
    private = mode=="offline"
    commands = [
        "mount -t tmpfs -o mode=1777,size=300m tmpfs /tmp",
        "mount -t tmpfs -o mode=0755,size=4m tmpfs /run/user",
        "install -o vagrant -g vagrant -d -m 0700 /tmp/home /run/user/$(id -u vagrant)",
        "mount --bind "+home+" /tmp/home",
        "mount -t tmpfs -o mode=0755,size=4m tmpfs /etc/altnet-browser",
    ]
    if private:
        commands += ["ip link set lo up",
                     "if test -d /run/tor; then mount -t tmpfs -o mode=0755,size=64k tmpfs /run/tor; fi"]
    base="/opt/altnet-browser/Browser"
    for name in ("omni.ja","voice_transport.py","contact_air.py","contact_sync.py","network_store.py","fast_replicas.py","replica_car.py","reputation_mailbox.py","mailbox_bridge.py"):
        if album:
            break  # Exercise the installed application without runtime overlays.
        target=base+("/" if name=="omni.ja" else "/altnet-linux/")+name
        commands += ["mount --bind "+d+"/"+name+" "+target,"mount -o remount,bind,ro "+target]
    commands.append('exec runuser -u vagrant -- env HOME=/tmp/home XDG_RUNTIME_DIR=/run/user/$(id -u vagrant) TMPDIR=/tmp "$@"')
    cmd=["sudo","-n","unshare","--mount","--propagation","private"]+(["--net"] if private else [])
    cmd+=["sh","-ec","; ".join(commands),"qa","timeout","850","dbus-run-session","--","xvfb-run","-a",
          "-s","-screen 0 1440x1000x24 -nolisten tcp","python3","-IBu",d+"/ubuntu-altwave-network.py",profile,mode,stage.node]
    if cinema:
        cmd.append("cinema")
    elif album:
        cmd.append("soak" if soak else "album")
    return stage.ssh.exec_command(shlex.join(cmd),timeout=850 if album else 390)


def clean(client, home):
    assert re.fullmatch(r"/dev/shm/altwave-net-[a-zA-Z0-9]{8}", home)
    code="""
import os,stat,sys,shutil
path=sys.argv[1]
s=os.lstat(path)
assert stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and stat.S_IMODE(s.st_mode)==0o700
assert not os.path.ismount(path)
shutil.rmtree(path)
"""
    command(client,"python3 -IB -c "+shlex.quote(code)+" "+home)


def disconnect(stage, profile):
    """Dedicated, idle test VMs only. Keep management SSH and the other transport up."""
    client = stage.ssh
    table = "altwave_qa_"+secrets.token_hex(5)
    uid = int(command(client, "id -u vagrant"))
    assert uid > 0
    if profile == "fast":
        rule = f'meta skuid {uid} oifname "tun0" meta l4proto tcp counter reject with tcp reset'
    else:
        daemon = int(command(client, "id -u debian-tor"))
        assert daemon > 0 and daemon != uid
        # The private Tor processes run as the lab user, separately from system Tor.
        # Leave loopback, the overlay and existing SSH management traffic alone.
        rule = (f'tcp sport 22 return\n oifname {{ "lo", "tun0" }} return\n'
                f' meta skuid {daemon} counter drop\n meta skuid {uid} counter drop')
    rules = (f"table inet {table} {{\n chain pause {{\n type filter hook output priority -5; policy accept;\n"
             f" {rule}\n }}\n}}\n")
    cleanup = "/usr/sbin/nft delete table inet "+table
    # Rollback also on a host crash or lost SSH connection.
    command(client, "sudo -n systemd-run --quiet --collect --on-active=40s /bin/sh -c "+
            shlex.quote("/usr/sbin/nft list table inet "+table+" >/dev/null 2>&1 && "+cleanup+" || :"))
    command(client, "printf %s "+shlex.quote(rules)+" | sudo -n /usr/sbin/nft -f -")
    since = time.monotonic()
    try:
        log(stage.node, "interrupted", profile)
        time.sleep(16)
        status = command(client, "sudo -n /usr/sbin/nft list table inet "+table)
    finally:
        command(client, "sudo -n "+cleanup)
    duration = round((time.monotonic()-since)*1000)
    counters = [int(x) for x in re.findall(r"counter packets (\d+)", status)]
    log(stage.node, "restored", duration, counters)
    assert counters and counters[-1] > 0
    return dict(outageMs=duration,interruptedPackets=sum(counters),userPackets=counters[-1])


def test(stages, profile, album, soak, shared, cinema=False, channels=False):
    homes={}
    workers={}
    checks={}
    tones={n:440+120*i+(30 if profile=="anon" else 0) for i,n in enumerate(nodes)}
    previous={n:nodes[i-1] for i,n in enumerate(nodes)}
    def send(n, **data):
        stream=workers[n][0]
        stream.write((json.dumps(data)+"\n").encode())
        stream.flush()
    def expect(n, event):
        out=workers[n][1]
        while True:
            line=out.readline()
            if not line or len(line)>300000:
                raise RuntimeError(n+" unexpected end at "+event+" status "+str(out.channel.recv_exit_status()))
            reply=json.loads(line)
            if reply["event"]=="progress":
                log(n, reply["phase"], reply["paired"])
                continue
            if reply["event"]!=event:
                if reply["event"]=="failed":
                    log(n, reply["stage"],reply["kind"],reply["lines"],reply["phase"],reply.get("details",""))
                raise RuntimeError(n+" expected "+event)
            log(n,event)
            return reply
    def close(n):
        stream,out,_=workers[n]
        stream.channel.shutdown_write()
        assert out.channel.recv_exit_status()==0
        assert not out.read().strip()
        del workers[n]
    with ExitStack() as stack:
        def stop():
            for stream,_,_ in workers.values():
                stream.channel.shutdown_write()
            for stream,_,_ in workers.values():
                stream.channel.recv_exit_status()
        for n in nodes:
            client=stages[n].ssh
            homes[n]=command(client,"umask 077; mktemp -d /dev/shm/altwave-net-XXXXXXXX").strip()
            assert re.fullmatch(r"/dev/shm/altwave-net-[a-zA-Z0-9]{8}",homes[n])
            stack.callback(clean,client,homes[n])
        stack.callback(stop)
        log(profile,"online")
        for n in nodes:
            workers[n]=guest(stages[n],homes[n],profile,"online",album,soak,cinema)
        cards={n:expect(n,"card")["card"] for n in nodes}
        assert len({c["issuer"] for c in cards.values()})==3
        for n in nodes:
            send(n, peers=[cards[k] for k in nodes if k!=n])
        for n in nodes:
            expect(n,"ready")
        if cinema:
            # Передаём только собственный исходник каждому автору. Соседи получают CID.
            for n in nodes:
                fixture=["node","tests/movie-fixture.mjs","--cinema","--tone="+str(tones[n])]
                film,=json.loads(subprocess.check_output(fixture,cwd=tests.parent/"ui/altnet-ui",timeout=75))
                send(n,film=film)
            films={n:expect(n,"published")["cid"] for n in nodes}
            assert len(set(films.values()))==3
            for n in nodes:
                send(n,cid=films[previous[n]],hz=tones[previous[n]],channels=channels)
            # Each publisher must have explicitly enabled both peers before
            # we start the viewer clock. This is not a delivery acknowledgement.
            if channels:
                with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
                    ready=list(pool.map(lambda n: expect(n,"channelReady"),nodes))
                assert all(item["paired"]==len(nodes)-1 for item in ready)
                for n in nodes:
                    send(n,op="watch")
            # Drain each guest as it reports. A missing publisher can otherwise
            # leave its own diagnostic unread while another node waits for it.
            def watch(n):
                check=dict(source=previous[n],**expect(n,"played"))
                if channels:
                    assert check["channelMs"] is not None
                log(n, "video",check)
                assert check["liveAudio"]["longestSilenceMs"]<500, n+" video audio gap"
                return check
            with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
                checks.update(zip(nodes,pool.map(watch,nodes)))
            if channels:
                for n in nodes:
                    send(n,op="episodes")
                # Никто не подписывает второй выпуск до подписки соседа на первый.
                for n in nodes:
                    assert expect(n,"watchingSeries")["publisher"]==previous[n]
                for n in nodes:
                    send(n,op="second")
                for n in nodes:
                    episode=expect(n,"nextEpisode")
                    assert episode["automatic"] and episode["height"]==180 and episode["elapsedMs"]>=4000
                    assert episode["historyToggle"] and episode["automaticPoster"] and episode["cinemaHome"]
                    assert episode["posterWidth"]==1920 and episode["filmography"] and episode["excerpt"]
                    assert episode["coverWidth"]==256 and all(episode[key] for key in ("cast","preview","seriesPage","similar"))
                    assert episode["reviewReceived"] and episode["episodeAlert"] and episode["seriesPublisher"]==previous[n]
                    checks[n]["nextEpisode"]=episode
            for n in nodes:
                send(n,op="close")
            for n in nodes:
                expect(n,"closed")
                close(n)
            log(profile,"all clients closed, starting offline video")
            for n in nodes:
                workers[n]=guest(stages[n],homes[n],profile,"offline",album,False,True)
                send(n,cid=films[previous[n]],hz=tones[previous[n]],channels=channels)
            for n in nodes:
                result=expect(n,"played")
                assert result["loopbackOnly"] and result["signalMs"]>=8000 and result["hz"]==tones[previous[n]]
                assert result["height"]==180 and result["position"]>=10
                if channels:
                    checks[n]["channelArtAndLaterAfterRestart"]=True
                    checks[n]["collectionReviewAndFavouriteAfterRestart"]=True
                checks[n]["offline"]=result
                log(n,"offline",result)
                expect(n,"closed")
                close(n)
            return checks
        roots={n:[] for n in nodes}
        for i in range(3 if album else 1):
            for n in nodes:
                args=["node","tests/movie-fixture.mjs","--song","--tone="+str(tones[n]+40*i)]
                if album:
                    args.append("--feature")
                song,=json.loads(subprocess.check_output(args,cwd=tests.parent/"ui/altnet-ui",timeout=30))
                send(n,song=song)
            for n in nodes:
                roots[n].append(expect(n,"published")["cid"])
        assert len({cid for group in roots.values() for cid in group})==(9 if album else 3)
        if not album:
            roots={n:v[0] for n,v in roots.items()}
        for n in nodes:
            send(n,cid=roots[previous[n]],hz=tones[previous[n]],shared=shared)
        if album:
            for n in nodes:
                expect(n,"listening")
            for n in nodes:
                send(n,op="download")
            def interrupt(n):
                cuts=[]
                for track in range(2 if soak else 1):
                    assert expect(n,"partial")["track"]==track+1
                    cuts.append(disconnect(stages[n],profile))
                return cuts
            with ThreadPoolExecutor(3) as pool:
                outages=dict(zip(nodes,pool.map(interrupt,nodes)))
        for n in nodes:
            result=expect(n,"saved")
            checks[n]=dict(source=previous[n],downloadMs=result["ms"],
                           incoming=result["incoming"],outgoing=result["outgoing"])
            if album:
                checks[n].update(outages=outages[n],retryVisible=result["retryVisible"],liveMs=result["liveMs"],
                                 liveWindows=result["liveWindows"],liveAudio=result["liveAudio"])
                log(n, "album",checks[n])
        for n in nodes:
            send(n,op="close")
        for n in nodes:
            expect(n,"closed")
            close(n)
        log(profile,"all clients closed, starting isolated network namespaces")
        for n in nodes:
            workers[n]=guest(stages[n],homes[n],profile,"offline",album,soak)
            send(n,cid=roots[previous[n]],hz=tones[previous[n]])
        for n in nodes:
            result=expect(n,"played")
            assert result["loopbackOnly"] and result["signalMs"]>=4800 and result["hz"]==tones[previous[n]]
            checks[n].update(result)
            expect(n,"closed")
            close(n)
        log(profile,checks)
    return checks


def main(args):
    cfg=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    assert __debug__ and not args.out.exists()
    assert not (args.soak or args.shared) or args.album
    assert not args.channels or args.cinema
    assert not args.cinema or (args.album and not args.shared and not args.soak)
    if args.album:
        assert re.fullmatch("[0-9a-f]{64}",args.album)
    files=lab["build"](args.dist.resolve(),installed=bool(args.album))
    for name in ("ubuntu-altwave-network.py","ubuntu-voice-room.py","ubuntu-identity-guest.py"):
        files[name]=(tests/name).read_bytes()
    for name in ("contact_air.py","contact_sync.py","voice_transport.py","fast_replicas.py"):
        files[name]=(tests.parent/"browser/tor-browser/linux"/name).read_bytes()
    report={"build":args.album or hashlib.sha256(files["omni.ja"]).hexdigest(),"results":{}}
    log("built",report["build"][:10])
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=3) as pool:
        def prepare(n):
            client=ssh({**cfg[n],"authTimeout":45})
            stack.callback(client.close)
            assert command(client,"hostname").strip()==n
            if args.album:
                assert not command(client,"who").strip()
                assert command(client,"cat /opt/altnet-browser/BUILD-SHA256").strip()==args.album
            stage=qa["Stage"](n,client,files)
            stack.callback(stage.cleanup)
            log(n,"staged")
            return stage
        stages=dict(zip(nodes,pool.map(prepare,nodes)))
        for profile in args.profiles:
            report["results"][profile]=test(stages,profile,bool(args.album),args.soak,args.shared,args.cinema,args.channels)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(report,f,indent=2)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for key in ("dist","connections","out"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--profiles",choices=["anon","fast"],nargs="+",default=["fast","anon"])
    parser.add_argument("--album",metavar="INSTALLED_SHA256",
                        help="Idle lab only. Interrupt the selected transport for 16 seconds on all three guests.")
    parser.add_argument("--soak",action="store_true",help="With --album: two interruptions and two complete playback cycles.")
    parser.add_argument("--channels",action="store_true",help="С --cinema. Публикация через видеоканалы и запуск с карточки соседа.")
    parser.add_argument("--cinema",action="store_true",help="С проверкой сборки --album. Три разных ролика по 180 секунд вместо музыки.")
    parser.add_argument("--shared",action="store_true",help="With --album: import one AltWave link instead of three individual CIDs.")
    main(parser.parse_args())
