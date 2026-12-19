"""Добровольный шлюз для собственных клиентов. Нет службы по умолчанию, паролей и завершения TLS."""
import argparse
import asyncio
import ipaddress
from pathlib import Path
import re
import socket
import sys

PORT = 17948
MESH = ipaddress.IPv6Network("200::/8")
PORTS = {"smtp":465,"imap":993,"oauth":443,"submission":587}


def mesh(value):
    ip=ipaddress.IPv6Address(value)
    if ip not in MESH or "%" in value:raise ValueError()
    return str(ip)


def hostname(value):
    if len(value)>253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",value):
        raise ValueError()
    if value.rsplit(".",1)[-1] in {"alt","onion","localhost","local","internal","invalid"}:raise ValueError()
    return value


async def upstream(name,port,pinned,interface):
    # Проверяем конкретный результат DNS и передаём именно числовой адрес.
    # Внутренние серверы допускаются только по явной привязке к Yggdrasil.
    if name in pinned:
        sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,interface.encode("ascii")+b"\0")
            sock.setblocking(False)
            await asyncio.get_running_loop().sock_connect(sock,(pinned[name],port))
            return await asyncio.open_connection(sock=sock)
        except BaseException:
            sock.close()
            raise
    rows=await asyncio.get_running_loop().getaddrinfo(name,port,type=socket.SOCK_STREAM)
    for family,_,_,_,addr in rows[:8]:
        ip=ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:continue
        if family==socket.AF_INET6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):continue
        try:return await asyncio.open_connection(str(ip),port,family=family)
        except OSError:continue
    raise ConnectionError()


async def pump(reader,writer):
    left=14*1024**2
    while left>0:
        data=await reader.read(min(65536,left))
        if not data:return
        writer.write(data)
        await writer.drain()
        left-=len(data)


async def bridge(reader,writer,permitted,pinned,interface):
    line=await asyncio.wait_for(reader.readline(),4)
    if len(line)>270 or not line.endswith(b"\n"):return
    version,kind,name=line[:-1].decode("ascii").split(" ")
    if version!="AM1" or (kind,name) not in permitted:return
    remote,sock=await asyncio.wait_for(upstream(name,PORTS[kind],pinned,interface),10)
    tasks=[]
    try:
        writer.write(b"+")
        await writer.drain()
        tasks=[asyncio.create_task(pump(reader,sock)),asyncio.create_task(pump(remote,writer))]
        await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:t.cancel()
        sock.close()
        await asyncio.gather(*tasks,return_exceptions=True)


async def serve(args):
    addresses=set(map(mesh,args.client))
    permitted={(k,hostname(s)) for k in PORTS for s in getattr(args,k)}
    if not args.smtp and not args.submission:raise ValueError()
    pinned={}
    for pair in args.pin:
        name,ip=pair.split("=")
        if name in pinned or not any(host==name for _,host in permitted):raise ValueError()
        pinned[name]=mesh(ip)
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,14}",args.interface):raise ValueError()
    if int((Path("/sys/class/net")/args.interface/"tun_flags").read_text().strip(),16)&3!=1:raise ValueError()
    pool=asyncio.Semaphore(12)

    async def accept(reader,writer):
        try:
            if mesh(writer.get_extra_info("peername")[0]) not in addresses or pool.locked():return
            async with pool:
                await asyncio.wait_for(bridge(reader,writer,permitted,pinned,args.interface),60)
        except (ValueError,OSError,asyncio.TimeoutError,asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,args.interface.encode("ascii")+b"\0")
        listener.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
        listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        listener.bind((mesh(args.listen),PORT))
        listener.setblocking(False)
        async with await asyncio.start_server(accept,sock=listener,limit=16384) as server:
            print("ready",flush=True)
            await server.serve_forever()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen",required=True)
    parser.add_argument("--interface",required=True)
    for opt in ("client",*PORTS):
        parser.add_argument("--"+opt,action="append",default=[],required=opt in ("client","imap"))
    # Для OAuth нужно явно разрешить оба дополнительных назначения.
    parser.add_argument("--pin",action="append",default=[])
    try:asyncio.run(serve(parser.parse_args()))
    except KeyboardInterrupt:pass
    except Exception:sys.exit("Не удалось запустить почтовый шлюз. Проверьте адреса и доступность интерфейса.")
