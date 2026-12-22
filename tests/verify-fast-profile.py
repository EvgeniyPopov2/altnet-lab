"""Three installed Ubuntu clients, private test identities and only their own temporary Yggdrasil workers."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import re
import runpy

lab = runpy.run_path(str(Path(__file__).with_name("verify-network-names.py")))
script = lab["intro"] + """
os.environ.update(HOME=os.getcwd(),TMPDIR=os.getcwd(),XDG_DATA_HOME=os.getcwd())
import asyncio,secrets
from types import SimpleNamespace
import contact_air as air, voice_transport as voice, network_store as store, invite_transport as api

def send(obj):
    print(json.dumps(obj),flush=True)

async def main():
    lobby=air.Lobby(voice)
    lobby.me=dict(lobby.address(secrets.token_hex(32)),id=secrets.token_hex(32),name="QA")
    send(lobby.me)
    window=store.TransferWindow(lobby.me["id"])
    lobby.sync=SimpleNamespace(copies=SimpleNamespace(window=window))
    routes=api.CallRoutes()
    lobby.links=SimpleNamespace(transport=routes)
    try:
        while True:
            raw=await asyncio.to_thread(sys.stdin.readline)
            if not raw:break
            cmd=json.loads(raw)
            if cmd["op"]=="start":
                lobby.known={p["id"]:air.member(p) for p in cmd["contacts"]}
                lobby.server=await asyncio.start_server(lobby.receive,sock=lobby.bound(None,air.SIGNAL_PORT,True),
                    ssl=air.tls(lobby.pair,True,[d for _,d in lobby.known.values()]),
                    ssl_handshake_timeout=3,limit=air.LIMIT+4,backlog=8)
                entries=api.installed_peers()
                assert len(entries)>=2
                await routes.update(entries)
                send({"ready":True})
            elif cmd["op"]=="failover":
                async def wait(old=None):
                    for _ in range(160):
                        await asyncio.sleep(.1)
                        pool=routes.fast
                        if pool.job.done(): await pool.job
                        if pool.active and pool.active is not old and pool.active.attached and (old or pool.report()["online"]==2):
                            return pool.active
                    raise RuntimeError("unavailable")
                current=await wait()
                report=routes.fast.report()
                routes.fast.busy=True
                start=time.monotonic()
                current.worker.process.terminate()
                replacement=await wait(current)
                routes.fast.busy=False
                send(dict(initial=report,replaced=current.uri!=replacement.uri,seconds=round(time.monotonic()-start,3)))
            elif cmd["op"]=="survey":
                await lobby.survey.select(list(lobby.known))
                if lobby.survey.job:await lobby.survey.job
                send(lobby.survey.report())
            elif cmd["op"]=="lock":
                workers=list(routes.fast.paths.values())
                await routes.close()
                assert all(not p.worker.process and not p.worker.directory for p in workers)
                lobby.sync=lobby.links=None
                await lobby.shutdown()
                send({"locked":not lobby.survey.results and not routes.fast and not lobby.known})
    finally:
        await routes.close()
        lobby.sync=lobby.links=None
        await lobby.shutdown()

asyncio.run(main())

"""


def verify(ssh, run, package):
    assert __debug__ and re.fullmatch("[0-9a-f]{64}",package)
    with ExitStack() as stack:
        agents=[]
        for n in (1,2,3):
            c=stack.enter_context(closing(ssh(n)))
            assert run(c,"hostname;cat /opt/altnet-browser/BUILD-SHA256").splitlines()==["node"+str(n),package]
            assert not run(c,"ss -6Htnl 'sport = :17910'")
            home=run(c,"umask 077; mktemp -d /dev/shm/altnet-names.XXXXXXXX")
            assert re.fullmatch("/dev/shm/altnet-names[.][a-zA-Z0-9]{8}",home)
            stack.callback(lab["cleanup"],c,home)
            agents.append(lab["Agent"](stack,c,home,script))
        profiles=[a.read() for a in agents]
        for i,a in enumerate(agents):
            assert a.call("start",contacts=[v for j,v in enumerate(profiles) if j!=i])["ready"]
        result={}
        for op in ("failover","survey","lock"):
            for agent in agents:
                agent.send({"op":op})
            result[op]=[agent.read() for agent in agents]
        assert all(r["replaced"] and r["initial"]["online"]==2 for r in result["failover"])
        assert all(r["checked"]==2 and min(r["up"],r["down"])>0 for r in result["survey"])
        assert all(r["locked"] for r in result["lock"])
        return result


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connections",type=Path)
    parser.add_argument("manifest",type=Path)
    args=parser.parse_args()
    hosts=json.loads(args.connections.read_text(encoding="utf-8-sig"))
    package=json.loads(args.manifest.read_text())["package"]
    pin=runpy.run_path(str(Path(__file__).with_name("verify-identity-mesh.py")))["PinnedSSH"]
    def connect(n):
        return pin({**hosts["node"+str(n)],"authTimeout":50,"bannerTimeout":60})
    print(json.dumps(verify(connect,lab["run"],package),indent=2))
