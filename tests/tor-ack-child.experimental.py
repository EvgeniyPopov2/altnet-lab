"""Synthetic owned stdio child; no Tor or user data. Never install."""
import asyncio
import json
import re
import socket
import sys

ID=re.compile(r'^[a-f0-9]{64}$')


async def main():
    writer,reader=socket.socketpair()
    writer.setblocking(False);reader.setblocking(False)
    active=True;task=None

    def reply(ident,status):
        sys.stdout.write(json.dumps({'id':ident,'status':status},separators=(',',':'))+'\n');sys.stdout.flush()

    async def send(ident,wire,delay):
        try:
            await asyncio.sleep(delay/1000)
            if not active:raise RuntimeError('closed')
            # A local socketpair stands in for a connection; never Tor traffic.
            await asyncio.get_running_loop().sock_sendall(writer,(wire+'\n').encode('ascii'))
            if not active:raise RuntimeError('closed')
            reply(ident,'sent')
        except asyncio.CancelledError:
            reply(ident,'cancelled');raise

    try:
        while True:
            line=await asyncio.to_thread(sys.stdin.readline)
            if not line:break
            if len(line)>2048:break
            try: value=json.loads(line)
            except ValueError:break
            if not isinstance(value,dict) or not isinstance(value.get('id'),int) or value['id']<1:break
            ident=value['id'];op=value.get('op')
            if op=='send' and set(value)=={'id','op','wireId','delayMs'}:
                wire=value['wireId'];delay=value['delayMs']
                if not isinstance(wire,str) or not ID.fullmatch(wire) or type(delay) is not int or not 0<=delay<=2000 or (task and not task.done()):break
                task=asyncio.create_task(send(ident,wire,delay))
            elif op=='lock' and set(value)=={'id','op'}:
                active=False
                if task and not task.done():
                    task.cancel();await asyncio.gather(task,return_exceptions=True)
                writer.close();reader.close()
                if '--hang-lock' in sys.argv:await asyncio.Event().wait()
                if '--bad-stderr' in sys.argv:sys.stderr.write('synthetic stderr\n');sys.stderr.flush()
                reply(ident,'closed')
                if '--extra-output' in sys.argv:sys.stdout.write('{');sys.stdout.flush()
                return 3 if '--bad-exit' in sys.argv else None
            else:break
    finally:
        active=False
        if task and not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)
        writer.close();reader.close()


if __name__=='__main__':raise SystemExit(asyncio.run(main()) or 0)
