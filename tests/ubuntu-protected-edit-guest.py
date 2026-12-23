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

def story_audience(step):
    global phase
    phase="story-audience-"+str(step)
    wait(lambda:visible('.story-entry button[aria-label="Создать историю"]'),phase,20)
    if step==1:
        click(browser,'.story-entry button[aria-label="Создать историю"]')
        wait(lambda:visible('.story-members label input'),phase,12)
        assert browser.panel("""const d=win.document;return d.querySelector('.story-sheet [type=submit]').disabled&&
          !d.querySelector('.story-sheet input[type=file]').accept.includes('video')&&
          !d.querySelector('.story-sheet .dm-record');""")
        click(browser,'.story-members input')
        click(browser,'.story-rights label:last-child input')
        click(browser,'.story-sheet textarea')
        subprocess.run(["xdotool","type","--delay","50","Private-Story-TEST"],check=True,timeout=8,capture_output=True)
        click(browser,'.story-sheet .reel-add')
        click(browser,'.reel-tools summary')
        click(browser,'.reel-picker button:nth-child(2)')
        click(browser,'.reel-tools summary')
        assert browser.panel("""const el=win.document.querySelector('.reel-tools select');
          el.value='1';el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));return true;""")
        click(browser,'.story-sheet [aria-label="Добавить кадр"]')
        click(browser,'.story-sheet textarea')
        subprocess.run(["xdotool","type","--delay","45","Second-Frame-TEST"],check=True,timeout=10,capture_output=True)
        click(browser,'.reel-pin input')
        click(browser,'.pin-design input')
        subprocess.run(["xdotool","type","--delay","45","Cover-TEST"],check=True,timeout=10,capture_output=True)
        click(browser,'.pin-design [aria-label="Обложка · Глубина"]')
        click(browser,'.pin-design [aria-label="Знак · Горы"]')
        click(browser,'.reel-archive input')
        click(browser,'.story-sheet [type=submit]')
        wait(lambda:visible('.story-sheet .story-row'),phase,15)
        checks["privateSelection"]=True
    else:
        click(browser,'.story-track button')
        wait(lambda:visible('.story-sheet .story-row'),phase,15)
    click(browser,'.story-sheet .story-row')
    wait(lambda:browser.panel("return !!win.document.querySelector('.story-focus')?.innerText.includes('Private-Story-TEST');"),phase,15)
    assert browser.panel("""const d=win.document;return Array.from({length:win.localStorage.length},(_,i)=>win.localStorage.key(i))
      .filter(k=>k?.startsWith('altnet.device-space.v1.'))
      .some(k=>!win.localStorage.getItem(k).includes('Private-Story-TEST'));""")
    assert visible(".story-focus .story-badge")
    checks["sevenDayPin"+str(step)]=True
    phase="story-archive-"+str(step)
    assert browser.panel("""const d=win.document;return Array.from({length:win.localStorage.length},(_,i)=>win.localStorage.key(i))
      .filter(k=>k?.startsWith('altnet.stories.v1.'))
      .some(k=>!win.localStorage.getItem(k).includes('Second-Frame-TEST'));""")
    click(browser,'.story-sheet nav button:last-child')
    wait(lambda:visible('.reel-history .story-row'),phase,20)
    click(browser,'.reel-history .story-row')
    wait(lambda:browser.panel("return win.document.querySelector('.reel-history .reel-stamp')?.naturalWidth>0;"),phase,18)
    # Исчезновение старого кадра по таймеру само по себе не доказывает переход.
    animated=browser.panel("""const stage=win.document.querySelector('.reel-history .story-stage');
        for (const type of ['animationstart','animationend']){
          stage.addEventListener(type, ev=>{
            if(ev.animationName==='pin-leave' && ev.target.matches('.story-back[inert][aria-hidden=true]'))
              stage.setAttribute('data-test-'+type,'yes');
          },true);
        }
        return !win.matchMedia('(prefers-reduced-motion: reduce)').matches;""")
    click(browser,'.reel-player .reel-controls button:nth-child(2)')
    wait(lambda:browser.panel("return win.document.querySelector('.reel-player audio')?.currentTime>0;"),phase,20)
    if browser.panel("return win.document.querySelector('.reel-title')?.textContent==='Private-Story-TEST';"):
        click(browser,'[aria-label="Следующий кадр"]')
    wait(lambda:browser.panel("return win.document.querySelector('.reel-title')?.textContent==='Second-Frame-TEST';"),phase,12)
    wait(lambda:not visible(".story-back"),phase,5)
    played=visible(".story-stage[data-test-animationstart][data-test-animationend]")
    assert played==animated
    checks[("crossfade" if animated else "reducedMotion")+str(step)]=True
    checks["archiveMusic"+str(step)]=True
    if step==1:
        click(browser,'.reel-history>.reel-controls button:nth-child(2)')
    wait(lambda:browser.panel("return !!win.document.querySelector('.reel-history>.reel-controls')?.innerText.includes('Открепить');"),phase,15)
    checks["archivePinned"+str(step)]=True
    click(browser,'.story-sheet nav button:nth-last-child(2)')
    wait(lambda:visible('.music-item'),phase,12)
    click(browser,'.music-item button')
    wait(lambda:browser.panel("return win.document.querySelector('.music-listen audio')?.currentTime>0;"),phase,20)
    checks["libraryMusic"+str(step)]=True
    phase="story-trim-"+str(step)
    # First cut a built-in composition. After restart re-open the saved Opus
    # through the installed scanner and Gecko's real OfflineAudioContext.
    click(browser,'.music-item button:nth-child(2)')
    wait(lambda:visible('.cut-scope') or visible('.story-cut [role=alert]'),phase,200)
    assert visible('.cut-scope')
    if step==1:
        click(browser,'.cut-presets button')
        click(browser,'.cut-scope')
        wait(lambda:browser.panel("return Number(win.document.querySelector('.story-cut input[type=range]').value)>0 && win.document.querySelector('.story-cut audio')?.duration===5;"),phase,15)
        click(browser,'.story-cut .cut-use')
        wait(lambda:visible('.music-item') or visible('.story-cut [role=alert]'),phase,200)
        assert visible('.music-item')
        assert browser.panel("return win.document.querySelectorAll('.music-item').length===4;")
    else:
        wait(lambda:browser.panel("return Math.abs(win.document.querySelector('.story-cut audio')?.duration-5)<0.12;"),phase,15)
        click(browser,'.story-cut strong button')
    checks["musicCut"+str(step)]=True
    click(browser,'.story-sheet button[aria-label="Закрыть истории"]')
    phase="story-profile-"+str(step)
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:browser.panel("return win.document.querySelectorAll('[data-profile-card=self] .profile-pins button').length===2;"),phase,22)
    assert browser.panel("""return [...win.document.querySelectorAll('.profile-pins button')].every(b=>
        b.querySelector('b').textContent==='Cover-TEST'&&b.querySelector('.pin-medal').dataset.palette==='3');""")
    click(browser,'.profile-pins>div:last-child button')
    wait(lambda:visible('.story-focus .reel-title'),phase,25)
    click(browser,'[aria-label="Закрыть закрепление"]')
    checks["profilePins"+str(step)]=True
    browser.panel("win.location.hash='#section/messages';return true;")
    time.sleep(1)
    if visible(".altnet-mobile-nav__item:nth-child(2)"):
        click(browser,".altnet-mobile-nav__item:nth-child(2)")
    wait(lambda:visible('[data-dm-contact]'),phase,22)
    checks["privateStory"+str(step)]=True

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
                    if recording:
                        story_audience(step)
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
                        phase="reopen-artwork"
                        click(browser,'.dm-studio summary')
                        wait(lambda:browser.panel("return win.document.querySelector('.dm-studio img')?.naturalWidth===30 && win.document.querySelector('.dm-flow').innerText.includes('🚀');"),phase,15)
                        checks["reopenedCutoutAndEmoji"]=True
                        click(browser,'.dm-studio summary')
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
                    if recording:
                        story_audience(step)
                    click(browser,'[data-dm-contact]')
                    phase='contact-thread-'+str(step)
                    time.sleep(1)
                    checks["selected"]=visible("[data-identity-contact]")
                    checks["thread"]=visible("[data-dm-thread]")
                    checks["compose"]=visible("[data-dm-text]")
                    wait(lambda:visible('[data-dm-text]'),phase,20)
                    if recording:
                        phase="emoji-catalog"
                        click(browser,'button[title="Эмодзи"]')
                        wait(lambda:visible(".emoji-grid button"),phase,20)
                        assert browser.panel("""const d=win.document,el=d.querySelector('.dm-emoji input[type=search]');
                            Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(el,"ракета");
                            el.dispatchEvent(new content.Event("input",Cu.cloneInto({bubbles:true},content)));
                            return true;""")
                        wait(lambda:browser.panel("return win.document.querySelector('.emoji-grid button')?.textContent==='🚀';"),phase,12)
                        click(browser,".emoji-grid button")
                        wait(lambda:browser.panel("return win.document.querySelector('[data-dm-text]').value==='🚀';"),phase,10)
                        click(browser,'button[title="Эмодзи"]')
                        checks["nativeEmoji"]=True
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
                        phase="stamp-editor"
                        click(browser,'.dm-studio summary')
                        import struct,zlib,base64
                        photo=root/"subject-photo.jpg"
                        if photo.exists():
                            phase="subject-photo"
                            assert browser.panel("""const el=win.document.querySelector('.dm-studio input[type=file]');
                                const a=Uint8Array.from(atob(args[0]),x=>x.charCodeAt(0)),dt=new content.DataTransfer();
                                dt.items.add(new content.File(Cu.cloneInto([a],content),"source.jpg",Cu.cloneInto({type:"image/jpeg"},content)));
                                el.files=dt.files;
                                el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                                return true;""",base64.b64encode(photo.read_bytes()).decode())
                            wait(lambda:visible("[data-stamp-object]"),phase,135)
                            click(browser,'[data-stamp-object]')
                            wait(lambda:visible('[data-stamp-object="photo"]'),phase,40)
                            wait(lambda:browser.panel("""const el=win.document.querySelector('.stamp-editor canvas');
                                const ctx=el.getContext('2d'),alpha=(x,y)=>ctx.getImageData(el.width*x,el.height*y,1,1).data[3];
                                return alpha(.48,.35)>220&&alpha(.06,.3)===0&&alpha(.82,.92)===0;"""),phase,15)
                            checks["photoModel"]=True
                            click(browser,'.stamp-editor .dm-options:last-child button:last-child')
                            wait(lambda:not visible(".stamp-editor"),phase,10)
                            phase="stamp-editor"
                        def block(name,data):
                            return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data))
                        rows=b"".join(bytes(1)+b"".join(bytes([242,71,84] if 9<=x<39 and 9<=y<39 else [49,171,93]) for x in range(48)) for y in range(48))
                        png=bytes.fromhex("89504e470d0a1a0a")+block(b"IHDR",struct.pack(">IIBBBBB",48,48,8,2,0,0,0))+block(b"IDAT",zlib.compress(rows))+block(b"IEND",b"")
                        assert browser.panel("""const el=win.document.querySelector('.dm-studio input[type=file]');
                            const a=Uint8Array.from(atob(args[0]),x=>x.charCodeAt(0)),dt=new content.DataTransfer();
                            dt.items.add(new content.File(Cu.cloneInto([a],content),"source.png",Cu.cloneInto({type:"image/png"},content)));
                            el.files=dt.files;
                            el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                            return true;""",base64.b64encode(png).decode())
                        wait(lambda:visible("[data-stamp-cut]"),phase,105)
                        click(browser,'[data-stamp-object]')
                        wait(lambda:browser.panel("""const c=win.document.querySelector('.stamp-editor canvas').getContext('2d');
                            return c.getImageData(0,0,1,1).data[3]===0&&c.getImageData(22,22,1,1).data[3]===255;"""),phase,12)
                        checks["subjectDetected"]=True
                        click(browser,'.stamp-editor [title="Сбросить"]')
                        click(browser,'[data-stamp-cut]')
                        click(browser,'[data-stamp-save]')
                        wait(lambda:browser.panel("return win.document.querySelector('.dm-studio .dm-art')?.naturalWidth===30;"),phase,20)
                        click(browser,'.dm-studio summary')
                        checks["nativeCutout"]=True
                        phase="dedicated-mic"
                        def pulse(*args):
                            return subprocess.check_output(["pactl",*args],timeout=25).decode().strip()
                        # Только тестовый стенд без настоящего устройства ввода.
                        assert pulse("get-default-source")=="auto_null.monitor"
                        phase="load-test-source"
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
                            # После выдачи разрешения на медленной ВМ инициализация
                            # PulseAudio ещё может идти. Проверяем настоящий захват.
                            phase="mic-reading"
                            def live_input():
                                return any(row.get("name")=="altnet_qa" and row.get("state")=="RUNNING"
                                           for row in json.loads(pulse("-f","json","list","sources")))
                            wait(live_input,phase,18)
                            checks["inputRunning"]=True
                            phase="recording"
                            time.sleep(9)
                            assert visible(".dm-timer") and live_input()
                            click(browser,".dm-record button")
                            phase="audio-ready"
                            def playable():
                                state=browser.panel("""
                                    const d=win.document,el=d.querySelector('.dm-player audio');
                                    return {audioPresent:!!el,readyState:el?.readyState??0,mediaError:el?.error?.code??0,
                                      recordError:!!d.querySelector('.dm-record small[role=status]')};""")
                                checks.update(state)
                                assert not state["recordError"] and not state["mediaError"]
                                return state["readyState"]>0
                            wait(playable,phase,30)
                            phase="playback"
                            checks["audioReady"]=True
                            click(browser,".dm-transport button")
                            wait(lambda:browser.panel("return win.document.querySelector('.dm-player audio')?.currentTime>0;"),phase,20)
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
    stack=__import__('traceback').extract_tb(exc.__traceback__)
    if len(stack)>1:checks["callerLine"]=stack[-2].lineno
    time.sleep(2)
    print(json.dumps(dict(ok=False,phase=phase,kind=type(exc).__name__,checks=checks)),flush=True)
