import json
from pathlib import Path
import runpy
import socket
import struct
from types import SimpleNamespace
import unittest

V=runpy.run_path(str(Path(__file__).with_name('observer.py')))
ABI={'offsets':V['OFFSETS'],'structBytes':232,'siocoutq':0x5411,'tcpInfo':11}


class Tests(unittest.TestCase):
    def test_native_abi_proof_is_required_and_exact(self):
        self.assertTrue(V['verify_abi'](ABI))
        for bad in ({},dict(ABI,siocoutq=0),dict(ABI,structBytes=104),dict(ABI,offsets={})):
            with self.assertRaises(ValueError):V['SocketObserver'](abi=bad)

    def writer(self):
        data=bytearray(232)
        for name,offset in V['OFFSETS'].items():struct.pack_into('=Q' if name in V['U64'] else '=I',data,offset,offset)
        sock=SimpleNamespace(fileno=lambda:45,getsockopt=lambda level,opt,*args:socket.SOCK_STREAM if opt==socket.SO_TYPE else bytes(data))
        return SimpleNamespace(get_extra_info=lambda key:sock,is_closing=lambda:False,
            transport=SimpleNamespace(get_write_buffer_size=lambda:300,get_extra_info=lambda key:sock))

    def test_exact_tcp_fields_and_no_address_calls(self):
        value=V['SocketObserver'](abi=ABI,outq=lambda fd:200,clock=lambda:1_000_000_000)
        value.register(self.writer(),1);value.poll();report=value.report()
        row=dict(zip(report['columns'],report['rows'][0]))
        self.assertEqual(row['rttUs'],68);self.assertEqual(row['notSentBytes'],144)
        self.assertEqual(row['bytesRetransmitted'],208);self.assertEqual(row['kernelOutqBytes'],200)
        self.assertNotIn('address',json.dumps(report));self.assertFalse(report['accepted'])

    def test_writer_replacement_or_close_cannot_reuse_old_socket(self):
        for kind in ('closed','replaced'):
            value=V['SocketObserver'](abi=ABI,outq=lambda fd:200,clock=lambda:1)
            writer=self.writer();value.register(writer,1)
            if kind=='closed':writer.is_closing=lambda:True
            else:writer.get_extra_info=lambda key:object()
            value.poll();self.assertEqual(value.rows,[]);self.assertEqual(len(value.errors),1)

    def test_sampling_rate_duration_and_flow_bounds(self):
        now=[1_000_000_000];value=V['SocketObserver'](abi=ABI,outq=lambda fd:0,clock=lambda:now[0])
        writer=self.writer();value.register(writer,1)
        for _ in range(10):value.poll()
        self.assertEqual(len(value.rows),1)
        now[0]+=200_000_000;value.poll();self.assertEqual(len(value.rows),2)
        now[0]+=240_000_000_000;value.poll();self.assertTrue(value.expired)
        with self.assertRaises(ValueError):value.register(writer,1)

    def test_unsupported_kernel_info_never_invents_zero_counters(self):
        with self.assertRaises(ValueError):V['decode_tcp'](bytes(104))

    def test_tls_underlying_buffer_is_separate_and_must_own_same_socket(self):
        value=V['SocketObserver'](abi=ABI,outq=lambda fd:200,clock=lambda:1)
        writer=self.writer();raw=writer.transport;sock=writer.get_extra_info('socket')
        writer.transport=SimpleNamespace(get_write_buffer_size=lambda:0,
            _ssl_protocol=SimpleNamespace(_transport=raw))
        value.register(writer,3);value.poll()
        row=dict(zip(value.report()['columns'],value.rows[0]))
        self.assertEqual(row['asyncioWriteBufferBytes'],0)
        self.assertEqual(row['asyncioSocketWriteBufferBytes'],300)
        invalid=V['SocketObserver'](abi=ABI,outq=lambda fd:200,clock=lambda:1)
        raw.get_extra_info=lambda key:object();invalid.register(writer,3);invalid.poll()
        self.assertEqual(len(invalid.errors),1);self.assertEqual(invalid.rows,[])

    def test_explicit_reconnect_gets_new_flow_without_counter_reuse(self):
        value=V['SocketObserver'](abi=ABI,outq=lambda fd:0,clock=lambda:1)
        old=self.writer();self.assertEqual(value.register(old,1),1)
        value.unregister(old);self.assertEqual(value.register(self.writer(),1),2)
        value.poll();self.assertEqual(len(value.rows),1);self.assertEqual(value.rows[0][1],2)

    def tc(self,drops=0,backlog=500):
        value={'kind':'netem','handle':'1:',**dict.fromkeys(V['TC_FIELDS'],0)}
        value.update(bytes=1000,packets=10,drops=drops,backlog=backlog,qlen=3)
        return json.dumps([value]).encode()

    def test_counter_delta_and_gauge_are_separate(self):
        value=V['TcObserver']();value.observe(1,1_000_000_000,self.tc());value.observe(1,2_000_000_000,self.tc(2,100))
        self.assertEqual(value.rows[-1]['delta']['drops'],2)
        self.assertEqual(value.rows[-1]['values']['backlog'],100)
        self.assertNotIn('backlog',value.rows[-1]['delta'])

    def test_missing_counter_reset_or_oversampling_is_invalid(self):
        with self.assertRaises(ValueError):V['decode_tc'](b'[{"kind":"netem","handle":"1:"}]')
        value=V['TcObserver']();value.observe(1,1_000_000_000,self.tc(2))
        value.observe(1,2_000_000_000,self.tc(1));self.assertEqual(len(value.errors),1)
        value.observe(1,1_500_000_000,self.tc(2));self.assertEqual(len(value.errors),2)


if __name__=='__main__':unittest.main()
