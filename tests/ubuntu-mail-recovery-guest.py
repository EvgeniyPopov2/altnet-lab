"""Восстановление только в чистом профиле Xvfb с одноразовым комплектом стенда."""
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import tempfile
import time

workspace=runpy.run_path(str(Path(__file__).with_name("ubuntu-workspace.py")))
click=runpy.run_path(str(Path(__file__).with_name("ubuntu-password-driver.py")))["click"]
wait=workspace["wait"]
phase="start"
try:
    base=Path(sys.argv[1]).resolve(strict=True)
    assert __debug__ and base.parent==Path("/dev/shm") and base.name.startswith("altnet-gecko-profile.")
    assert base.stat().st_uid==os.getuid() and not base.stat().st_mode&0o077
    assert Path(os.environ["HOME"]).resolve()==base and Path.cwd()==base
    kit=json.loads(sys.stdin.readline())
    password=secrets.token_urlsafe(27)
    checks={}
    with tempfile.TemporaryDirectory(dir=base) as folder:
        os.environ["HOME"]=folder
        for restart in (False,True):
            with workspace["session"](Path(folder),executable=sys.argv[2],headless=False,require_tor_status=False) as b:
                def see(selector):
                    wait(lambda:b.panel("return !!win.document.querySelector(args[0])",selector),phase,40)
                def put(fields):
                    assert b.panel("""
                      for(const [k,v] of Object.entries(args[0])){
                        const input=win.document.querySelector('[data-identity-field="'+k+'"]');
                        const cls=input.localName==="textarea"?win.HTMLTextAreaElement:win.HTMLInputElement;
                        win.Object.getOwnPropertyDescriptor(cls.prototype,'value').set.call(input,v);
                        const event=new win.Event('input',Cu.cloneInto({bubbles:true},win));
                        input.dispatchEvent(event);
                        if(!event.bubbles||input.value!==v)return false;
                      }
                      return true;
                    """,fields)
                see(".altnet-header-actions")
                b.panel("win.location.hash='#section/profile';return true;")
                if restart:
                    phase="unlock"
                    see("[data-identity-action=unlock]")
                    put(dict(password=password))
                    click(b,"[data-identity-action=unlock]")
                elif kit.get("linked"):
                    phase="pair"
                    see("[data-identity-open=enroll]")
                    click(b,"[data-identity-open=enroll]")
                    see("[data-identity-action=enroll-create]")
                    put(dict(password=password,confirmPassword=password,deviceName="Linked device"))
                    click(b,"[data-identity-action=enroll-create]")
                    see("[data-identity-value=pairingCode]")
                    pair=b.panel("""
                      return Object.fromEntries(['request','pairingCode'].map(k=>[k,
                        win.document.querySelector('[data-identity-value="'+k+'"]').value]));
                    """)
                    print(json.dumps(pair),flush=True)
                    info=json.loads(sys.stdin.readline())
                    phase="accept"
                    click(b,".id-panel .id-tabs button:last-child")
                    see("[data-identity-action=enroll-finish]")
                    put(dict(response=info["response"]))
                    put(dict(password=password,expectedFastFingerprint=info["owner"]))
                    click(b,"[data-identity-action=enroll-finish]")
                else:
                    if kit.get("contacts"):
                        phase="request"
                        see("[data-identity-open=help]")
                        click(b,"[data-identity-open=help]")
                        see("[data-rescue-mode=contacts]")
                        click(b,"[data-rescue-mode=contacts]")
                        see("[data-identity-action=rescue-request]")
                        put(dict(password=password,confirmPassword=password))
                        click(b,"[data-identity-action=rescue-request]")
                        see("[data-rescue-check]")
                        challenge=b.panel("""
                          return {request:win.document.querySelector('[data-identity-value=helpRequest]').value,
                                  check:win.document.querySelector('[data-rescue-check]').textContent};
                        """)
                        print(json.dumps(challenge),flush=True)
                        phase="collect"
                        credentials=json.loads(sys.stdin.readline())
                        put(dict(**credentials,deviceName="New lab device",password=password))
                        del credentials
                        kit["recoveryCode"]="ALT-R1-"+secrets.token_urlsafe(32)
                        action="rescue-finish"
                    else:
                        phase="restore"
                        see("[data-identity-open=restore]")
                        click(b,"[data-identity-open=restore]")
                        see("[data-identity-action=restore]")
                        put(dict(**kit,deviceName="New lab device",password=password,confirmPassword=password))
                        action="restore"
                    click(b,".id-form .id-check input")
                    phase="validity"
                    invalid=b.panel("return [...win.document.querySelectorAll('.id-form :invalid')].map(e=>e.name)")
                    if invalid:
                        phase="empty-"+",".join(invalid)
                        raise AssertionError()
                    phase="restore-save"
                    click(b,f"[data-identity-action={action}]")
                    see(".id-backup,.id-form .id-error")
                    reason=b.panel("return win.document.querySelector('.id-form .id-error')?.textContent||''")
                    if reason:
                        phase="save-"+''.join(c for c in reason[:62] if 'А'<=c<='я' or c==" ")
                        raise AssertionError()
                    code=b.panel("return win.document.querySelector('[data-identity-value=recoveryCode]').value")
                    assert code and code!=kit["recoveryCode"]
                    assert b.panel("return win.document.querySelector('[data-identity-value=backup]').value.length>100")
                    checks["rotatedKit"]=True
                    click(b,".id-backup input[type=checkbox]")
                    click(b,"[data-identity-action=backup-done]")
                see("[data-identity-action=lock]")
                phase="profile"
                fast=".an-profile-options button:last-child"
                if not b.panel("return win.document.querySelector(args[0]).ariaPressed==='true'",fast):
                    click(b,fast)
                see(fast+"[aria-pressed=true]")
                if kit.get("linked"):
                    phase="shelf"
                    see("[data-rescue-shelf]")
                    click(b,"[data-rescue-shelf] > summary")
                    if not restart:
                        see("[data-identity-action=rescue-import]")
                        put(dict(packet=info["packet"]))
                        click(b,"[data-identity-action=rescue-import]")
                    see("[data-rescue-saved]")
                    checks["reopened" if restart else "stored"]=True
                    if restart:
                        phase="check"
                        click(b,"[data-rescue-saved] > summary")
                        assert b.panel("return win.document.querySelector('[data-rescue-owner]').textContent===args[0]",info["owner"])
                        checks["ownerMatches"]=True
                        print(json.dumps(dict(ready=True)),flush=True)
                        q=json.loads(sys.stdin.readline())
                        phase="approve"
                        put(dict(password=password,request=q["request"],check=q["check"]))
                        click(b,"[data-rescue-saved] input[type=checkbox]")
                        click(b,"[data-identity-action=rescue-approve]")
                        see("[data-identity-value=answer]")
                        assert b.panel("return !win.document.querySelector('[data-rescue-saved] input[name=password]').value")
                        checks["passwordCleared"]=True
                        print(json.dumps(dict(answer=b.panel("return win.document.querySelector('[data-identity-value=answer]').value"))),flush=True)
                    continue
                phase="mail"
                b.panel("win.location.hash='#section/mail';return true;")
                see(".pm-mail header button.pm-primary:not(:disabled)")
                click(b,'.pm-mail header [aria-label="Настройки почты"]')
                see(".im-prefs nav")
                if b.panel("return !!win.document.querySelector('.im-sections').clientWidth"):
                    click(b,'.im-sections')
                    time.sleep(.5)
                    subprocess.run(["xdotool","key","--clearmodifiers","--delay","160","Home","Down","Down","Return"],
                                   check=True,capture_output=True,timeout=10)
                else:
                    click(b,'.im-prefs nav button:nth-child(3)')
                selector="[data-network-names]"
                see(selector)
                assert b.panel("return win.document.querySelector('.im-claim input').value==='arctic'")
                phase="lookup"
                if not restart:
                    click(b,selector+" .im-bar button:not(.pm-primary)")
                see("[data-mail-recovery]")
                def submit(value):
                    assert b.panel("win.document.querySelector('.im-return input[name=restore]').value=args[0];return true",value)
                    click(b,".im-return input[type=checkbox]")
                    click(b,".im-return button[type=submit]")
                    assert b.panel("return !win.document.querySelector('.im-return input[name=restore]').value")
                if not restart:
                    phase="wrong-code"
                    submit(kit["recoveryCode"])
                    see(selector+" [role=alert]")
                    checks["wrongCodeRejectedAndCleared"]=True
                    phase="confirm"
                    submit(code)
                else:
                    phase="fresh-check"
                    click(b,".im-return > button")
                see(".im-return [role=status]")
                assert b.panel("return win.document.querySelector('.im-return [role=status]').textContent.includes('Имя восстановлено')")
                checks["reopened" if restart else "confirmed"]=True
    print(json.dumps(checks))
except Exception as error:
    print(json.dumps(dict(error=type(error).__name__,phase=phase,frames=[t.lineno for t in __import__("traceback").extract_tb(error.__traceback__)[-5:]])))
    sys.exit(1)
