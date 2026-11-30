"""Two track endpoints for the WebCodecs integration test, restricted to localhost."""
import asyncio
import json
import runpy
import sys
import traceback
from pathlib import Path

helpers=runpy.run_path(str(Path(__file__).with_name("air-tracks.py")))
async def main():
    sender, receiver = (helpers["endpoint"](name, "ab") for name in "ab")
    formats = list(helpers["FORMATS"])
    async def accept(reader, writer):
        try:
            hello=json.loads(await reader.readline())
            await receiver.receive("a",hello["room"],hello["track"],reader,writer)
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()
    server=await asyncio.start_server(accept,"127.0.0.1",0)
    async def dial(peer, der):
        return await asyncio.open_connection("127.0.0.1",server.sockets[0].getsockname()[1])
    sender.lobby.signal_stream=dial
    try:
        while line:=await asyncio.to_thread(sys.stdin.buffer.readline):
            try:
                op, arg=json.loads(line)
                if op=="airTrackOpen":
                    receiver.snapshot(formats)
                    result=sender.start(arg["source"],arg["format"])
                elif op=="airTrackStop":
                    sender.stop()
                    result=None
                elif op=="airTrackPush": result=sender.push(arg)
                elif op=="airTrackPoll": result=receiver.snapshot(formats)
                else: raise ValueError("unknown command")
                print(json.dumps(result),flush=True)
            except (ValueError, KeyError) as e:
                traceback.print_exc(file=sys.stderr)
                print(json.dumps({"airError":str(e)}),flush=True)
    finally:
        sender.close()
        receiver.close()
        server.close()
        await server.wait_closed()

asyncio.run(main())

