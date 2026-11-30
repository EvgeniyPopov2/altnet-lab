"""Обмен подписанной поставкой через реальный интерфейс Yggdrasil, без Tor на этапе получения."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from bridge_exchange import CatalogMirror
from bridge_sources import Sources
from site_mesh import MeshRoute


def main():
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("mode",choices=("send","receive"))
    arg.add_argument("root",type=Path)
    arg.add_argument("key",type=Path)
    arg.add_argument("interface")
    arg.add_argument("source")
    arg.add_argument("peer")
    arg.add_argument("--seed",type=Path)
    args=arg.parse_args()
    route=MeshRoute(args.interface,args.source,args.peer,17889)
    source=Sources(args.root/"public",args.key,"gpgv",official=False,mesh_routes=[route])
    if args.mode=="send":
        source.bootstrap(args.seed)
        assert source.current
        with CatalogMirror(route,source,lambda:True) as mirror:
            mirror.timeout=.5
            (args.root/"ready").touch()
            deadline=time.monotonic()+120
            while time.monotonic()<deadline and not (args.root/"finish").exists():
                mirror.handle_request()
    else:
        assert not source.current and source.refresh(lambda:False) and source.status=="peer"
        restored=Sources(args.root/"public",args.key,"gpgv")
        restored.bootstrap(None)
        assert restored.status=="cache" and restored.current==source.current
        print(json.dumps({"source":source.status,"afterRestart":restored.status,"bytes":
            (source.root/source.current["sha256"]/"bundle").stat().st_size,"signedAt":source.current["signed_at"]}))

if __name__=="__main__":main()

