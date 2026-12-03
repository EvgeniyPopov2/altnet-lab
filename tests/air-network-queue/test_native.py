import asyncio
import ast
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import native as subject
from observer import TCP_FIELDS


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_real_writer_forwarding_has_no_payload_in_journal(self):
        sent=[];gate=asyncio.Event();entered=asyncio.Event()
        async def drain():entered.set();await gate.wait()
        original=SimpleNamespace(write=sent.append,drain=drain)
        journal=subject.Journal();writer=subject.Writer(original,3,journal)
        writer.write(b'private-marker')
        task=asyncio.create_task(writer.drain());await entered.wait()
        self.assertEqual(writer.pending,1);self.assertEqual(sent,[b'private-marker'])
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertEqual(writer.pending,0);self.assertEqual([x[1] for x in journal.rows],[1,2,3])
        self.assertNotIn('private-marker',str(journal.rows))

    async def test_actual_header_wait_is_observed_without_changing_reads(self):
        original=asyncio.StreamReader();journal=subject.Journal();reader=subject.Reader(original,2,journal)
        task=asyncio.create_task(reader.readexactly(2));await asyncio.sleep(0)
        original.feed_data(b'\x00\x03abc')
        self.assertEqual(await task,b'\x00\x03');self.assertEqual(await reader.readexactly(3),b'abc')
        self.assertEqual(len(journal.rows),1);self.assertEqual(journal.rows[0][1:5],[4,2,1,2])

    async def test_tc_rate_restoration_changes_existing_queue_never_replaces(self):
        calls=[]
        with patch.object(subject,'command',side_effect=lambda args:calls.append(args) or b''):
            shaper=subject.Shaper();await shaper.rate(True);await shaper.rate(False)
        self.assertEqual(len(calls),4)
        self.assertTrue(all(x[1:3]==['qdisc','change'] and x[-3:-1]==['32','rate'] for x in calls))
        self.assertEqual([x[-1] for x in calls],['95kbit','95kbit','1gbit','1gbit'])


class Classification(unittest.TestCase):
    def report(self,rows):
        columns=['monotonicNs','flow','role','tcpState',*TCP_FIELDS,
                 'kernelOutqBytes','asyncioWriteBufferBytes','asyncioSocketWriteBufferBytes']
        return {'settledAtNs':10,'sockets':{'columns':columns,'rows':[[row.get(k,0) for k in columns] for row in rows]}}
    def test_kernel_unacked_is_not_automatically_user_queue(self):
        data=self.report([{'role':3,'kernelOutqBytes':1000,'notSentBytes':200}])
        result=subject.classify(data)
        self.assertEqual(result['kernelOnlySamples'],1);self.assertEqual(result['userQueueSamples'],0)
        self.assertEqual(result['maximumKernelOutqBytes'],1000);self.assertEqual(result['maximumNotSentBytes'],200)
    def test_underlying_tls_queue_cannot_be_hidden_by_zero_ssl_queue(self):
        result=subject.classify(self.report([{'role':3,'kernelOutqBytes':1000,'asyncioSocketWriteBufferBytes':400}]))
        self.assertEqual(result['kernelOnlySamples'],0);self.assertEqual(result['userQueueSamples'],1)
    def test_drained_requires_both_roles_after_settling(self):
        result=subject.classify(self.report([{'role':1,'monotonicNs':11},{'role':3,'monotonicNs':9}]))
        self.assertEqual(result['drainedRoles'],[1])
    def test_namespace_rejects_host_before_any_network_change(self):
        with patch.object(subject.sys,'platform','linux'),patch.object(subject.os,'geteuid',return_value=0,create=True),\
             patch.object(subject.os,'stat',return_value=SimpleNamespace(st_ino=12)),patch.object(subject,'command') as run:
            with self.assertRaises(ValueError):subject.assert_private_namespace(12)
            run.assert_not_called()
    def test_accepted_raw_writer_is_owned_before_scheduling_kind_read(self):
        tree=ast.parse((HERE/'native.py').read_text(encoding='utf-8'))
        incoming=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='incoming')
        self.assertEqual(ast.unparse(incoming.body[0]),'raw_writers.append(writer)')
        self.assertIn('create_task',ast.unparse(incoming.body[1]))
        case=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='case')
        teardown=next(n for n in case.body if isinstance(n,ast.Try)).finalbody
        self.assertIn('for writer in raw_writers:',ast.unparse(ast.Module(body=teardown,type_ignores=[])))

    def test_journal_is_bounded_even_on_failure(self):
        journal=subject.Journal()
        for i in range(16002):journal.point(1,3,i)
        self.assertEqual(len(journal.rows),16000);self.assertEqual(journal.dropped,2)


if __name__=='__main__':unittest.main()
