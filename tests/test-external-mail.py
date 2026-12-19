"""Offline regression checks for the mail worker and the optional relay."""
import base64
from email.message import EmailMessage
from email.parser import BytesParser
import email.policy
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

root=Path(__file__).resolve().parents[1]
worker=runpy.run_path(str(root/"browser/tor-browser/linux/external_mail.py"))
relay=runpy.run_path(str(root/"scripts/external-mail-gateway.py"))
box={"email":"alpha@mail.test","smtp":"smtp.mail.test","imap":"imap.mail.test","gateway":"201::1"}


class ExternalMail(unittest.TestCase):
    def test_isolation(self):
        def blocked(_):
            self.fail("attempted network access")
        with patch.dict(worker["execute"].__globals__,{"Inbox":blocked,"Submission":blocked}):
            for profile,changes in [("anon",{}),("fast",{"imap":"127.0.0.1"}),
                ("fast",{"gateway":"::1"}),("fast",{"gateway":"201::1%tun0"}),
                ("fast",{"email":"alpha@fast.alt"}),("fast",{"smtp":"s.onion"})]:
                with self.assertRaises(ValueError):
                    worker["execute"](dict(profile=profile,box={**box,**changes},password="demo",request=dict(op="open")))

    def test_gateway_exact_hosts(self):
        for name in ("localhost","a.local","x.alt","s.onion","a..com","127.0.0.1","x.example:993",
                     "a.test\nx.test","smtp://example.org","x.example."):
            for validate in (worker["host"],relay["hostname"]):
                with self.assertRaises(ValueError):validate(name)
        for validate in (worker["mesh_ip"],relay["mesh"]):
            self.assertEqual(validate("0201::123"),"201::123")
            for bad in ("::1","fc00::1","2001:db8::1","::ffff:127.0.0.1","300::1"):
                with self.assertRaises(ValueError):validate(bad)

    def test_no_header_injection_or_internal_delivery(self):
        req=dict(to="beta@mail.test",subject="Сведения",text="Текст")
        for bad in [dict(to="b@example.org\r\nCc: a@b.test"),dict(subject="hello\nBcc: other@mail.test"),
                    dict(to="x@anon.ALT"),dict(to="x@fast.alt"),dict(to="x@example.org,y@example.org"),
                    dict(to="test@example.onion"),dict(to="x..y@mail.test"),dict(text="abc\u202edef"),
                    dict(text="x"*50001),dict(file=dict(kind="txt",bytes="not encoded"))]:
            with self.assertRaises(ValueError):
                worker["compose"](box["email"],{**req,**bad})

    def test_roundtrip(self):
        data=base64.b64encode(b"example").decode()
        _,raw=worker["compose"](box["email"],dict(to="beta@mail.test",subject="Тест",text="Север",
                       file=dict(kind="txt",bytes=data,name="Personal name.txt")))
        self.assertNotIn(b"Personal",raw)
        msg=BytesParser(policy=email.policy.default).parsebytes(raw)
        self.assertIsNone(msg["X-Mailer"])
        self.assertEqual(set(k.lower() for k in msg.keys()),{"from","to","subject","date","message-id","mime-version","content-type"})
        view=worker["decode_message"](raw,25)
        self.assertEqual((view["subject"],view["text"],view["sender"]),("Тест","Север",box["email"]))
        self.assertEqual(worker["decode_message"](raw,25,0),dict(kind="txt",bytes=data))
        self.assertNotIn("bytes",view["files"][0])

    def test_inert_html_and_blocked_parts(self):
        msg=EmailMessage()
        msg.set_content('<head><style>.x{}</style></head><script>hidden</script><img src="https://pixel.test">Text',subtype="html")
        msg.add_attachment(b"unknown",maintype="application",subtype="octet-stream",filename="hello.pdf")
        raw=msg.as_bytes()
        view=worker["decode_message"](raw,2)
        self.assertEqual(view["text"],"Text")
        self.assertEqual(view["files"],[{"kind":"blocked","size":7}])
        with self.assertRaises(ValueError):worker["decode_message"](raw,2,0)

    def test_ambiguous_uid_and_large_literals(self):
        get=worker["literals"]
        for prefix,tail in [(b"UID 1",b"UID 2"),(b"",b""),(b"UID 4294967296",b"")]:
            with self.assertRaises(ValueError):list(get(("OK",[(prefix,b"body"),tail])))
        reader=object.__new__(worker["Inbox"])
        reader.limit=11*1024**2
        for size in (-1,10*1024**2):
            with self.assertRaises(ValueError):reader.read(size)

    def test_timeout_after_submission_is_not_success(self):
        class Fake:
            def __init__(self,box):pass
            def ehlo(self):return (250,b"")
            def has_extn(self,key):return key=="auth"
            def login(self,*args):pass
            def sendmail(self,*args):raise TimeoutError()
            def close(self):pass
        with patch.dict(worker["execute"].__globals__,{"Submission":Fake}):
            result=worker["execute"](dict(profile="fast",box=box,password="demo",request=dict(
                op="send",to="receiver@mail.test",subject="Test",text="Example")))
            self.assertEqual(result,{"error":"uncertain"})


if __name__=="__main__":
    unittest.main()
