"""Проверка одноразовой учётной записи через обычные элементы панели в Xvfb."""
import json, os, runpy, subprocess, sys, tempfile, time
from pathlib import Path

root=Path(__file__).parent
ws=runpy.run_path(str(root/'ubuntu-workspace.py'))
click=runpy.run_path(str(root/'ubuntu-password-driver.py'))['click']
bundle=(root/'protected-edit-fixture.js').read_text(encoding='utf-8')
wait=ws['wait']
recording=sys.argv[3:]==["--media-recording"]
dialogs=recording or sys.argv[3:]==["--dialogs"]
phase='start'
checks={}
fixture=ws['WINDOW']+r"""
const [bundle,path,input]=arguments;
return (async()=>{
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);
 s.setTimeout=w.setTimeout.bind(w);s.clearTimeout=w.clearTimeout.bind(w);
 s.console=Object.freeze({log(){},warn(){},error(){},debug(){},info(){}});
 const f=Cu.evalInSandbox(bundle+'\nEditFixture;',s,'1.8','resource://gre/modules/qa-edit.js',1);
 const file=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);
 file.initWithPath(path);
 const storage=Services.storage.openDatabase(file);
 try {return input?await f.verify(storage,input):await f.setup(storage);}
 catch(e){return {err:true,line:e.lineNumber||0,type:e.name};}
 finally {storage.close();}
})();
"""
def visible(sel):
    return browser.panel("return !!win.document.querySelector(args[0])?.getClientRects().length;",sel)

def field(key,value):
    global phase
    phase='field-'+key
    sel='[data-identity-field="'+key+'"]'
    wait(lambda:visible(sel),key,12)
    if key not in ('card','request','device-sync-input'):
        assert browser.panel("const el=win.document.querySelector(args[0]);el.value=args[1];return el.value===args[1];",sel,value)
        return
    # Вставка большого значения в Xvfb без общего буфера с хостом.
    # Последнее изменение делает реальная клавиша в фокусе поля Gecko.
    click(browser,sel)
    assert browser.panel("""
        const el=win.document.querySelector(args[0]);
        el.scrollIntoView({block:"center",behavior:"instant"});
        el.focus();
        el.value=args[1]+" ";
        el.setSelectionRange(el.value.length,el.value.length);
        return el===win.document.activeElement;
    """,sel,value)
    subprocess.run(["xdotool","key","BackSpace"],check=True,timeout=4,capture_output=True)
    wait(lambda:browser.panel("return win.document.querySelector(args[0])?.value===args[1];",sel,value),key,5)

def change(name,action,anonymous=True):
    global phase
    phase=name
    assert browser.script(ws['WINDOW']+r"""
        const answer=arguments[0];
        w.__approved=false;
        const observer=dialog=>{
          if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml")return;
          const input=dialog.document.getElementById("password1Textbox");
          if(!input || dialog.Dialog?.args?.title!=="AltNet · Подтверждение изменений")return;
          Services.obs.removeObserver(observer,"common-dialog-loaded");
          dialog.setTimeout(()=>{
            input.value=answer;
            w.__approved=true;
            dialog.document.getElementById("commonDialog").acceptDialog();
          },200);
        };
        Services.obs.addObserver(observer,"common-dialog-loaded");
        return true;
    """,data['password'])
    if action:
        click(browser,'[data-identity-action='+action+']')
    else:
        assert browser.panel("const el=win.document.querySelector('.rep-inline select');el.focus();return el===win.document.activeElement;")
        subprocess.run(["xdotool","key","Down"],check=True,timeout=4,capture_output=True)
    time.sleep(4)
    assert browser.script(ws['WINDOW']+"return w.__approved;")
    wait(lambda:browser.panel("return !win.document.querySelector('[inert],.id-form[aria-busy=true]');"),name,30)
    assert not browser.panel("return !!win.document.querySelector('main[role=alert],.id-form .id-error,.rep-inline [role=alert]');")
    assert visible('[data-tor-vault=open]')==anonymous
    assert browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")!=anonymous
    checks[name]=True

