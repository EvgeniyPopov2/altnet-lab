"""Пользовательская служба мостов Ubuntu. Внешние соединения открывает Tor или MeshRoute."""
import asyncio
import json
import os
import select
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from bridge_exchange import CatalogMirror
from bridge_manager import Manager
from bridge_sources import SOURCE_ERRORS, Sources, atomic_json
from site_mesh import MeshRoute

STATE = Path.home()/".local/share/altnet/bridge-client"
ENABLE = STATE/"enabled"
RUNTIME = Path("/run/user")/str(os.getuid())/"altnet-bridges"
UNIT = "altnet-bridges.service"
PORT = 17889


def rpc(op, value=None):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(120 if op == "import" else 4)
        sock.connect(str(RUNTIME/"control"))
        if struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=os.getuid():
            raise OSError("Недоверенная служба мостов")
        with sock.makefile("rwb",buffering=0) as stream:
            stream.write(json.dumps([op,value]).encode()+b"\n")
            result=json.loads(stream.readline(32768))
            if "error" in result: raise ValueError(result["error"])
            return result["value"]


class Exchange:
    def __init__(self, state):
        self.path=state/"exchange.json"
        self.policy=json.loads(self.path.read_text()) if self.path.exists() else "off"
        self.peers=()
        self.until=0
        self.mirror=None
        self.owner=None
        self.owner_fd=None

    def trusted(self):
        if self.owner_fd is None or time.monotonic()>=self.until:return ()
        try:
            return () if select.select([self.owner_fd],[],[],0)[0] else self.peers
        except (OSError,ValueError):
            return ()

    def sources(self):
        return self.trusted() if self.policy in ("receive","both") else ()

    def refresh(self, manager, value, owner=None):
        routes=()
        if value and self.policy!="off":
            interface,source,peers=value
            if not isinstance(peers,list) or len(peers)>64: raise ValueError("Недопустимый список контактов")
            routes=tuple(MeshRoute(interface,source,p,PORT) for p in dict.fromkeys(peers) if p!=source)
        old=self.trusted()
        if not routes or self.owner!=owner or not old:
            if self.owner_fd is not None:os.close(self.owner_fd)
            self.owner_fd=None
            self.owner=None
            if routes:
                self.owner_fd=os.pidfd_open(owner)
                self.owner=owner
        self.peers,self.until=routes,time.monotonic()+12
        if self.mirror and (not routes or self.policy!="both" or
                (self.mirror.route.source,self.mirror.route.interface)!=(routes[0].source,routes[0].interface)):
            self.mirror.shutdown()
            self.mirror.server_close()
            self.mirror=None
        if self.policy=="both" and routes and not self.mirror:
            self.mirror=CatalogMirror(routes[0],manager.sources,
                lambda:self.policy=="both" and not manager.paused and bool(self.trusted()),
                lambda ip:any(r.peer==ip for r in self.trusted()))
            threading.Thread(target=self.mirror.serve_forever,kwargs={"poll_interval":.1},daemon=True).start()
        if routes and routes!=old and self.sources():
            manager.fetch.set()


async def read_status(manager, exchange):
    # Проверка control-порта и остановка старого Tor могут удерживать
    # manager.lock дольше срока разрешения. Не блокируем сигналы готовности.
    snapshot = await asyncio.to_thread(manager.public_status)
    return dict(snapshot,managed=True,exchange=exchange.policy,peers=len(exchange.trusted()))


