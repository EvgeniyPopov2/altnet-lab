"""Приём закреплённого CAR от известного узла Yggdrasil и запрет после нулевой квоты."""
import argparse
import base64
import hashlib
import http.client
from pathlib import Path
import runpy
import sys
import time
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"scripts"),str(root/"browser/tor-browser/linux")]
import site_transport as site
import network_store as store
from site_mesh import MeshRoute

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("send","receive","withdrawn","untrusted"))
    parser.add_argument("directory",type=Path)
    parser.add_argument("local")
    parser.add_argument("peer")
    args=parser.parse_args()
    folder=args.directory.resolve()
    route=MeshRoute("tun0",args.local,args.peer,17889)
    cid,car=runpy.run_path(str(root/"tests/network-replicas.py"))["fixture"](b"<!doctype html><title>AltNet test</title>")
    if args.mode=="send":
        site.CONFIG=folder/"config";site.CONFIG.mkdir()
        site.SHARE=folder/"personal";site.SHARE.mkdir()
        store.STATE=folder/"policy"
        pub=bytes(32);v=b"\x03"
        addr=base64.b32encode(pub+hashlib.sha3_256(b".onion checksum"+pub+v).digest()[:2]+v).decode().lower()+".onion"
        (site.CONFIG/"publisher.onion").write_text(addr)
        store.configure(folder,2*len(car),0)
        store.pin(cid,car)
        original=store.status()
        assert original["count"]==1 and original["items"]==[dict(cid=cid,bytes=len(car))]
        assert original["used"]==original["additional"]==len(car)
        with site.Publisher((route.source,route.port),host=f"[{route.source}]:{route.port}",peer=route.peer,interface=route.interface) as server:
            server.timeout=.25
            (folder/"ready").touch()
            deadline=time.monotonic()+90
            while time.monotonic()<deadline and not (folder/"finish").exists():
                if (folder/"withdraw").is_file() and not (folder/"disabled").exists():
                    store.configure(folder,0,0)
                    paused=store.status()
                    assert paused["items"]==original["items"] and paused["used"]==len(car)
                    assert paused["additional"]==0 and not store.available(cid)
                    (folder/"disabled").touch()
                if (folder/"resume").is_file() and not (folder/"enabled").exists():
                    assert (folder/"disabled").is_file()
                    store.configure(folder,2*len(car),0)
                    assert store.read(cid)==car and store.status()["additional"]==len(car)
                    (folder/"enabled").touch()
                server.handle_request()
    elif args.mode=="receive":
        data=route.fetch(cid,lambda:True)
        assert data==car
        store.verify(data,cid)
        print("Verified the served CAR, root CID and block digest")
    else:
        # Недоступный сервер и обрыв соединения не доказывают отказ по правилам раздачи.
        with route.connection() as sock:
            sock.sendall((f"GET /ipfs/{cid}?format=car HTTP/1.1\r\nHost: [{route.peer}]:{route.port}\r\n"
                          "Accept: application/vnd.ipld.car\r\nConnection: close\r\n\r\n").encode("ascii"))
            with http.client.HTTPResponse(sock) as response:
                response.begin()
                assert response.status==404 and car not in response.read(65536)
                print(args.mode,"refused with 404")