try:
    base=Path(sys.argv[1]).resolve(strict=True)
    assert base.parent==Path("/dev/shm") and base.name.startswith("altnet-gecko-profile.")
    with tempfile.TemporaryDirectory(dir=base) as folder:
        os.environ['HOME']=folder
        db=str(Path(folder)/'appdata/altnet/browser-profile/altnet-workspace.sqlite')
        pids=set()
        for step in range(3):
            phase='launch-'+str(step)
            with ws['session'](Path(folder),executable=sys.argv[2],headless=step!=1 and not dialogs,require_tor_status=False) as browser:
                browser.client.sock.settimeout(100)
                browser.client.call('WebDriver:SetTimeouts',{'script':90000})
                wait(lambda:visible('.altnet-header-actions'),phase,40)
                assert browser.panel("return await win.altNetSecurity.read()")==dict(profile="anon",panic=step==2 and not dialogs,revision=dialog_revision if step==2 and dialogs else 4 if step==2 else 1,sessionLocked=True)
                pids.add(browser.script('return Services.appinfo.processID;'))
                if step==0:
                    phase='seed'
                    assert browser.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0]===null;")
                    phase='seed-account'
                    data=browser.script(fixture,bundle,db,None)
                    if data.get('err'):
                        checks['line']=data['line']
                        raise RuntimeError()
                    continue
                if step==2 and dialogs:
                    phase='reopen-dialog'
                    browser.panel("win.location.hash='#section/profile';return true;")
                    wait(lambda:visible('[data-identity-action=unlock]'),phase,25)
                    field('password',data['password'])
                    click(browser,'[data-identity-action=unlock]')
                    wait(lambda:visible('[data-identity-action=lock]'),phase,30)
                    browser.panel("win.location.hash='#section/messages';return true;")
                    time.sleep(1)
                    if visible(".altnet-mobile-nav__item:nth-child(2)"):
                        click(browser,".altnet-mobile-nav__item:nth-child(2)")
                    phase='contact-list-'+str(step)
                    wait(lambda:visible('[data-dm-contact]'),phase,20)
                    time.sleep(1)
                    click(browser,'[data-dm-contact]')
                    phase='contact-thread-'+str(step)
                    time.sleep(1)
                    checks["selected"]=visible("[data-identity-contact]")
                    checks["thread"]=visible("[data-dm-thread]")
                    checks["compose"]=visible("[data-dm-text]")
                    wait(lambda:browser.panel("return win.document.querySelectorAll('.dm-flow article').length===2&&win.document.querySelector('.dm-flow .dm-art')?.naturalWidth>0;"),phase,25)
                    assert browser.panel("""const d=win.document;
                      return d.querySelector('.dm-flow').innerText.includes('DM-offline-test') &&
                        d.querySelector('.dm-flow .dm-art').naturalWidth>0 &&
                        [...d.querySelectorAll('.dm-status')].every(el=>el.innerText.includes("В очереди")) &&
                        Array.from({length:win.localStorage.length},(_,i)=>win.localStorage.key(i))
                        .filter(k=>k?.startsWith("altnet.device-space.v1."))
                        .some(k=>{const cipher=win.localStorage.getItem(k);return cipher?.length>200&&!cipher.includes("DM-offline-test");});""")
                    checks.update(lockedRestart=True,offlineQueue=True,sticker=True,noPlaintext=True)
                    if recording:
                        phase="reopen-motion"
                        click(browser,".dm-collection>button")
                        wait(lambda:visible(".dm-shelf button[aria-pressed=true]"),phase,10)
                        assert browser.panel("""return win.document.querySelector('.dm-shelf').innerText.includes('MotionQA') &&
                          Array.from({length:win.localStorage.length},(_,i)=>win.localStorage.key(i))
                          .filter(k=>k?.startsWith('altnet.motion.v1.'))
                          .some(k=>!win.localStorage.getItem(k).includes('MotionQA'));""")
                        for _ in range(2):click(browser,".dm-shelf button[aria-label^='Удалить']")
                        wait(lambda:not visible(".dm-shelf button[aria-pressed=true]"),phase,10)
                        checks.update(restoredMotion=True)
                    continue
                if step==2:
                    phase='verify'
                    assert len(pids)==3
                    result=browser.script(fixture,bundle,db,data)
                    if isinstance(result,dict):checks['line']=result.get('line')
                    assert result is True
                    checks.update(restart=True,secretAndTransfer=True)
                    continue
                phase='login'
                browser.panel("win.location.hash='#section/profile';return true;")
                wait(lambda:visible('[data-identity-action=unlock]'),phase,25)
                field('password',data['password'])
                assert browser.panel("return await win.altNetSecurity.openProfile(1)")=='denied'
                assert browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")
                checks['noSyntheticUnlock']=True
                field('password','incorrect-password-qa')
                click(browser,'[data-identity-action=unlock]')
                wait(lambda:visible('.id-form .id-error'),'wrong password',20)
                assert browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")
                checks['wrongPasswordDenied']=True
                field('password',data['password'])
                click(browser,'[data-identity-action=unlock]')
                phase='contact-preview'
                wait(lambda:visible('[data-identity-open=receive]'),phase,30)
                assert visible('[data-tor-vault=open]') and not browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")
                checks['singleLogin']=True
                click(browser,'[data-identity-open=receive]')
                field('card',data['token'])
                click(browser,'[data-identity-action=preview]')
                time.sleep(.8)
                checks['preview']=browser.panel("""
                  const f=win.document.querySelector('[data-identity-action=preview]')?.form;
                  const err=f?.querySelector('.id-error')?.textContent||'';
                  return {present:!!f, text:f?.querySelector('textarea')?.value===args[0],
                          format:err.includes('формат'),otherProfile:err.includes('другому профилю'),
                          message:err.match(/^[А-Яа-яЁё«» .,-]{1,120}$/u)?err:'',
                          valid:f?.checkValidity(), alert:!!f?.querySelector('.id-error'),
                          field:!!win.document.querySelector('[data-identity-field=expectedFingerprint]'),
                          shown:!!win.document.querySelector('.id-preview')};
                """,data['token'])
                assert not checks['preview']['alert']
                field('expectedFingerprint',data['id'])
                change('trust','trust')
                if dialogs:
                    phase='trusted-dialog'
                    browser.panel("win.location.hash='#section/messages';return true;")
                    time.sleep(1)
                    if visible(".altnet-mobile-nav__item:nth-child(2)"):
                        click(browser,".altnet-mobile-nav__item:nth-child(2)")
                    phase='contact-list-'+str(step)
                    wait(lambda:visible('[data-dm-contact]'),phase,20)
                    time.sleep(1)
                    click(browser,'[data-dm-contact]')
                    phase='contact-thread-'+str(step)
                    time.sleep(1)
                    checks["selected"]=visible("[data-identity-contact]")
                    checks["thread"]=visible("[data-dm-thread]")
                    checks["compose"]=visible("[data-dm-text]")
                    wait(lambda:visible('[data-dm-text]'),phase,20)
                    phase='queue-offline'
                    click(browser,'[data-dm-text]')
                    subprocess.run(["xdotool","type","--delay","55","DM-offline-test"],check=True,timeout=8,capture_output=True)
                    wait(lambda:visible("button[data-dm-send]:enabled"),"draft",10)
                    click(browser,'button[data-dm-send]')
                    wait(lambda:visible('.dm-status'),phase,12)
                    phase='sticker'
                    click(browser,'button[title="Стикеры"]')
                    wait(lambda:visible('.dm-stickers button'),phase,10)
                    click(browser,'.dm-stickers button')
                    wait(lambda:browser.panel("return win.document.querySelector('.dm-flow .dm-art')?.naturalWidth>0;"),phase,15)
                    assert browser.panel("return win.document.querySelectorAll('.dm-status').length===2;")
                    dialog_revision=browser.panel("return (await win.altNetSecurity.read()).revision;")
                    checks.update(sent=True,packLoaded=True)
                    phase="media-panel"
                    assert browser.panel("return win.document.querySelectorAll('.dm-record button').length===1 && win.document.querySelector('.dm-record').innerText.includes('Голосовое');")
                    checks["noCameraAnon"]=True
                    assert browser.panel("""try{
                       await win.altNetRecords.batch('message-capture',[{op:'start',key:'voice',value:'anon'}]);return false;
                    }catch{return true;}""")
                    checks["noSyntheticCapture"]=True
                    click(browser,'.dm-collection>button')
                    wait(lambda:browser.panel("return [...win.document.querySelectorAll('.dm-shelf img')].filter(el=>el.naturalWidth>0).length===3;"),phase,12)
                    click(browser,'.dm-shelf button')
                    wait(lambda:visible('[data-dm-send-file]'),phase,12)
                    assert browser.panel("return win.document.querySelector('[data-dm-caption]').value==='GIF'")
                    checks.update(localAnimation=True)
                    click(browser,'.cf-compose button[type=button]')
                    if recording:
                        phase="dedicated-mic"
                        def pulse(*args):
                            return subprocess.check_output(["pactl",*args],timeout=5).decode().strip()
                        # Только тестовый стенд без настоящего устройства ввода.
                        assert pulse("get-default-source")=="auto_null.monitor"
                        token=pulse("load-module","module-null-source","source_name=altnet_qa")
                        assert token.isdigit()
                        try:
                            pulse("set-default-source","altnet_qa")
                            assert pulse("get-default-source")=="altnet_qa"
                            assert browser.script(ws['WINDOW']+r"""
                                const observer=dialog=>{
                                  if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml"||
                                     dialog.Dialog?.args?.title!=="AltNet · Запись")return;
                                  Services.obs.removeObserver(observer,"common-dialog-loaded");
                                  w.__approvedCapture=true;
                                  dialog.setTimeout(()=>dialog.document.getElementById("commonDialog").acceptDialog(),400);
                                };
                                Services.obs.addObserver(observer,"common-dialog-loaded");return true;
                            """)
                            phase="record-start"
                            click(browser,".dm-record button")
                            time.sleep(2.5)
                            checks["approvedCapture"]=browser.script(ws['WINDOW']+"return !!w.__approvedCapture;")
                            checks["recordNotice"]=visible(".dm-record small[role=status]")
                            wait(lambda:visible(".dm-timer") and visible(".dm-record button"),phase,15)
                            phase="recording"
                            time.sleep(6)
                            assert visible(".dm-timer")
                            click(browser,".dm-record button")
                            phase="playback"
                            wait(lambda:browser.panel("return win.document.querySelector('.dm-player audio')?.readyState>0;"),phase,14)
                            click(browser,".dm-transport button")
                            wait(lambda:browser.panel("return win.document.querySelector('.dm-player audio')?.currentTime>0;"),phase,10)
                            checks.update(nativeMic=True,nativePlayback=True)
                            phase="transcribe-local"
                            click(browser,".dm-words button")
                            wait(lambda:visible(".dm-words p") or visible(".dm-words [role=alert]"),phase,120)
                            assert visible(".dm-words p")
                            checks.update(offlineTranscript=True)
                        finally:
                            pulse("set-default-source","auto_null.monitor")
                            pulse("unload-module",token)
                            assert pulse("get-default-source")=="auto_null.monitor"
                        phase="private-library"
                        click(browser,".dm-record>button:last-of-type")
                        click(browser,".dm-collection>button")
                        wait(lambda:visible(".dm-shelf img"),phase,10)
                        assert browser.panel("""
                            const d=win.document,title=d.querySelector('.dm-library input[maxlength="42"]');
                            Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,"value").set.call(title,"MotionQA");
                            title.dispatchEvent(new content.Event("input",Cu.cloneInto({bubbles:true},content)));
                            return true;
                        """)
                        wait(lambda:browser.panel("return !!win.document.querySelector('.dm-options:last-of-type button:enabled');"),phase,8)
                        assert browser.panel("""
                            const d=win.document,el=d.querySelector('.dm-library input[type=file]');
                            const src=d.querySelector('.dm-shelf img').src;
                            if(!src.startsWith('data:image/gif;base64,'))return false;
                            const a=Uint8Array.from(atob(src.split(',')[1]),x=>x.charCodeAt(0));
                            const dt=new content.DataTransfer();
                            dt.items.add(new content.File(Cu.cloneInto([a],content),"source.gif",Cu.cloneInto({type:"image/gif"},content)));
                            el.files=dt.files;
                            el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                            return true;
                        """)
                        wait(lambda:visible(".dm-shelf button[aria-pressed=false]"),phase,120)
                        click(browser,".dm-shelf button[aria-pressed=false]")
                        wait(lambda:visible(".dm-shelf button[aria-pressed=true]"),phase,10)
                        checks.update(privateLibrary=True)
                    time.sleep(2)
                    continue
                contact='button[data-identity-contact]'
                click(browser,contact)
                wait(lambda:visible('.rep-inline select'),'rating',10)
                change('mark',None)
                assert browser.panel("return win.document.querySelector('.rep-inline select').value==='trusted';")
                phase='enroll-preview'
                assert browser.panel("win.document.querySelector('[data-identity-field=request]').closest('details').open=true;return true;")
                field('request',data['request'])
                field('secretCode',data['pairingCode'])
                click(browser,'[data-identity-action=enroll-preview]')
                field('pairingCode',data['pairingCode'])
                change('approve','enroll-approve')
                data['response']=browser.panel("return win.document.querySelector('[data-identity-value=response]').value;")
                assert data['response'].startswith('alt-approved-v2.')
                phase='device-sync'
                assert browser.panel("return await win.altNetSecurity.deviceSyncMode();")=="confirm"
                assert browser.panel("""
                  win.document.querySelector('.id-device-sync').open=true;
                  const select=win.document.querySelector('[data-device-sync-recipient]');
                  select.selectedIndex=1;
                  return !!select.value;
                """)
                assert browser.panel("""
                  const rev=(await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0].revision;
                  const id=win.document.querySelector('[data-device-sync-recipient]').value;
                  try{await win.altNetSecurity.editAccount(1,rev,JSON.stringify({profile:"anon",op:"devicePrepare",id}));return false;}
                  catch{return true;}
                """)
                checks["deviceSyncNoSyntheticEdit"]=True
                change('devicePrepare','device-sync-create')
                phase='device-packet'
                outgoing=browser.panel("return win.document.querySelector('[data-identity-value=device-sync-packet]').value;")
                assert outgoing.startswith("alt-device-sync-v2.")
                packet=browser.script(fixture,bundle,db,{**data,'roundTrip':outgoing})
                if packet.get("err"):
                    checks["line"]=packet.get("line")
                    raise RuntimeError()
                assert browser.panel("""
                  const select=win.document.querySelector('[data-device-sync-sender]');
                  select.value=args[0];return select.value===args[0];
                """,packet['sender'])
                field('device-sync-input',packet['packet'])
                change('deviceReceive','device-sync-receive')
                assert not browser.panel("return !!win.document.querySelector('[data-identity-field=device-sync-input]').value;")
                phase='revoke-preview'
                click(browser,'[data-identity-device] button[aria-label]')
                change('revoke','revoke')
                phase='remove-preview'
                if visible(contact):click(browser,contact)
                click(browser,'section[data-identity-contact] > button.id-link:last-child')
                change('remove','remove-contact')
                assert not visible(contact)
                phase='switch-fast'
                click(browser,'.an-profile-options button:last-child')
                wait(lambda:visible('[data-identity-action=unlock]'),phase,25)
                assert browser.panel("return await win.altNetSecurity.read()")==dict(profile="fast",panic=False,revision=2,sessionLocked=True)
                field('password',data['password'])
                click(browser,'[data-identity-action=unlock]')
                wait(lambda:visible('[data-identity-action=lock]'),phase,25)
                assert not visible('[data-tor-vault=open]') and browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")
                checks['fastStaysLocked']=True
                assert browser.panel("return await win.altNetSecurity.deviceSyncMode();")=="confirm"
                assert not browser.panel("return !!win.document.querySelector('.id-device-sync input[type=checkbox]');")
                phase='fast-device-prepare'
                assert browser.panel("""
                  win.document.querySelector('.id-device-sync').open=true;
                  const select=win.document.querySelector('[data-device-sync-recipient]');
                  select.selectedIndex=1;return !!select.value;
                """)
                change('fastDevicePrepare','device-sync-create',False)
                phase='fast-device-response'
                outgoing=browser.panel("return win.document.querySelector('[data-identity-value=device-sync-packet]').value;")
                packet=browser.script(fixture,bundle,db,{**data,'roundTrip':outgoing,'testProfile':'fast'})
                if packet.get("err"):
                    checks["line"]=packet.get("line")
                    raise RuntimeError()
                assert browser.panel("""
                  const select=win.document.querySelector('[data-device-sync-sender]');
                  select.value=args[0];return select.value===args[0];
                """,packet['sender'])
                field('device-sync-input',packet['packet'])
                change('fastDeviceReceive','device-sync-receive',False)
                assert not browser.panel("return !!win.document.querySelector('[data-identity-field=device-sync-input]').value;")
                phase='switch-anon'
                click(browser,'.an-profile-options button:first-child')
                wait(lambda:visible('[data-identity-action=unlock]'),phase,25)
                field('password',data['password'])
                click(browser,'[data-identity-action=unlock]')
                wait(lambda:visible('[data-tor-vault=open]'),phase,25)
                phase='panic'
                click(browser,'button[title*="fail-closed"]')
                wait(lambda:browser.panel("const s=await win.altNetSecurity.read();return s.panic && s.sessionLocked;"),phase,25)
                checks['panicClosed']=True
    print(json.dumps(dict(ok=True,checks=checks)),flush=True)
except Exception as exc:
    if isinstance(exc,AssertionError) and str(exc).startswith("Timed out: "):
        checks["timedOut"]=str(exc)[:65]
    checks['driverLine']=__import__('traceback').extract_tb(exc.__traceback__)[-1].lineno
    time.sleep(2)
    print(json.dumps(dict(ok=False,phase=phase,kind=type(exc).__name__,checks=checks)),flush=True)
