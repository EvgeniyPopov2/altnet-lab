"""Временный onion-сервис. Контроллер Tor и слушатели живут до закрытия локальной аренды."""
from array import array
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import select
import socket
import struct

from bridge_tor import command
from site_onion import onion_address

REQUEST = b"ANONYMOUS-AIR/1"
SYSTEM_BROKER = "/run/altnet-air-tor.sock"


@contextmanager
def managed_controller(instance):
    cookie = (instance.directory / "control.cookie").read_bytes()
    if len(cookie) != 32:
        raise OSError("Нет доступа к управлению Tor")
    with socket.create_connection(("127.0.0.1", instance.control), 3) as sock, sock.makefile("rwb", buffering=0) as stream:
        command(stream, b"AUTHENTICATE " + cookie.hex().encode())
        yield sock, stream


def publish(channel, controller, current):
    with channel, ExitStack() as stack:
        control, stream = stack.enter_context(controller())
        if not current() or b"status/circuit-established=1" not in command(stream, b"GETINFO status/circuit-established").splitlines():
            raise OSError("Tor ещё не подключён")
        listeners = []
        ports = []
        for public in (80, 443):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind(("127.0.0.1", 0))
            sock.listen(8)
            listeners.append(sock.fileno())
            ports.append(f"Port={public},127.0.0.1:{sock.getsockname()[1]}")
        reply = command(stream, ("ADD_ONION NEW:ED25519-V3 Flags=DiscardPK MaxStreams=8 " + " ".join(ports)).encode())
        host = onion_address(next((line[10:].decode("ascii") + ".onion" for line in reply.splitlines()
                                   if line.startswith(b"ServiceID=")), ""))
        if not current():
            return
        channel.setblocking(True)
        channel.settimeout(3)
        message = (host+"\n").encode("ascii")
        sent = channel.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", listeners))])
        if sent < len(message):
            channel.sendall(message[sent:])
        while current() and not select.select([channel,control], [], [], .5)[0]:
            pass


def lease(managed, runtime):
    import pwd
    with ExitStack() as stack:
        channel = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        channel.settimeout(8)
        channel.connect(str(runtime/"control") if managed else SYSTEM_BROKER)
        uid = struct.unpack("3i",channel.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
        # The listening systemd socket belongs to PID 1. The user socket belongs to this UID.
        if uid != (os.getuid() if managed else 0):
            raise OSError("Неизвестная служба Tor")
        channel.sendall(b'["anonymous-publish",null]\n' if managed else REQUEST+b"\n")
        fds = array("i")
        data, ancillary, flags, _ = channel.recvmsg(80,socket.CMSG_SPACE(2*fds.itemsize),socket.MSG_CMSG_CLOEXEC)
        for level, kind, raw in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(raw[:len(raw)//fds.itemsize*fds.itemsize])
        sockets = [stack.enter_context(socket.socket(fileno=fd)) for fd in fds]
        if flags & socket.MSG_CTRUNC or len(sockets) != 2:
            raise OSError("Не удалось открыть временный адрес Tor")
        while not data.endswith(b"\n") and len(data)<80:
            part = channel.recv(80-len(data))
            if not part:
                raise OSError("Служба Tor закрыта")
            data += part
        host = onion_address(data.rstrip(b"\n").decode("ascii"))
        # Return independent owners; the temporary copies close at the end of this block.
        return host, channel.dup(), [s.dup() for s in sockets]
