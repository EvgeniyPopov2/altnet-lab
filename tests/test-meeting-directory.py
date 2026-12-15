"""Admission, privacy, expiry and bounds of the independent mesh rendezvous."""
import asyncio
import hashlib
from unittest.mock import AsyncMock, Mock, patch
import ipaddress
import json
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest

folder = Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
api = runpy.run_path(str(folder/"meeting_directory.py"))
sync = runpy.run_path(str(folder/"contact_sync.py"))


class Client:
    def __init__(self, key, rows, invalid=False):
        self.key,self.rows,self.invalid=key,rows,invalid
        self.reader=asyncio.StreamReader()
        self.output=[]

    def write(self, packet):
        value=json.loads(packet[4:])
        self.output.append(value)
        if isinstance(value,str):
            proof=api["proof"](self.key,value)
            if self.invalid:proof="0"*64
            body=json.dumps({"proof":proof,"offers":self.rows}).encode()
            self.reader.feed_data(len(body).to_bytes(4,"big")+body)

    async def drain(self):
        pass


class IndependentMeeting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.key=os.urandom(32)
        self.directory=api["Directory"](self.key,sync)
        self.addCleanup(self.directory.mail.db.close)
        self.row={"slot":sync["b64"](os.urandom(32)),"box":sync["b64"](os.urandom(100)),"expires":int(time.time())+145}

    async def query(self, ip, rows, invalid=False):
        client=Client(self.key,rows,invalid)
        await self.directory.exchange(client.reader,client,ipaddress.IPv6Address(ip))
        return client.output[1:]

    async def test_qualified_reader_recovers_only_matching_offers(self):
        self.assertEqual(await self.query("201::1",[self.row]),[[]])
        self.assertEqual(await self.query("201::2",[self.row],True),[])
        self.assertEqual(await self.query("201::2",[self.row]),[[self.row]])
        self.assertEqual(await self.query("201::2",[self.row]),[])
        unrelated=dict(self.row,slot=sync["b64"](os.urandom(32)))
        self.assertEqual(await self.query("201::3",[unrelated]),[[]])
        stored=str(list(self.directory.book.db.execute("select * from meeting")))
        self.assertNotIn("201::",stored)
        self.directory.book.db.execute("update meeting set expires=0")
        for owner in self.directory.last:self.directory.last[owner]-=300
        self.directory.prune()
        self.assertFalse(self.directory.last or self.directory.book.owners)
        self.assertEqual(list(self.directory.book.db.execute("select * from meeting")),[])

    async def test_wrong_server_pin_sends_no_membership_proof_or_offers(self):
        module=api["query"].__globals__
        cert=b"unexpected certificate"
        writer=Mock()
        writer.get_extra_info.return_value.getpeercert.return_value=cert
        transport=Mock()
        loop=Mock(sock_connect=AsyncMock())
        reader=asyncio.StreamReader()
        connect=AsyncMock(return_value=(reader,writer))
        with patch.object(module["asyncio"],"open_connection",connect), patch.object(module["asyncio"],"get_running_loop",return_value=loop):
            with self.assertRaisesRegex(ValueError,"pin changed"):
                await api["query"](transport,("201::44",hashlib.sha256(b"other certificate").digest(),self.key),[self.row])
        writer.write.assert_not_called()
        writer.close.assert_called_once()

    async def test_invalid_frames_and_empty_or_untrusted_configuration(self):
        reader=asyncio.StreamReader()
        reader.feed_data((65537).to_bytes(4,"big"))
        with self.assertRaises(ValueError):await api["receive"](reader)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"config.json"
            good=dict(address="201::ff",pin="a"*64,access="b"*64)
            for invalid in [None,{},[dict(good,address="::1")],[dict(good,address="201::ff%eth0")],[dict(good,pin="x"*64)],[good]*9]:
                path.write_text(json.dumps(invalid))
                self.assertEqual(api["configured"](path),[])
            path.write_text(json.dumps([{},good,good,dict(good,address="2001:db8::1")]))
            self.assertEqual(api["configured"](path),[("201::ff",bytes.fromhex(good["pin"]),bytes.fromhex(good["access"]))])


if __name__=="__main__":unittest.main()
