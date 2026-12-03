import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest


here=Path(__file__).resolve().parent
tree=ast.parse((here/"voice_subject.py").read_bytes())
room=next(n for n in tree.body if getattr(n,"name","")=="Room")
transmit=next(n for n in room.body if getattr(n,"name","")=="transmit")


class Flush(unittest.IsolatedAsyncioTestCase):
    async def test_only_delay_feedback_interrupts_prospective_coalescing(self):
        entered=asyncio.Event()
        async def watch(tasks, *, timeout):
            entered.set()
            return await asyncio.wait(tasks,timeout=timeout)
        adapter=SimpleNamespace(wait=watch,create_task=asyncio.create_task,gather=asyncio.gather,wait_for=asyncio.wait_for)
        env=dict(asyncio=adapter,time=SimpleNamespace(monotonic=lambda:1.),_AUDIO_TRACE=None)
        exec(compile(ast.Module(body=[transmit],type_ignores=[]),"<actual transmit>","exec"),env)
        queue,wire=asyncio.Queue(),asyncio.Queue()
        class Writer:
            write=staticmethod(wire.put_nowait)
            async def drain(self): pass
        late=[False]
        meter=SimpleNamespace(distant_video={1},audio_delayed=lambda:late[0])
        job=asyncio.create_task(env["transmit"](None,Writer(),queue,meter))
        try:
            queue.put_nowait(b"first")
            self.assertEqual(await asyncio.wait_for(wire.get(),1),b"first")
            late[0]=True
            queue.put_nowait(b"late")
            self.assertEqual(await asyncio.wait_for(wire.get(),1),b"late")
            self.assertFalse(entered.is_set())
            late[0]=False
            queue.put_nowait(b"back")
            await asyncio.wait_for(entered.wait(),1)
            queue.put_nowait(b" together")
            self.assertEqual(await asyncio.wait_for(wire.get(),1),b"back together")
        finally:
            await asyncio.sleep(.005)
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)


if __name__=="__main__":unittest.main()
