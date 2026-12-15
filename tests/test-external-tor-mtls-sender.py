"""Изолированная регрессия выбора TLS writer; Tor/сокеты здесь имитируются."""
import asyncio
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
api=runpy.run_path(str(ROOT/'tests/external-tor-mtls-sender.experimental.py'))
connect=api['verified_tor_connection'];globals_=connect.__globals__


class Socket:
    def __init__(self):self.closed=False
    def close(self):self.closed=True


class Writer:
    def __init__(self,sock,hang=False):self.sock=sock;self.closed=False;self.waited=False;self.hang=hang
    def is_closing(self):return self.closed
    def close(self):self.closed=True;self.sock.close()
    async def wait_closed(self):
        self.waited=True
        if self.hang:raise asyncio.TimeoutError('unconfirmed')


class PinRejection(unittest.IsolatedAsyncioTestCase):
    async def test_no_connected_if_every_pin_or_alpn_rejected(self):
        writers=[]
        async def sock(*_):return Socket()
        async def open_connection(*,sock,**_):
            writer=Writer(sock);writers.append(writer);return object(),writer
        def pin(*_):raise ValueError('bad DER or ALPN')
        with patch.dict(globals_,{'tor_socket':sock,'context':lambda *_:None,'_pin':pin}),patch.object(asyncio,'open_connection',open_connection):
            with self.assertRaises(TimeoutError):await connect(None,'test',None,b'bad',lambda:True,timeout=.03,retry_delay=.001)
        self.assertGreater(len(writers),0);self.assertTrue(all(w.closed and w.waited for w in writers))

    async def test_first_rejected_is_closed_before_later_success(self):
        writers=[]
        async def sock(*_):return Socket()
        async def open_connection(*,sock,**_):
            writer=Writer(sock);writers.append(writer);return object(),writer
        def pin(writer,*_):
            if len(writers)==1:raise ValueError('bad peer')
            self.assertTrue(writers[0].closed and writers[0].waited)
        with patch.dict(globals_,{'tor_socket':sock,'context':lambda *_:None,'_pin':pin}),patch.object(asyncio,'open_connection',open_connection):
            _,result=await connect(None,'test',None,b'cert',lambda:True,timeout=.1,retry_delay=.001)
        self.assertIs(result,writers[1]);self.assertFalse(result.closed)

    async def test_unconfirmed_close_forbids_retry(self):
        writers=[]
        async def sock(*_):return Socket()
        async def open_connection(*,sock,**_):
            writer=Writer(sock,hang=True);writers.append(writer);return object(),writer
        def pin(*_):raise ValueError('bad peer')
        with patch.dict(globals_,{'tor_socket':sock,'context':lambda *_:None,'_pin':pin}),patch.object(asyncio,'open_connection',open_connection):
            with self.assertRaises((TimeoutError,asyncio.TimeoutError)):await connect(None,'test',None,b'cert',lambda:True,timeout=.1,retry_delay=.001)
        self.assertEqual(len(writers),1);self.assertTrue(writers[0].closed and writers[0].waited)


if __name__=='__main__':unittest.main()
