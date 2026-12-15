"""Локальные unit-тесты QA helper, без запуска Tor/сетевых или ВМ процессов."""
import base64
import json
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import serialization

PATH=Path(__file__).with_name('prepare-offline-recipient-onion.py')
tor=types.ModuleType('anonymous_tor_session');tor.PrivateTorSession=object
onion=types.ModuleType('anonymous_personal_onion');onion._offline_key=lambda *_:None
pwd=types.ModuleType('pwd');pwd.getpwnam=lambda _:None
with patch.dict(sys.modules,{'anonymous_tor_session':tor,'anonymous_personal_onion':onion,'pwd':pwd}):
    api=runpy.run_path(str(PATH))


class OfflineRecipientPreparation(unittest.TestCase):
    def test_canonical_public_key_only(self):
        value=base64.b32encode(bytes(range(1,33))).rstrip(b'=').decode('ascii')
        raw=json.dumps({'authPublic':value}).encode('ascii')+b'\n'
        self.assertEqual(api['parse_request'](raw),value.encode('ascii'))
        cases=[raw[:-1],b'{}\n',b'[]\n',b'{"authPublic":"A","authPublic":"B"}\n',
               json.dumps({'authPublic':value,'extra':'x'}).encode()+b'\n',
               json.dumps({'authPublic':value.lower()}).encode()+b'\n',
               json.dumps({'authPublic':'A'*52}).encode()+b'\n',
               b'{"authPublic":"'+b'A'*250+b'"}\n',b'\xff\n']
        for case in cases:
            with self.subTest(case=case[:20]),self.assertRaises((ValueError,UnicodeError)):
                api['parse_request'](case)
    def test_tls_pair_is_self_signed_and_matches(self):
        pem,secret,der=api['make_tls_certificate']()
        cert=x509.load_pem_x509_certificate(pem)
        key=serialization.load_pem_private_key(secret,password=None)
        expected=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        actual=cert.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(expected,actual);self.assertEqual(cert.public_bytes(serialization.Encoding.DER),der)
        cert.public_key().verify(cert.signature,cert.tbs_certificate_bytes)
    def test_offline_tor_is_terminated_on_success_and_failure(self):
        events=[]
        class Fake:
            def __init__(self,*,mode,current,policy_current):
                self._proc=None;self._root=types.SimpleNamespace(exists=lambda:False)
                events.append((mode,current(),policy_current('offline'),policy_current('direct')))
            def ready(self):return True
            def controller(self):pass
            def terminate(self):events.append('terminated')
        globals_=api['offline_onion'].__globals__
        with patch.dict(globals_,{'PrivateTorSession':Fake,'_offline_key':lambda *_:('synthetic.onion',b'synthetic')}):
            self.assertEqual(api['offline_onion'](b'public'),('synthetic.onion',b'synthetic'))
        self.assertEqual(events,[('offline',True,True,False),'terminated'])
        events.clear()
        def fail(*_):raise ValueError('synthetic failure')
        with patch.dict(globals_,{'PrivateTorSession':Fake,'_offline_key':fail}),self.assertRaises(ValueError):
            api['offline_onion'](b'public')
        self.assertEqual(events,[('offline',True,True,False),'terminated'])


if __name__=='__main__':unittest.main()
