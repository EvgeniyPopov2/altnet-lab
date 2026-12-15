"""Проверка собранной панели в отдельном профиле двух процессов Gecko."""
import json, os, runpy, sys, tempfile, time, subprocess, secrets
from pathlib import Path

workspace=runpy.run_path(str(Path(__file__).with_name("ubuntu-workspace.py")))
wait=workspace["wait"]
window=workspace["WINDOW"]
driver=runpy.run_path(str(Path(__file__).with_name("ubuntu-password-driver.py")))
click=driver["click"]
phase="startup"
checks={}
try:
    base=Path(sys.argv[1]).resolve(strict=True)
    assert base.parent==Path("/dev/shm") and base.name.startswith("altnet-gecko-profile.")
    with tempfile.TemporaryDirectory(dir=base) as folder:
        os.environ['HOME']=folder
        torrc=Path(folder)/"offline.torrc"
        torrc.write_text("# isolated test\n",encoding="ascii")
        for restart in (False,True):
            with workspace["session"](Path(folder),executable=sys.argv[2],headless=False,require_tor_status=False) as browser:
                phase="ready" if not restart else "reopen"
                wait(lambda:browser.panel("return !!win.document.querySelector('.altnet-header-actions')"),phase,25)
                state=lambda:browser.panel("return await win.altNetSecurity.read()")
                if restart:
                    assert state()==dict(profile="fast",panic=True,revision=3,sessionLocked=True)
                    checks["restart"]=True
                    continue
                phase="initial"
                assert state()==dict(profile="anon",panic=False,revision=1,sessionLocked=True)
                phase="old-write"
                assert browser.panel("try{win.localStorage.setItem('altnet.profile.v1','fast');return false;}catch{return true;}")
                assert browser.panel("try{await win.altNetSecurity.change('fast',false,1);return false;}catch{return true;}")
                checks["legacyAndUngesturedWritesBlocked"]=True
                phase="profile-page"
                browser.panel("win.location.hash='#section/profile';return true;")
                wait(lambda:browser.panel("return !!win.document.querySelector('.an-profile-options button:last-child')"),phase,12)
                phase="create-test-account"
                wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-open=register]')"),phase,20)
                assert browser.panel("""
                  win.document.querySelector('[data-identity-open=register]').click();
                  return true;
                """)
                password=secrets.token_urlsafe(27)
                wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=register]')"),phase,10)
                assert browser.panel("""
                    const fields={name:"Test Alpha",callsign:"alpha31",fastName:"Test Echo",fastCallsign:"echo83",
                      deviceName:"QA Linux",password:args[0],confirmPassword:args[0]};
                    for (const [k,v] of Object.entries(fields)){
                      const input=win.document.querySelector('[data-identity-field="'+k+'"]');
                      win.Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype,"value").set.call(input,v);
                      input.dispatchEvent(new win.Event("input",{bubbles:true}));
                    }
                    win.document.querySelector('[data-identity-action=register]').click();
                    return true;
                """,password)
                wait(lambda:browser.panel("return !!win.document.querySelector('.id-backup')"),phase,40)
                assert browser.panel("win.document.querySelector('.id-backup input[type=checkbox]').click();return true;")
                assert browser.panel("win.document.querySelector('[data-identity-action=backup-done]').click();return true;")
                wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=lock]')"),phase,12)
                phase="lock-test-session"
                assert browser.script(window+r"""
                  const mod=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs");
                  w.__stopped=false;
                  w.__testLock=mod.attachPrivateSession(b,b.browsingContext.currentWindowGlobal.innerWindowId,1,async()=>{
                    await new Promise(resolve=>w.setTimeout(resolve,2000));
                    w.__stopped=true;
                    return true;
                  });
                  return w.__testLock();
                """)
                assert not state()['sessionLocked']
                click(browser,'[data-identity-action=lock]')
                phase="lock-pending"
                wait(lambda:browser.panel("return !!win.document.querySelector('[inert][hidden]')"),phase,5)
                assert browser.script(window+"return !w.__stopped && !w.__testLock();")
                phase="lock-confirmed"
                wait(lambda:browser.panel("return !win.document.querySelector('[inert]') && !!win.document.querySelector('[data-identity-action=unlock]')"),phase,12)
                assert browser.script(window+"return w.__stopped && !w.__testLock();")
                assert state()==dict(profile="anon",panic=False,revision=1,sessionLocked=True)
                checks["accountLockClickWaitsForStop"]=True
                phase="unlock-test-account"
                assert browser.panel("""
                  win.document.querySelector('[data-identity-field=password]').value=args[0];
                  win.document.querySelector('[data-identity-action=unlock]').click();
                  return true;
                """,password)
                wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=lock]')"),phase,30)
                checks["reopenedAccount"]=True
                phase="ordinary-rename"
                driver["rename"](browser,password,1,checks,False)
                phase="password-change"
                driver["rotate"](browser,password,secrets.token_urlsafe(27),2,checks)
                phase="owned-tor"
                assert browser.script(window+r"""
                  const mod=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs");
                  const {Subprocess}=ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
                  const {setTimeout}=ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
                  const path=arguments[0],config=arguments[1];
                  return (async()=>{
                    const proc=await Subprocess.call({command:"/usr/bin/tor",arguments:["-f",config,"--defaults-torrc",config,
                      "--DataDirectory",path,"--DisableNetwork","1","--SocksPort","0","--ControlPort","0",
                      "--__OwningControllerProcess",String(Services.appinfo.processID),"--Log","err stdout"]});
                    w.__exited=false;
                    const done=proc.wait().then(()=>{w.__exited=true;});
                    try{
                      await new Promise(resolve=>setTimeout(resolve,950));
                      if(w.__exited)throw Error("Tor unavailable");
                      w.__held=mod.attachPrivateSession(b,b.browsingContext.currentWindowGlobal.innerWindowId,1,async()=>{
                        await proc.kill(1500);await done;return w.__exited;
                      });
                      return w.__held();
                    }catch(e){await proc.kill();throw e;}
                  })();
                """,str(Path(folder)/"offline-tor"),str(torrc))
                phase="switch"
                click(browser,'.an-profile-options button:last-child')
                phase="switch-confirm"
                wait(lambda:browser.panel("return !!win.document.querySelector('.an-profile-options button:last-child[aria-pressed=true]')"),phase,20)
                assert state()==dict(profile="fast",panic=False,revision=2,sessionLocked=True)
                assert browser.script(window+"return w.__exited===true && w.__held()===false;")
                checks["realProfileClickAndOwnedTorExit"]=True
                phase="panic"
                click(browser,'button[title*="fail-closed"]')
                phase="panic-confirm"
                time.sleep(1)
                checks["panicUI"]=browser.panel("""return {alert:!!win.document.querySelector('main[role=alert]'),
                    pressed:win.document.querySelector('button[title*="fail-closed"]')?.getAttribute("aria-pressed")??null}""")
                phase="panic-read"
                assert state()==dict(profile="fast",panic=True,revision=3,sessionLocked=True)
                phase="panic-ui"
                wait(lambda:browser.panel("return !!win.document.querySelector('button[title*=\"fail-closed\"][aria-pressed=true]')"),phase,10)
                checks["realPanicClick"]=True
                phase="close"
    print(json.dumps({"ok":True,"checks":checks}),flush=True)
except Exception as exc:
    checks["unexpectedAlert"]="alert" in str(exc).lower()
    checks["timeout"]="timeout" in str(exc).lower()
    time.sleep(2)
    print(json.dumps({"ok":False,"phase":phase,"kind":type(exc).__name__,"checks":checks}),flush=True)
