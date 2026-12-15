"""Synthetic DER/PEM/pin checks; no network or user certificates."""
import base64
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
from pathlib import Path
import runpy
import ssl
import sys
import tempfile
import unittest

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import NameOID
from cryptography.x509.oid import ExtendedKeyUsageOID

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'browser/tor-browser/linux'))
sys.path.insert(0,str(ROOT/'scripts'))
cert_api=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_intro_certificate.experimental.py'))
transport=runpy.run_path(str(ROOT/'browser/tor-browser/linux/anonymous_reputation_transport.py'))


def make():
    key=ed25519.Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'synthetic')]);now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1)).sign(key,algorithm=None))
    return cert.public_bytes(serialization.Encoding.DER)


def b64(data):return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


class IntroCertificate(unittest.TestCase):
    def test_der_pem_and_exact_tls_pin(self):
        raw=make();encoded=b64(raw);value=cert_api['certificate_material'](encoded)
        self.assertEqual(value['der'],raw);self.assertEqual(ssl.PEM_cert_to_DER_cert(value['pem']),raw)
        self.assertEqual(value['intro_digest'],hashlib.sha256(encoded.encode('ascii')).hexdigest())
        self.assertEqual(value['der_sha256'],hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(value['intro_digest'],value['der_sha256'])
        class FakeTLS:
            def __init__(self,certificate):self.certificate=certificate
            def getpeercert(self,binary_form=False):return self.certificate if binary_form else None
            def version(self):return 'TLSv1.3'
            def selected_alpn_protocol(self):return transport['PROTOCOL']
        class FakeWriter:
            def __init__(self,certificate):self.certificate=certificate
            def get_extra_info(self,name):return FakeTLS(self.certificate) if name=='ssl_object' else None
        transport['_pin'](FakeWriter(raw),value['der'])
        with self.assertRaises((ValueError,RuntimeError)):transport['_pin'](FakeWriter(make()),value['der'])

    def test_rejects_malformed_noncanonical_and_extra_der(self):
        raw=make()
        for value in (b64(raw)+'=',b64(raw+b'extra'),b64(b'x'*256),b64(ssl.DER_cert_to_PEM_cert(raw).encode()),'!','A'*10924):
            with self.subTest(value=value[:8]),self.assertRaises(ValueError):cert_api['certificate_material'](value)


class IntroCertificateTLS(unittest.IsolatedAsyncioTestCase):
    async def test_real_local_mtls_uses_the_same_der_as_intro_material(self):
        def identity(root,label):
            key=ed25519.Ed25519PrivateKey.generate();name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,label)]);now=datetime.now(timezone.utc)
            cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                  .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
                  .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
                  .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH,ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
                  .sign(key,algorithm=None))
            cert_file=root/(label+'.pem');key_file=root/(label+'.key')
            cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
            return cert_file,key_file,cert.public_bytes(serialization.Encoding.DER)
        def context(own,peer,server):
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version=ctx.maximum_version=ssl.TLSVersion.TLSv1_3;ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_REQUIRED
            ctx.verify_flags|=getattr(ssl,'VERIFY_X509_PARTIAL_CHAIN',0);ctx.load_cert_chain(own[0],own[1])
            ctx.load_verify_locations(cadata=cert_api['certificate_material'](b64(peer[2]))['pem']);ctx.set_alpn_protocols([transport['PROTOCOL']]);return ctx
        with tempfile.TemporaryDirectory(prefix='intro-cert-qa-') as tmp:
            root=Path(tmp);server=identity(root,'server');client=identity(root,'client');other=identity(root,'other')
            expected=cert_api['certificate_material'](b64(client[2]))['der'];server_pin=cert_api['certificate_material'](b64(server[2]))['der']
            accepted=asyncio.get_running_loop().create_future()
            async def handle(reader,writer):
                try:
                    transport['_pin'](writer,expected)
                    with self.assertRaises((ValueError,RuntimeError)):transport['_pin'](writer,other[2])
                    writer.write(b'ok');await writer.drain();accepted.set_result(True)
                except Exception as error:accepted.set_exception(error)
                finally:writer.close();await writer.wait_closed()
            listener=await asyncio.start_server(handle,'127.0.0.1',0,ssl=context(server,client,True))
            try:
                reader,writer=await asyncio.open_connection('127.0.0.1',listener.sockets[0].getsockname()[1],ssl=context(client,server,False),server_hostname='')
                try:transport['_pin'](writer,server_pin);self.assertEqual(await reader.readexactly(2),b'ok');self.assertTrue(await accepted)
                finally:writer.close();await writer.wait_closed()
            finally:listener.close();await listener.wait_closed()


if __name__=='__main__':unittest.main()
