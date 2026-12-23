"""В частном окружении единственная связь проходит к системному SOCKS на той же ВМ."""
import asyncio, pathlib, sys
sock=pathlib.Path(__file__).with_name('only-tor.sock')
if len(sys.argv)!=2 or sys.argv[1] not in ('inside','outside') or sock.parent.stat().st_mode & 0o077:
    raise SystemExit('Нужен изолированный временный каталог 0700 и режим outside или inside')
inside=sys.argv[1]=='inside'
async def pipe(a,b):
    try:
        while chunk:=await a.read(65536):
            b.write(chunk)
            await b.drain()
    finally:b.close()
async def accept(r,w):
    try:
        rx,tx=await (asyncio.open_unix_connection(str(sock)) if inside else asyncio.open_connection('127.0.0.1',9050))
        await asyncio.gather(pipe(r,tx),pipe(rx,w))
    except OSError:w.close()
async def main():
    if inside:
        server=await asyncio.start_server(accept,'127.0.0.1',9050)
    else:
        if sock.is_socket():sock.unlink()
        server=await asyncio.start_unix_server(accept,str(sock))
    async with server:await server.serve_forever()
asyncio.run(main())
