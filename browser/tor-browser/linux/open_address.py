"""Deliver a desktop URI to the owner's native window without putting invitation secrets on disk."""
import ctypes
import fcntl
import hashlib
import os
from pathlib import Path
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import time

MAX = 65535


def valid(uri):
    if not isinstance(uri,str) or len(uri)>MAX:return False
    if re.fullmatch(r"alt://(?:join/(?:v1/[A-Za-z0-9_-]{160}|v[23]/[A-Za-z0-9_-]{260,1400})|contact/v1/[A-Za-z0-9_-]+|home/?)",uri):return True
    return len(uri)<=2048 and re.fullmatch(r"alt://site/[a-zA-Z0-9][a-zA-Z0-9._/#%~-]*",uri) is not None


def directory():
    profile=Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share").resolve()
    uid=os.getuid()
    scope=hashlib.sha256(os.fsencode(profile)).hexdigest()[:20]
    # A mode-0700 directory also works in minimal Ubuntu graphical sessions without logind.
    path=Path("/tmp")/f"altnet-window-{uid}-{scope}"
    path.mkdir(mode=0o700,exist_ok=True)
    info=path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=uid or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError("Unsafe runtime directory")
    return path


def owned_connection(sock):
    _,uid,_=struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    if uid!=os.getuid():raise ValueError("Wrong window owner")


def listen():
    parent=os.getppid()
    if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGTERM,0,0,0) or os.getppid()!=parent or parent==1:
        raise RuntimeError("Desktop owner exited")
    folder=directory()
    path=folder/"address"
    with (folder/"listener.lock").open("a") as lock, socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as server:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if path.is_socket():path.unlink()
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(4)
        while True:
            conn,_=server.accept()
            with conn:
                conn.settimeout(2)
                try:
                    owned_connection(conn)
                    raw,_,flags,_=conn.recvmsg(MAX)
                    uri=raw.decode("ascii")
                    if flags & socket.MSG_TRUNC or not valid(uri):continue
                    print(uri,flush=True)
                    conn.sendall(b"ok")
                except (ValueError,OSError):continue


def deliver(folder,uri):
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as client:
        client.settimeout(3)
        try:client.connect(str(folder/"address"))
        except (FileNotFoundError,ConnectionRefusedError):return False
        owned_connection(client)
        client.sendall(uri.encode("ascii"))
        if client.recv(2)!=b"ok":raise RuntimeError("The native window rejected the address")
        return True


def open_uri(uri):
    if not valid(uri):raise ValueError("Unsupported AltNet address")
    folder=directory()
    with (folder/"startup.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if deliver(folder,uri):return
        launcher=Path(__file__).resolve().parents[2]/"altnet-browser"
        subprocess.Popen([str(launcher)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        for _ in range(180):
            time.sleep(.25)
            if deliver(folder,uri):return
        raise RuntimeError("The AltNet window did not open")


if __name__=="__main__":
    if sys.argv[1:]==["listen"]:listen()
    elif len(sys.argv)==3 and sys.argv[1]=="open":open_uri(sys.argv[2])
    else:raise SystemExit(2)
