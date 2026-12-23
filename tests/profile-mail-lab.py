"""Стенд почты. Только одноразовые профили, без вывода писем, адресов и ключей в журнал."""
import asyncio, json, os, sys, runpy, ipaddress, time, socket, traceback, base64, subprocess
from contextlib import ExitStack, closing
from pathlib import Path
from types import SimpleNamespace, MethodType, FunctionType

def emit(**msg):
    print(json.dumps(msg), flush=True)

async def read():
    return json.loads(await asyncio.to_thread(input))

def enc(data):
    return base64.b64encode(data).decode()

def query(key, fields, fast):
    if key in ("index","offers","capacity","reserveCapacity"):
        q=dict(mode=key)
    elif key=="list":
        q=dict(list=True)
    else:
        q=dict(id=fields["id"])
        if key in ("pick","proof"):
            q.update(mode=key)
        if key=="pull" and "origin" in fields:
            q.update(mode="forward",origin=fields["origin"])
        if key!="proof":
            q.update(part=fields["part"])
    if "span" in fields:
        q.update(span=fields["span"])
        if fast:q.update(batch=1)
    if fast and "target" in fields:q.update(target=fields["target"])
    return q

async def main(stack):
    cfg=await read()
    profile,n=cfg["profile"],cfg["n"]
    discover=cfg.get("discover",False)
    registry=cfg.get("registry",False)
    chain=cfg.get("chain",False)
    delivery=cfg.get("delivery",False)
    fast=profile=="fast"
    assert profile in ("fast","anon") and n in range(5 if delivery or registry else 4 if chain else 3)
    root=Path.cwd()
    assert root==Path.home() and root==Path(os.environ["TMPDIR"])
    lib=runpy.run_path("worker.py")
    sync=lib["sync"]
    store=lib["store"]
    assert (lib["app"]/"BUILD-SHA256").read_text().strip()==cfg["sha"]
    assert root in store.ROOT.parents
    import keeper_client
    node=subprocess.Popen(["./node","mail.cjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    stack.callback(node.kill)
    async def js(msg):
        node.stdin.write((json.dumps(msg)+"\n").encode())
        node.stdin.flush()
        result=json.loads(await asyncio.to_thread(node.stdout.readline))
        if "error" in result:raise RuntimeError(result["error"],result["frames"])
        return result
    identity=await js(dict(n=n,profile=profile,discover=discover,chain=chain,delivery=delivery,registry=registry))
    if fast:
        host=cfg["address"]
        assert ipaddress.ip_address(host) in sync.MESH
        def bound(addr,_port):
            assert ipaddress.ip_address(addr) in sync.MESH
            sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
            sock.setblocking(False)
            sock.bind((host,0))
            return sock
        ctx,cert=lib["cert"]()
        me=dict(id=identity["id"],device=identity["device"],certificate=cert)
        conn=sync.Sync(SimpleNamespace(me=me,room=False,route_current=lambda:True,bound=bound))
        conn.copies=lib["FastCopies"](conn,{})
        conn.auth={}
        # Выделенный тестовый порт, штатная проверка TLS и устройств.
        if n!=2 or discover or chain:
            srv=await asyncio.start_server(conn.receive,host,17916+int(chain and n in (2,4)),ssl=ctx,ssl_handshake_timeout=5)
            stack.callback(srv.close)
        dial=sync.Sync.open_peer
        ports={}
        async def open_peer(chosen):
            port=ports[tuple(chosen)]
            return await MethodType(FunctionType(dial.__code__,dict(dial.__globals__,PORT=port)),conn)(chosen)
        conn.open_peer=open_peer
        emit(person=identity,route=[host,sync.pin(cert)])
    else:
        import reputation_mailbox as m
        tls={}
        assert m.direct_allowed()
        m.emit=lambda **e:tls.update(e)
        await m.generate()
        emit(person=identity,cert=tls["cert"],public=tls["auth"]["publicKey"])
    setup=await read()
    people=setup["people"]
    assert people[n]==identity
    adjacent=({1,4},{0,2},{1,3,4},{2},{0,2})[n] if delivery else {i for i in range(len(people)) if abs(n-i)==1}
    if registry:
        adjacent=({1,2,3},{0,4},{0,4},{0,4},{1,2,3})[n]
        assert all(people) and set(map(int,setup["pairs"]))==adjacent
    elif chain:
        assert all(bool(p)==(i==n or i in adjacent) for i,p in enumerate(people))
        assert set(map(int,setup["pairs"]))==adjacent
    assert await js(dict(people=people))==dict(ready=True)
    def tag(i):
        return store.peer_key(people[i]["id"],people[i]["device"])
    def allow():
        if n==1 and not chain:
            val=dict(profile=profile,owner=identity["id"],issuer=people[0]["id"],device=people[0]["device"])
            store.local(dict(**val,action="settings",quota=64,mode=2,paused=False,background=100),b"")
            store.local(dict(**val,action="held",automatic=True),b"")
    allow()
    # В режиме поиска конечные участники знают только посредника.
    if fast:
        for i,k in setup["pairs"].items():
            j=int(i)
            p=people[j]
            key=bytes.fromhex(k)
            peer=dict(id=p["id"],dev=p["device"],key=key,own=False,route=tuple(setup["routes"][j]))
            ports[peer["route"]]=17916+int(chain and j in (2,4))
            conn.peers[p["device"]]=peer
            conn.auth[sync.b64(sync.mac(key,"peer:"+p["device"]))]=peer
        emit(hosts={})
        await read()
    else:
        until=time.monotonic()+720
        alive=lambda:time.monotonic()<until
        online=await m.started(stack,'direct',alive)
        current=lambda:alive() and online.ready()
        auth=m.TorClientAuthLeases(online)
        stack.callback(auth.close)
        hosts={}
        peers={}
        if n!=2 or discover or chain:
            offline=await m.started(stack,'offline',alive)
        async def service(i):
            peer=m.raw(setup["certs"][i])
            srv,ctx=m.contexts(tls,peer)
            srv.set_alpn_protocols([m.ATTACHMENTS,m.RECEIPTS])
            ctx.set_alpn_protocols([m.ATTACHMENTS,m.RECEIPTS])
            peers[i]=(ctx,peer)
            if n==2 and not discover and not chain:return
            public=m.auth_key(setup["public"][i])
            onion=m.PersonalOnion(online.controller,public,lambda _h,_k,a:a==public,current,lambda:None,
                                  offline_controller=offline.controller)
            stack.callback(onion.close)
            slots=asyncio.Semaphore(2)
            async def reject(*args):return False
            async def handle(reader,writer,protocol):
                await asyncio.wait_for(m.serve_showcase(reader,writer,dict(scope=identity["id"]),current,
                    slots,attachment_peer=tag(i),warm=protocol==m.ATTACHMENTS),80)
            server=await m.serve_onion_listener(onion.listener.dup(),srv,peer,current=current,save_verified=reject,showcase=handle)
            stack.callback(server.close)
            hosts[i]=onion.host
        for i in setup["pairs"]:await service(int(i))
        assert await m.circuit(online,current)
        emit(hosts=hosts)
        routes=(await read())["hosts"]
        clients={}
        for i,(ctx,peer) in peers.items():
            if str(n) not in routes[i]:continue
            route=dict(index=i,host=routes[i][str(n)],auth=tls["auth"]["privateKey"],attachmentPeer=tag(i))
            client=m.Showcase(online,auth,route,peer,ctx,current)
            stack.callback(client.drop_offer_channel)
            clients[i]=client
    calls=[]
    async def call(req):
        value,key=req["fields"],req["key"]
        data=base64.b64decode(req["data"],validate=True)
        if req["scan"]:
            if cfg.get("media"):
                assert (n==1 and cfg.get("series") and key in ("music-source","music-cut")) or key in ("png","voice","gif","animated","transcribe") or fast and key=="circle"
            else:
                assert n in ((0,3) if delivery else (0,2)) and key=="txt"
            scanner=lib["app"]/"Browser/altnet-linux/document_cdr.py"
            clean=await asyncio.to_thread(subprocess.run,["/usr/bin/python3","-IB",str(scanner),key],
                      input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=235,check=True)
            if cfg.get("media") and key!="transcribe":
                assert b"fixture-private" not in clean.stdout
                if key in ("voice","circle","music-source","music-cut"):
                    check=subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json","pipe:0"],input=clean.stdout,timeout=10)
                    tracks=json.loads(check)["streams"]
                    assert sum(t["codec_name"]=="opus" for t in tracks)==1
                    if key=="circle":assert any(t["codec_name"]=="vp8" and t["width"]==t["height"]==384 for t in tracks)
                else:
                    from PIL import Image
                    import io
                    with Image.open(io.BytesIO(clean.stdout)) as image:
                        if key=="png":assert image.format=="PNG" and image.size==(80,80)
                        else:assert image.n_frames>1
                subprocess.run(["ffmpeg","-v","error","-xerror","-i","pipe:0","-f","null","-"],input=clean.stdout,check=True,timeout=20)
            calls.append("scan" if not cfg.get("media") else "local-"+key)
            return clean.stdout
        assert value["profile"]==profile
        if action=="feedOffline":assert key in ("inbox","read","resume")
        if key not in ("list","pull","offers","pick","proof","index","reserveCapacity","capacity"):
            return store.local(dict(value,owner=identity["id"],action=key),data)
        assert not data
        remote=next((i for i,p in enumerate(people) if p and value["device"]==p["device"] and value["issuer"]==p["id"]),None)
        if not chain and n==2 and (remote==0 or discover and remote is None):
            assert key=="list"
            return None
        assert remote in adjacent
        stopped=(delivery and remote==1 and action in ("reroute","relayData","relayAck","confirmRoute") and key in ("list","index")
                 or registry and n==0 and remote==3 and action=="outage" and key=="list")
        async def network(task):
            return await asyncio.wait_for(task,12) if stopped else await task
        q=query(key,value,fast)
        for attempt in range(5):
            try:
                if fast:
                    ans=await network(keeper_client.retrieve(conn.copies,conn.peers[value["device"]],q))
                else:
                    b=bytearray()
                    def collect(**e):
                        assert e["type"]=="site"
                        b.extend(m.raw(e["chunk"]))
                    m.emit=collect
                    await network(clients[remote].attachment(len(calls),q))
                    ans=bytes(b)
                assert ans
                calls.append(key)
                return ans
            except Exception:
                if stopped:
                    calls.append("unreachable" if key=="list" else "index-offline")
                    return None
                if action=="retryDM" and fast and key=="list":
                    if "offline" not in calls:emit(disconnected=True)
                    calls.append("offline")
                    return None
                if attempt==4:raise
                await asyncio.sleep(3)
    emit(ready=True)
    while True:
        message=await read()
        action=message["action"]
        if action=="stop":
            node.stdin.write(b'{"action":"stop"}\n')
            node.stdin.flush()
            assert node.wait(timeout=10)==0
            emit(stopped=True)
            return
        if cfg.get("dialogs") and action in ("pauseDM","resumeDM"):
            assert fast and n==1
            if action=="pauseDM":
                srv.close()
                await srv.wait_closed()
            else:
                srv=await asyncio.start_server(conn.receive,host,17916,ssl=ctx,ssl_handshake_timeout=5)
                stack.callback(srv.close)
            emit(done=True)
            continue
        if registry and action=="isolate":
            # Приостанавливается только тестовая служба, в том числе её сетевой обработчик.
            # Управление стендом и сеть Ubuntu остаются доступными.
            import select
            assert n==3
            emit(isolated=True)
            assert select.select([sys.stdin],[],[],600)[0]
            assert json.loads(sys.stdin.readline())==dict(action="join")
            emit(joined=True)
            continue
        if cfg.get("dialogs"):
            assert discover and not chain and message["index"] in adjacent
            if cfg.get("series"):
                assert action in ("feedPublish","feedAnswer","feedCollect","feedRemove","feedConfirm","feedOffline")
                message["series"]=True
                if action=="feedPublish" and message["index"]==0:
                    def frame(args):
                        return enc(subprocess.check_output(["ffmpeg","-v","error",*args.split(), "pipe:1"],timeout=25))
                    samples=dict(png=frame("-f lavfi -i testsrc=s=80x80:r=1 -frames:v 1 -threads 1 -c:v png -f image2pipe"),
                                 music=frame("-f lavfi -i sine=frequency=220:duration=64 -f lavfi -i sine=frequency=660:duration=6 -filter_complex [0:a][1:a]concat=n=2:v=0:a=1 -metadata title=fixture-private -c:a libmp3lame -b:a 64k -f mp3"))
                    if fast:samples["circle"]=frame("-f lavfi -i testsrc2=s=320x240:r=24 -f lavfi -i sine -t 1 -c:a libopus -c:v libvpx -metadata title=fixture-private -f webm")
                    message["samples"]=samples
            elif cfg.get("media"):
                assert action in ("sendMedia","playMedia","checkStory","checkPrivate")
                if action=="sendMedia":
                    def sample(args,data=None):
                        return enc(subprocess.check_output(["ffmpeg","-v","error",*args.split(), "pipe:1"],input=data,timeout=25))
                    say=subprocess.check_output(["espeak-ng","-v","ru","-s","132","--stdout","добрый день. сегодня хорошая погода. Москва. Санкт Петербург. раз, два, три, четыре, пять."],timeout=10)
                    gif=sample("-f lavfi -i testsrc=s=80x80:r=6 -t 1 -f gif")
                    samples=dict(png=sample("-f lavfi -i testsrc=s=80x80:r=1 -frames:v 1 -threads 1 -c:v png -f image2pipe"),voice=sample("-i pipe:0 -metadata title=fixture-private -c:a libopus -f ogg",say),gif=gif,animated=gif)
                    if fast:samples["circle"]=sample("-f lavfi -i testsrc2=s=320x240:r=24 -f lavfi -i sine -t 1 -c:a libopus -c:v libvpx -metadata title=fixture-private -f webm")
                    message["samples"]=samples
            else:
                assert action in ("retryDM","queue","publish","acceptDM","confirmDM","markDM","readDM",
                                  "feedPublish","feedAnswer","feedCollect","feedRemove","feedConfirm","feedOffline")
        elif registry:
            assert action in ("claim","query","outage","pollName","checkName","isolated","deny","denied","allowName","ordinary")
        elif delivery:
            assert action in (("ask","accept","sendRoute","reroute","confirmRoute"),("forward","return","relayData"),
                              ("forward","return","relayData","relayAck"),("answer","receiveRoute"),("relayData","relayAck"))[n]
        elif chain:
            assert action in (("ask","accept"),("forward","return"),("forward","return"),("answer",))[n]
        else:
            assert action in (("send","proof"),("keep","permit"),("receive",))[n] or (
                discover and action in (("ask","accept"),("relayAsk","relayAnswer"),("answer",))[n])
        if action=="permit":
            allow()
            emit(granted=True)
            continue
        calls.clear()
        result=await js(message)
        while result.get("rpc"):
            try:reply=await call(result)
            except Exception as e:
                e.step=result["key"]
                raise
            result=await js(dict(failed=True) if reply is None else dict(data=enc(reply)))
        # В протокол пропускаем только численные результаты синтетического теста.
        if cfg.get("series") and "audio" in result:
            assert action in ("feedPublish","feedAnswer","feedOffline")
            audio=result.pop("audio")
            assert type(audio) is dict and set(audio)=={"samplesAt24kHz","hz"}
            count,hz=audio["samplesAt24kHz"],audio["hz"]
            assert type(count) is int and abs(count-72000)<100
            assert type(hz) is list and len(hz)==5 and all(type(v) is int and abs(v-660)<10 for v in hz)
            assert result.get("series") is True and all(v is True for v in result.values())
            result["audio"]=audio
        else:
            assert all(v is True for v in result.values())
        if action=="keep":
            with closing(store.database(profile,identity["id"])) as db:
                assert store.offline_request(db,tag(0),dict(mode="index"))==b"[]"
                assert len(json.loads(store.offline_request(db,tag(2),dict(mode="index"))))==1
                result.update(restricted=True)
        emit(result=result,calls=calls)

if __name__=="__main__":
    try:
        assert __debug__
        with ExitStack() as stack:asyncio.run(main(stack))
    except BaseException as e:
        emit(error=type(e).__name__,step=getattr(e,"step",None),frames=[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(e.__traceback__)[-7:]],js=e.args if isinstance(e,RuntimeError) and len(e.args)==2 else None,
              status=getattr(e,"returncode",None))
        sys.exit(1)
