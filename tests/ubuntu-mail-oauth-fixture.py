"""Run installed OAuth logic against the private .test TLS fixture only."""
import concurrent.futures
import json
import runpy
import socket
import sys
import time
import urllib.parse


def exercise(gateway):
    mod=runpy.run_path("/opt/altnet-browser/Browser/altnet-linux/external_mail.py")["execute"].__globals__
    route=mod["connect_via"]
    domains={"oauth":"id.mail.test","imap":"imap.mail.test","smtp":"smtp.mail.test","submission":"smtp.mail.test"}
    expected={}
    def fixture_route(address,kind,host):
        assert address==gateway and expected[kind]==host
        return route(gateway,kind,domains[kind])
    mod["connect_via"]=fixture_route
    # STARTTLS wraps a clear socket after EHLO. Preserve CA and SAN verification.
    smtp=mod["smtplib"].SMTP
    upgrade=smtp.starttls
    def fixture_upgrade(client,**kwargs):
        assert client._host==expected["submission"]
        client._host=domains["submission"]
        return upgrade(client,**kwargs)
    smtp.starttls=fixture_upgrade

    def browser(url):
        base,query=url.split("?")
        assert base=="https://accounts.google.com/o/oauth2/v2/auth"
        params=urllib.parse.parse_qs(query,strict_parsing=True)
        assert params["scope"]==["https://mail.google.com/"] and params["code_challenge_method"]==["S256"]
        assert params["client_id"]==[box["clientId"]] and params["access_type"]==["online"]
        assert not {"client_secret","code_verifier","login_hint"} & params.keys()
        local=urllib.parse.urlsplit(params["redirect_uri"][0])
        assert local.hostname=="127.0.0.1" and local.scheme=="http" and local.path=="/"
        # This synthetic issuer checks the verifier against the challenge echoed as code.
        def callback():
            path="/?"+urllib.parse.urlencode(dict(code=params["code_challenge"][0],state=params["state"][0]))
            with socket.create_connection(("127.0.0.1",local.port),timeout=5) as conn:
                conn.sendall(("GET "+path+" HTTP/1.1\r\nHost: "+local.netloc+"\r\n\r\n").encode())
                assert conn.recv(512).startswith(b"HTTP/1.1 200")
        callbacks.append(pool.submit(callback))
    mod["google_prompt"]=browser
    report={}
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        callbacks=[]
        for variant,client,issuer,imap,smtp_host in [
            ("gmail","123-lab.apps.googleusercontent.com","oauth2.googleapis.com","imap.gmail.com","smtp.gmail.com"),
            ("yandex","a"*32,"oauth.yandex.ru","imap.yandex.com","smtp.yandex.com"),
            *[(name,"01234567-0000-0000-0000-000000000001","login.microsoftonline.com","outlook.office365.com",server)
              for name,server in [("outlook","smtp-mail.outlook.com"),("office","smtp.office365.com")]]
        ]:
            mode=variant if variant in ("gmail","yandex") else "microsoft"
            expected={"oauth":issuer,"imap":imap,"submission" if mode=="microsoft" else "smtp":smtp_host}
            box=dict(email="north@mail.test",clientId=client,gateway=gateway,auth=mode,imap=imap,smtp=smtp_host)
            def call(op,password="",**kwargs):
                r=mod["execute"](dict(profile="fast",box=box,password=password,request=dict(op=op,**kwargs)))
                assert "error" not in r,(variant,op,r.get("error"))
                return r
            if mode=="gmail":
                result=call("authorize",clientSecret="fixture-only")
                callbacks.pop().result(timeout=5)
            else:
                ticket=call("authorize")
                assert ticket["site"]==("https://oauth.yandex.ru/device" if mode=="yandex" else "https://microsoft.com/devicelogin")
                for attempt in range(2):
                    time.sleep(ticket["interval"])
                    result=call("poll",device=ticket["device"],clientSecret="fixture-only" if mode=="yandex" else "")
                    if not attempt:assert result=={"wait":"authorization_pending"}
            assert set(result)=={"token","expires"} and 0<result["expires"]<=600
            token=result["token"]
            assert call("open",token)["folders"]
            subject="QA "+variant
            assert call("send",token,to=box["email"],subject=subject,text=variant)["accepted"]
            messages=call("list",token,query=subject)
            assert messages["count"]==1 and len(messages["items"])==1
            item=messages["items"][0]
            assert item["subject"]==subject and item["sender"]==box["email"]
            assert call("read",token,uid=item["uid"],validity=messages["validity"])["text"]==variant
            report[variant]=True
    return report


if __name__=="__main__":
    if not __debug__:sys.exit(1)
    print(json.dumps(exercise(json.load(sys.stdin)["gateway"])))
