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

    def test_oauth_pins_mail_and_login_hosts(self):
        microsoft={**box,"auth":"microsoft","imap":"outlook.office365.com","smtp":"smtp.office365.com",
                   "clientId":"01234567-0000-0000-0000-000000000001"}
        name,start,poll,sites,scope=worker["provider"](microsoft)
        self.assertEqual(name,"login.microsoftonline.com")
        self.assertTrue(start.endswith("/devicecode") and poll.endswith("/token"))
        self.assertIn("https://microsoft.com/devicelogin",sites)
        self.assertNotIn("offline_access",scope)
        for changes in ({"smtp":"mail.test"},{"imap":"mail.test"},{"auth":"domain"},{"clientId":"bad"}):
            with self.assertRaises(ValueError):worker["provider"]({**microsoft,**changes})
        self.assertEqual(worker["xoauth"]("a@mail.test","Test-Token"),
                         "user=a@mail.test\x01auth=Bearer Test-Token\x01\x01")
        with self.assertRaises(ValueError):worker["bearer"]("token\nsecond")

    def test_deny_redirect_and_arbitrary_device_url(self):
        import json
        from unittest.mock import MagicMock
        identity=MagicMock()
        response=identity.return_value.getresponse.return_value
        response.headers.get_content_type.return_value="application/json"
        data=dict(verification_uri="https://other.test/activate",expires_in=300,device_code="test-device",
                  user_code="TEST-CODE",interval=1)
        cfg={**box,"auth":"domain","clientId":"client"}
        with patch.dict(worker["authorize"].__globals__,{"IdentityConnection":identity}):
            for status in (200,302):
                response.status=status
                response.read.return_value=json.dumps(data).encode()
                with self.assertRaises(ValueError):worker["authorize"](cfg,dict(op="authorize"))
            response.status=400
            response.read.return_value=b'{"error":"slow_down"}'
            self.assertEqual(worker["authorize"](cfg,dict(op="poll",device="test-device")),{"wait":"slow_down"})

    def test_pinned_cloud_hosts(self):
        for mode,domain,cid in (("gmail","gmail.com","123-client.apps.googleusercontent.com"),
                                ("yandex","yandex.com","a"*32)):
            cfg=dict(box,auth=mode,clientId=cid,imap="imap."+domain,smtp="smtp."+domain)
            self.assertTrue(worker["provider"](cfg))
            for changes in ({"imap":"imap.mail.test"},{"smtp":"smtp.mail.test"},{"clientId":"invalid"}):
                with self.assertRaises(ValueError):worker["provider"]({**cfg,**changes})
            with self.assertRaises(ValueError):
                worker["execute"](dict(profile="anon",box=cfg,request=dict(op="authorize")))

    def test_google_loopback(self):
        import hashlib,urllib.parse,socket,threading
        from concurrent.futures import ThreadPoolExecutor
        cfg=dict(box,auth="gmail",clientId="123-app.apps.googleusercontent.com",
                 imap="imap.gmail.com",smtp="smtp.gmail.com")
        ready=threading.Event()
        params={}
        def prompt(url):
            url,query=url.split("?")
            self.assertEqual(url,"https://accounts.google.com/o/oauth2/v2/auth")
            params.update({k:v[0] for k,v in urllib.parse.parse_qs(query).items()})
            ready.set()
        def exchange(actual,path,fields):
            self.assertEqual((actual,path),(cfg,"/token"))
            self.assertEqual(fields["code"],"one-time")
            self.assertEqual(fields["redirect_uri"],params["redirect_uri"])
            digest=hashlib.sha256(fields["code_verifier"].encode()).digest()
            self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="),params["code_challenge"])
            return dict(token_type="Bearer",expires_in=3600,access_token="accepted-token",refresh_token="ignored")
        with patch.dict(worker["execute"].__globals__,dict(google_prompt=prompt,identity_post=exchange)),ThreadPoolExecutor(1) as pool:
            result=pool.submit(worker["execute"],dict(profile="fast",box=cfg,request=dict(op="authorize",clientSecret="test-only")))
            self.assertTrue(ready.wait(5))
            site=urllib.parse.urlsplit(params["redirect_uri"])
            self.assertEqual(site.hostname,"127.0.0.1")
            def reply(host,q):
                with socket.create_connection((site.hostname,site.port),timeout=3) as sock:
                    sock.sendall(("GET /?"+q+" HTTP/1.1\r\nHost: "+host+"\r\n\r\n").encode())
                    raw=sock.recv(2048)
                    self.assertNotIn(b"one-time",raw)
                    self.assertIn(b"Cache-Control: no-store",raw)
                    return raw.split()[1]
            query="code=one-time&state="+params["state"]
            self.assertEqual(reply("other.test",query),b"400")
            for bad in ("code=x&state=no",query+"&state=more",query+"&code=x",query+"&iss=other",query+"&error=no"):
                self.assertEqual(reply(site.netloc,bad),b"400")
            self.assertEqual(reply(site.netloc,query),b"200")
            self.assertEqual(result.result(timeout=3),dict(token="accepted-token",expires=600))
            self.assertEqual(params["code_challenge_method"],"S256")
            self.assertEqual(params["scope"],"https://mail.google.com/")
            self.assertEqual(params["access_type"],"online")
            with self.assertRaises(OSError):socket.create_connection((site.hostname,site.port),timeout=1)

    def test_yandex_device_binding_and_implicit_auth(self):
        from unittest.mock import MagicMock
        cfg=dict(box,auth="yandex",clientId="a"*32,imap="imap.yandex.com",smtp="smtp.yandex.com")
        post=MagicMock()
        with patch.dict(worker["authorize"].__globals__,dict(identity_post=post)):
            data=dict(verification_url="https://oauth.yandex.ru/device",expires_in=300,
                      device_code="test-device",user_code="123abc",interval=5)
            post.return_value={**data,"verification_url":"https://other.test/device"}
            with self.assertRaises(ValueError):worker["authorize"](cfg,dict(op="authorize"))
            post.return_value=data
            result=worker["authorize"](cfg,dict(op="authorize"))
            post.assert_called_with(cfg,"/device/code",dict(client_id=cfg["clientId"],scope="mail:imap_full mail:smtp"))
            self.assertEqual(result["code"],"123abc")
            post.return_value=dict(token_type="bearer",access_token="temp-access",refresh_token="discard")
            self.assertEqual(worker["authorize"](cfg,dict(op="poll",device=result["device"],clientSecret="test-only")),
                             dict(token="temp-access",expires=600))
            post.assert_called_with(cfg,"/token",dict(client_id=cfg["clientId"],grant_type="device_code",
                                                       code="test-device",client_secret="test-only"))
        client=MagicMock(host="imap.yandex.com",capabilities=())
        client._simple_command.return_value=("OK",[])
        worker["login_imap"](client,box["email"],"temp-access","yandex")
        self.assertEqual(client.state,"AUTH")
        self.assertEqual(client._simple_command.call_args.args[:2],("AUTHENTICATE","XOAUTH2"))
        client.host="imap.mail.test"
        with self.assertRaises(worker["imaplib"].IMAP4.error):
            worker["login_imap"](client,box["email"],"temp-access","yandex")

    def test_only_exact_yandex_device_alias_is_canonicalized(self):
        from unittest.mock import MagicMock
        cfg=dict(box,auth="yandex",clientId="a"*32,imap="imap.yandex.com",smtp="smtp.yandex.com")
        post=MagicMock()
        data=dict(expires_in=600,device_code="test-device",user_code="1234abcd",interval=5)
        short="https://ya.ru/device"
        with patch.dict(worker["authorize"].__globals__,dict(identity_post=post)):
            post.return_value=dict(data,verification_url=short)
            ticket=worker["authorize"](cfg,dict(op="authorize"))
            self.assertEqual(ticket["site"],"https://oauth.yandex.ru/device")
            post.assert_called_once_with(cfg,"/device/code",dict(client_id=cfg["clientId"],scope="mail:imap_full mail:smtp"))
            for url in (short+"/",short+"?next=test",short+"#test","http://ya.ru/device",
                        "https://ya.ru.test/device","https://ya.ru@other.test/device","https://ya.ru:443/device"):
                post.return_value=dict(data,verification_url=url)
                with self.assertRaises(ValueError):worker["authorize"](cfg,dict(op="authorize"))
            post.return_value=dict(data,verification_uri=short)
            with self.assertRaises(ValueError):
                worker["authorize"](dict(box,auth="domain",clientId="test-only"),dict(op="authorize"))

    def test_google_public_client_and_long_yandex_token(self):
        from unittest.mock import MagicMock
        cfg=dict(box,auth="gmail",clientId="123456.apps.googleusercontent.com",
                 imap="imap.gmail.com",smtp="smtp.gmail.com")
        launch=MagicMock()
        with patch.dict(worker["authorize"].__globals__,dict(google_desktop=launch)):
            worker["authorize"](cfg,dict(op="authorize",clientSecret=""))
            launch.assert_called_once_with(cfg,None)
        for expiry in (124234123534,3600):
            data=dict(token_type="bearer",expires_in=expiry,access_token="accepted-token")
            self.assertEqual(worker["token_result"](data,"yandex")["expires"],600)
        for invalid in ("3600",True,0,-1,15):
            with self.assertRaises(ValueError):worker["token_result"]({**data,"expires_in":invalid},"yandex")

    def test_google_consent_denied_and_expired(self):
        import socket
        from unittest.mock import MagicMock
        cfg=dict(box,auth="gmail",clientId="123-app.apps.googleusercontent.com",
                 imap="imap.gmail.com",smtp="smtp.gmail.com")
        exchange=MagicMock()
        listener=MagicMock()
        listener.__enter__.return_value=listener
        listener.getsockname.return_value=("127.0.0.1",32123)
        with patch.dict(worker["execute"].__globals__,dict(google_prompt=lambda url:None,identity_post=exchange)), \
             patch.object(socket,"socket",return_value=listener):
            listener.accept.side_effect=TimeoutError()
            self.assertEqual(worker["authorize"](cfg,dict(op="authorize")),dict(error="expired"))
            listener.accept.side_effect=None
            listener.accept.return_value=(MagicMock(),None)
            with patch.dict(worker["execute"].__globals__,dict(google_callback=lambda *args:"")):
                self.assertEqual(worker["authorize"](cfg,dict(op="authorize")),dict(error="denied"))
            exchange.assert_not_called()
            exchange.return_value=dict(token_type="bearer",expires_in=3600,access_token="accepted-token")
            with patch.dict(worker["execute"].__globals__,dict(google_callback=lambda *args:"approved")):
                self.assertEqual(worker["authorize"](cfg,dict(op="authorize"))["expires"],600)
                self.assertNotIn("client_secret",exchange.call_args.args[2])

    def test_no_device_grant_downgrade(self):
        from unittest.mock import MagicMock
        yandex=dict(box,auth="yandex",clientId="a"*32,imap="imap.yandex.com",smtp="smtp.yandex.com")
        google=dict(box,auth="gmail",clientId="123.apps.googleusercontent.com",imap="imap.gmail.com",smtp="smtp.gmail.com")
        post=MagicMock()
        login=MagicMock()
        with patch.dict(worker["execute"].__globals__,dict(identity_post=post,Inbox=login)):
            for account,secret in ((yandex,""),(google,"fixture-only")):
                with self.assertRaises(ValueError):
                    worker["execute"](dict(profile="fast",box=account,request=dict(
                        op="poll",device="test-device",clientSecret=secret)))
            post.assert_not_called()
            post.return_value={"error":"access_denied","message":"private response"}
            result=worker["execute"](dict(profile="fast",box=yandex,request=dict(op="authorize")))
            self.assertEqual(result,{"error":"denied"})
            login.assert_not_called()

    def test_extra_scopes_denied(self):
        for mode in ("yandex","gmail"):
            with self.assertRaises(ValueError):
                worker["token_result"](dict(token_type="Bearer",expires_in=600,access_token="temporary",scope="other"),mode)

    def test_starttls_required(self):
        import ssl
        from unittest.mock import patch
        cls=worker["SecureSubmission"]
        with patch.object(cls.__mro__[2],"__init__",return_value=None),patch.object(cls,"ehlo",return_value=(250,b"")), \
             patch.object(cls,"has_extn",return_value=False),patch.object(cls,"close"),patch.object(cls,"auth") as auth:
            with self.assertRaises(ssl.SSLError):cls(box)
            auth.assert_not_called()

    def test_folders_and_spam(self):
        for name in ("Работа & отпуск", "Отправленные", "Work/2026", "💡"):
            self.assertEqual(worker["human_name"](worker["utf7_name"](name)),name)
        with self.assertRaises(ValueError):worker["quoted"]("INBOX\r\njunk")
        self.assertEqual(worker["quoted"]('a"b'),'"a\\"b"')
        message=EmailMessage()
        message["From"]="john@mail.test"
        message["Subject"]="Вы выиграли приз"
        self.assertTrue(worker["screen_header"](message,1)["hints"])
        message.replace_header("Subject","Планы на понедельник")
        self.assertEqual(worker["screen_header"](message,1)["hints"],[])
        message["X-Spam-Status"]="Yes, score=13"
        self.assertTrue(worker["screen_header"](message,1)["hints"])

    def test_copy_failure_does_not_repeat_send(self):
        from unittest.mock import MagicMock
        submission=MagicMock()
        smtp=submission.return_value
        smtp.ehlo.return_value=(250,b"")
        smtp.sendmail.return_value={}
        with patch.dict(worker["execute"].__globals__,{"Submission":submission,"Inbox":MagicMock(side_effect=TimeoutError())}):
            result=worker["execute"](dict(profile="fast",box=box,password="demo",request=dict(
                op="send",to="receiver@mail.test",subject="Test",text="OK",sentFolder="Sent")))
            self.assertEqual(result,{"accepted":True,"copied":False})
            smtp.sendmail.assert_called_once()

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