async def serve():
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    RUNTIME.mkdir(parents=True,exist_ok=True,mode=0o700)
    exchange=Exchange(STATE)
    sources=Sources(STATE/"public",HERE/"tor-browser-developers.gpg","/usr/bin/gpgv",mesh_routes=exchange.sources)
    sources.bootstrap(HERE/"bridge-seed")
    bundled=HERE.parent/"TorBrowser/Tor/PluggableTransports/lyrebird"
    plugin=bundled if os.access(bundled,os.X_OK) else Path("/usr/bin/obfs4proxy")
    snow=bundled if os.access(bundled,os.X_OK) else Path("/usr/bin/snowflake-client")
    manager=Manager(STATE,sources,Path("/usr/bin/tor"),plugin,snowflake=snow if os.access(snow,os.X_OK) else None)
    sources.route=lambda:manager.active_port if not manager.paused else 0
    stop=asyncio.Event()
    pending=set()
    importing = asyncio.Lock()
    publishing = asyncio.Lock()
    changing = asyncio.Lock()

    async def control(reader,writer):
        try:
            op,value=json.loads(await asyncio.wait_for(reader.readline(),3))
            if op=="mailbox-watch" and value is None:
                from mailbox_bridge import watch
                await watch(manager, reader, writer)
                return
            if (op=="anonymous-watch" and isinstance(value,str) or op in ("anonymous-publish","anonymous-return") and value is None):
                from anonymous_onion import publish, managed_controller, watch_route
                epoch = manager.epoch
                def current():
                    return manager.epoch == epoch and not manager.paused and not manager.stop.is_set()
                if not current():
                    raise ValueError("Управляемый Tor приостановлен")
                active = None
                def controller():
                    nonlocal active
                    active = manager.active
                    if not active or not manager.active_port:
                        raise OSError("Tor ещё не подключён")
                    return managed_controller(active)
                if op == "anonymous-watch":
                    await watch_route(reader, writer, value, current, controller)
                    return
                if publishing.locked() or not manager.active_port:
                    raise ValueError("Управляемый Tor недоступен")
                async with publishing:
                    await asyncio.to_thread(publish, writer.get_extra_info("socket").dup(), controller,
                                            current, lambda: manager.active is active and manager.active_port,
                                            return_only=op=="anonymous-return")
                return
            if op=="import":
                if importing.locked():
                    raise ValueError("Уже проверяется другой файл")
                async with importing:
                    await asyncio.to_thread(manager.import_catalog, value)
            elif op=="exchange":
                if value not in ("off","receive","both"):raise ValueError("Неизвестное разрешение")
                atomic_json(exchange.path,value)
                exchange.policy=value
                exchange.refresh(manager,None)
            elif op=="lease":
                owner=struct.unpack("3i",writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[0]
                exchange.refresh(manager,value,owner)
            elif op!="status":
                async with changing:
                    await asyncio.to_thread(manager.request,op,value)
            result={"value":await read_status(manager,exchange)}
        except SOURCE_ERRORS:
            result={"error":"Служба отклонила действие. Проверьте настройки и доступность интерфейса."}
        writer.write(json.dumps(result).encode()+b"\n")
        await writer.drain()

    async def forward(reader,writer):
        instance=manager.active
        if not instance or manager.paused or not manager.active_port:return
        health=await asyncio.to_thread(instance.health)
        if manager.active is not instance or not health.ready or health.socks!=manager.active_port:return
        incoming,out=await asyncio.wait_for(asyncio.open_connection("127.0.0.1",health.socks),3)
        async def relay(src,dst):
            while not manager.paused and not stop.is_set():
                data=await src.read(32768)
                if not data:return
                dst.write(data)
                await asyncio.wait_for(dst.drain(),15)
        jobs=[asyncio.create_task(relay(reader,out)),asyncio.create_task(relay(incoming,writer))]
        try:
            await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for j in jobs:j.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)
            out.close()

    async def guarded(fn,reader,writer):
        task=asyncio.current_task()
        try:
            peer=writer.get_extra_info("socket")
            if len(pending)>=64 or struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=os.getuid():return
            pending.add(task)
            await fn(reader,writer)
        except (ValueError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
            pass
        finally:
            pending.discard(task)
            writer.close()
    listeners=[]
    sockets={}
    for name,fn in (("control",control),("socks",forward)):
        path=RUNTIME/name
        path.unlink(missing_ok=True)
        listeners.append(await asyncio.start_unix_server(lambda r,w,f=fn:guarded(f,r,w),str(path),limit=24576))
        sockets[path]=path.lstat()
    worker=threading.Thread(target=manager.run,daemon=True)
    worker.start()
    loop=asyncio.get_running_loop()
    for sig in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(sig,stop.set)
    try:
        await stop.wait()
    finally:
        for listener in listeners:listener.close()
        manager.stop.set();manager.wake.set();manager.fetch.set();manager.route_event.set()
        exchange.refresh(manager,None)
        for task in tuple(pending):task.cancel()
        await asyncio.gather(*pending,return_exceptions=True)
        await asyncio.to_thread(worker.join,12)
        # Старые версии asyncio оставляют сокет после закрытия. Пока он
        # есть, отдельный Tor считает политику мостов обязательной.
        for path,owner in sockets.items():
            try:
                if os.path.samestat(owner,path.lstat()):
                    path.unlink()
            except FileNotFoundError:
                pass


def command(op,value=None):
    if op=="disable":
        subprocess.run(["systemctl","--user","stop",UNIT],check=True,timeout=16)
        ENABLE.unlink(missing_ok=True)
        return {"managed":False}
    if op=="enable":
        subprocess.run(["systemctl","--user","start",UNIT],check=True,timeout=12)
        for _ in range(40):
            try:
                status=rpc("status")
                STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
                atomic_json(ENABLE,True)
                return status
            except OSError:
                time.sleep(.15)
        raise OSError("Служба мостов не запустилась")
    if not ENABLE.is_file():
        if op=="status":return {"managed":False}
        raise ValueError("Сначала включите управление мостами")
    if op not in ("status","refresh","switch","manual","pause","resume","exchange","import"):raise ValueError("Неизвестное действие")
    try:
        return rpc(op,value)
    except OSError:
        if op!="status":raise
        return dict(managed=True,phase="waiting",connected=False,exchange="off",source="",
                    publicCount=0,manualCount=0,retryIn=0,internet="unknown",busy=False,
                    note="Служба мостов недоступна. Проверьте службу или выберите системный Tor.")


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["serve"]:
        asyncio.run(serve())
    else:
        data=sys.stdin.buffer.read(17000)
        print(json.dumps(command(sys.argv[1],json.loads(data) if data else None)))

