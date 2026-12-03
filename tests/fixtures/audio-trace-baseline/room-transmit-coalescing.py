async def transmit(self, writer, queue, meter):
    speech_started = False
    last_sent = None
    while True:
        first = await queue.get()
        group = [first]
        now = time.monotonic()
        if meter.distant_video and speech_started and (first != b'\x00\x00') and (last_sent is not None) and (now - last_sent < 0.04) and queue.empty():
            following = asyncio.create_task(queue.get())
            try:
                ready, _ = await asyncio.wait((following,), timeout=0.025)
                if ready:
                    group.append(following.result())
            finally:
                if not following.done():
                    following.cancel()
                await asyncio.gather(following, return_exceptions=True)
        while len(group) < 5 and (not queue.empty()):
            group.append(queue.get_nowait())
        writer.write(b''.join(group))
        last_sent = time.monotonic()
        speech_started = group[-1] != b'\x00\x00'
        await asyncio.wait_for(writer.drain(), 5)
