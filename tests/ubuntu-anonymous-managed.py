"""Публикация и получение onion через отдельный установленный Tor с мостами, отзыв при паузе."""
from contextlib import closing, ExitStack
from pathlib import Path
import runpy
import select
import sys
import tempfile
import time

fixture=runpy.run_path(str(Path(__file__).with_name("ubuntu-bridge-first-start.py")))


def main(installation,return_only=False):
    with tempfile.TemporaryDirectory(prefix="altnet-managed-air-") as tmp, ExitStack() as stack:
        root=Path(tmp)
        service=fixture["runtime"](installation,root)
        from anonymous_onion import lease, watch_policy
        from site_onion import connect_onion
        # The installed service has its own temporary state and signed seed.
        import subprocess
        code="import sys,asyncio;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import bridge_runtime as r;r.STATE=Path(sys.argv[2])/'profile';r.RUNTIME=Path(sys.argv[2])/'runtime';asyncio.run(r.serve())"
        proc=subprocess.Popen([sys.executable,"-IB","-c",code,str(installation/"Browser/altnet-linux"),str(root)])
        def stop():
            proc.terminate()
            proc.wait(timeout=25)
        stack.callback(stop)
        until=time.monotonic()+300
        while time.monotonic()<until:
            if (service.RUNTIME/"control").is_socket() and service.rpc("status")["connected"]:break
            time.sleep(1)
        else:raise TimeoutError("Мост не подключился")
        host,channel,listeners=lease(True,service.RUNTIME,return_only=return_only)
        guest=stack.enter_context(watch_policy(True,service.RUNTIME,host))
        stack.enter_context(channel)
        for listener in listeners:stack.enter_context(listener)
        ports=(443,) if return_only else (80,443)
        assert len(listeners)==len(ports)
        for port,listener in zip(ports,listeners):
            until=time.monotonic()+120
            while True:
                try:
                    client=connect_onion(service.RUNTIME/"socks",host,port)
                    break
                except OSError:
                    if time.monotonic()>=until:raise
                    time.sleep(1)
            with client, closing(listener.accept()[0]) as received:
                client.sendall(b"ok")
                received.settimeout(5)
                assert received.recv(2)==b"ok"
        service.rpc("pause")
        for scope in (guest,channel):
            assert select.select([scope],[],[],8)[0] and not scope.recv(1)
        try:
            lease(True,service.RUNTIME,return_only=return_only)
        except OSError:pass
        else:raise AssertionError("Сервис опубликован после паузы Tor")
        try:
            watch_policy(True,service.RUNTIME,host)
        except OSError:pass
        else:raise AssertionError("Участник сохранил разрешение после паузы Tor")
        print("PASS managed Tor: published ports",ports,"guest and publisher revoked")


if __name__=="__main__":main(Path(sys.argv[1]),sys.argv[2:]==["--return-only"])
