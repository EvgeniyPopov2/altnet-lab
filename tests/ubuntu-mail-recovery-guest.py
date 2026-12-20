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
                else:
                    phase="restore"
                    see("[data-identity-open=restore]")
                    click(b,"[data-identity-open=restore]")
                    see("[data-identity-action=restore]")
                    put(dict(**kit,deviceName="New lab device",password=password,confirmPassword=password))
                    click(b,".id-form .id-check input")
                    phase="validity"
                    invalid=b.panel("return [...win.document.querySelectorAll('.id-form :invalid')].map(e=>e.name)")
                    if invalid:
                        phase="empty-"+",".join(invalid)
                        raise AssertionError()
                    phase="restore-save"
                    click(b,"[data-identity-action=restore]")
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
