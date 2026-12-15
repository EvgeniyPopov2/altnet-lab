"""Временный onion-сервис. Контроллер Tor и слушатели живут до закрытия локальной аренды."""
import asyncio
from array import array
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import time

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


def publish(channel, controller, current, route_current=lambda: True, *, return_only=False):
    # Ключ знает только процесс публикации. Время его жизни ограничено локальным владельцем.
    with channel, ExitStack() as stack:
        listeners = []
        ports = []
        for public in ((443,) if return_only else (80, 443)):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind(("127.0.0.1", 0))
            sock.listen(8)
            listeners.append(sock.fileno())
            ports.append(f"Port={public},127.0.0.1:{sock.getsockname()[1]}".encode())
        channel.settimeout(3)
        key = b"NEW:ED25519-V3"
        host = None
        while current() and not select.select([channel], [], [], 0)[0]:
            try:
                with controller() as (control, stream):
                    if host is None and b"status/circuit-established=1" not in command(stream, b"GETINFO status/circuit-established").splitlines():
                        raise OSError("Tor ещё не подключён")
                    reply = command(stream, b" ".join([b"ADD_ONION", key, b"MaxStreams=8", *ports])).splitlines()
                    address = onion_address(next((line[10:].decode("ascii") + ".onion" for line in reply
                                                  if line.startswith(b"ServiceID=")), ""))
                    if not current() or select.select([channel], [], [], 0)[0]:
                        return
                    if host is None:
                        private = next((line[11:] for line in reply if line.startswith(b"PrivateKey=")), b"")
                        if not re.fullmatch(rb"ED25519-V3:[A-Za-z0-9+/]{86}==", private):
                            raise ValueError("Tor не вернул ключ временного сервиса")
                        host, key = address, private
                        message = (host + "\n").encode("ascii")
                        sent = channel.sendmsg([message], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", listeners))])
                        if sent < len(message):
                            channel.sendall(message[sent:])
                    elif address != host:
                        raise ValueError("Изменился адрес комнаты")
                    while current() and route_current():
                        ready = select.select([channel, control], [], [], .4)[0]
                        if channel in ready:
                            return
                        if control in ready:
                            break
            except (OSError, RuntimeError):
                if host is None:
                    raise
            if select.select([channel], [], [], 1)[0]:
                return


def refresh_descriptor(stream,address,*,missing_only):
    if missing_only:
        try:
            command(stream,b"GETINFO hs/client/desc/id/"+address)
            return
        except RuntimeError:
            pass
    command(stream,b"HSFETCH "+address)


async def refresh_during(operation,refresh):
    # Tor сам выбирает каталоги. Дополнительный запрос нужен лишь при долгом
    # ожидании и отсутствии описания. Быстрая попытка не будит контроллер.
    async def delayed():
        for delay in (20,40):
            await asyncio.sleep(delay)
            try:await asyncio.to_thread(refresh)
            except (OSError,ValueError,RuntimeError):pass
    helper=asyncio.create_task(delayed())
    try:return await operation
    finally:
        helper.cancel()
        await asyncio.gather(helper,return_exceptions=True)


def request_missing(managed,runtime,host):
    # Короткая отдельная аренда сохраняет совместимость с прежним брокером.
    with watch_policy(managed,runtime,host) as channel:channel.sendall(b"M")


async def watch_route(reader, writer, host, current, controller):
    # Аренда одной комнаты. В ней допускается только обновление её описания через свой Tor.
    address = onion_address(host).removesuffix(".onion").encode("ascii") if host is not None else None
    if not current():
        return
    writer.write(b"+")
    await writer.drain()
    def refresh(missing_only):
        with controller() as (_, stream):
            if current():
                refresh_descriptor(stream,address,missing_only=missing_only)
    next_refresh = 0
    while current():
        try:
            message = await asyncio.wait_for(reader.read(1), .4)
        except asyncio.TimeoutError:
            continue
        if message not in (b"R",b"M") or address is None:
            return
        if time.monotonic() >= next_refresh:
            next_refresh = time.monotonic() + 25
            try:
                await asyncio.to_thread(refresh,message==b"M")
            except (OSError, RuntimeError):
                pass


def watch_policy(managed, runtime, host):
    host = onion_address(host)
    channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        channel.settimeout(4)
        channel.connect(str(runtime / "control") if managed else SYSTEM_BROKER)
        uid = struct.unpack("3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid != (os.getuid() if managed else 0):
            raise OSError("Неизвестная служба Tor")
        request = json.dumps(["anonymous-watch", host]).encode() if managed else b"ANONYMOUS-WATCH/1 " + host.encode("ascii")
        channel.sendall(request + b"\n")
        if channel.recv(1) != b"+":
            raise OSError("Служба Tor недоступна")
        return channel
    except BaseException:
        channel.close()
        raise


def lease(managed, runtime, *, return_only=False):
    with ExitStack() as stack:
        channel = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        channel.settimeout(8)
        channel.connect(str(runtime/"control") if managed else SYSTEM_BROKER)
        uid = struct.unpack("3i",channel.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
        # The listening systemd socket belongs to PID 1. The user socket belongs to this UID.
        if uid != (os.getuid() if managed else 0):
            raise OSError("Неизвестная служба Tor")
        operation = "anonymous-return" if return_only else "anonymous-publish"
        request = json.dumps([operation,None]).encode() if managed else (b"ANONYMOUS-RETURN/1" if return_only else REQUEST)
        channel.sendall(request + b"\n")
        count = 1 if return_only else 2
        fds = array("i")
        data, ancillary, flags, _ = channel.recvmsg(80,socket.CMSG_SPACE(count*fds.itemsize),socket.MSG_CMSG_CLOEXEC)
        for level, kind, raw in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(raw[:len(raw)//fds.itemsize*fds.itemsize])
        sockets = [stack.enter_context(socket.socket(fileno=fd)) for fd in fds]
        if flags & socket.MSG_CTRUNC or len(sockets) != count:
            raise OSError("Не удалось открыть временный адрес Tor")
        while not data.endswith(b"\n") and len(data)<80:
            part = channel.recv(80-len(data))
            if not part:
                raise OSError("Служба Tor закрыта")
            data += part
        host = onion_address(data.rstrip(b"\n").decode("ascii"))
        # Return independent owners; the temporary copies close at the end of this block.
        return host, channel.dup(), [s.dup() for s in sockets]
