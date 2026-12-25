"""Три одноразовых устройства одной анонимной карточки. Приватные ключи остаются в ВМ."""
import base64,hashlib,os,runpy,subprocess,sys,tempfile,time,traceback
from contextlib import ExitStack
from pathlib import Path
root=Path(__file__).parent
m=runpy.run_path(str(root/('mailbox-tools.py' if __name__=='__main__' else 'ubuntu-mailbox-guest.py')))
ws=m['ws'];click=m['click'];wait=m['wait'];send=m['send'];read=m['read']
ctx=m['action'].__globals__
phase='open'

def profile():
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:m['visible']('.id-device-sync summary'),'devices',25)
    browser.panel("win.document.querySelector('.id-device-sync').open=true;return true;")
    wait(lambda:m['visible']('[data-tor-own] button'),'device buttons',15)

def login():
    global phase
    phase='login'
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:m['visible']('[data-identity-action=unlock]'),phase,30)
    browser.panel("win.document.querySelector('[data-identity-field=password]').value=args[0];return true;",m['password'])
    click(browser,'[data-identity-action=unlock]')
    profile()

def select(peer,enabled,*,reputation=False):
    global phase
    phase='pair'
    if reputation:
        check()
        wait(lambda:m['visible']('.rep-page [data-own-exchange] summary'),phase,15)
        if not browser.panel("return win.document.querySelector('.rep-page [data-own-exchange]').open;"):
            click(browser,'.rep-page [data-own-exchange] summary')
    else:
        profile()
    assert len(peer)==64 and all(c in '0123456789abcdef' for c in peer)
    sel='[data-tor-own="'+peer+'"] button'
    before='Включить' if enabled else 'Отключить'
    wait(lambda:browser.panel("const e=win.document.querySelector(args[0]);return !!e&&!e.disabled&&e.innerText===args[1];",sel,before),phase,20)
    m['action']('pair',{},sel)
    wait(lambda:browser.panel("const e=win.document.querySelector(args[0]);return !!e&&!e.disabled&&e.innerText!==args[1];",sel,before),phase,35)

def check():
    global phase
    phase='state'
    browser.panel("win.location.hash='#section/reputation';return true;")
    wait(lambda:m['visible']('.rep-page'),'reputation',25)
    return browser.panel("""
      const s=await win.altNetSecurity.mailStatus(),p=(s?.peers??[]).filter(p=>p.own);
      const labels=[...win.document.querySelectorAll('.rep-list .rep-item strong')].map(e=>e.textContent);
      const options=win.document.querySelectorAll('[data-reputation-target-contact] option');
      const count=win.document.querySelector('[data-reputation-received-count]')?.innerText??'';
      return {phase:s?.phase??'locked',enabled:p.length,connected:p.filter(r=>r.lastSeen>0).length,
       startup:p.filter(r=>r.startup===true).length,
       probes:p.reduce((n,r)=>n+(r.probes||0),0),
       contact:options.length===3&&options[2].textContent.includes('Кедр'),vote:count.endsWith('· 1'),
       confirmed:p.filter(r=>r.state==='synced').length,errors:p.filter(r=>r.state==='error').length,
       review:p.reduce((n,r)=>n+(r.review||0),0),count:labels.length,
       transport:s?.transport??'none',changes:['После паузы','Повтор 2','Повтор 3'].filter(label=>labels.includes(label)).length,
       marks:[1,2,3].filter(i=>labels.includes('Узел '+i)),custom:labels.includes('После паузы')};
    """)

def verify():
    global phase
    phase='verify-vote'
    check()
    if sys.platform=='win32':
        assert browser.panel("""
            const el=win.document.querySelector('[data-reputation-target-contact]');
            el.selectedIndex=1;el.dispatchEvent(new content.Event('change',{bubbles:true}));
            return el.selectedIndex===1;
        """)
    else:
        click(browser,'[data-reputation-target-contact]')
        subprocess.run(['xdotool','key','Home','Down','Return'],timeout=5,check=True,capture_output=True)
    wait(lambda:browser.panel("return win.document.querySelector('[data-reputation-target-contact]').selectedIndex===1;"),phase,8)
    click(browser,'[data-reputation-summary]')
    wait(lambda:browser.panel("""return win.document.querySelector('[data-reputation-count=trusted] dd')?.textContent==='1' &&
        win.document.querySelector('.rep-summary li')?.textContent.includes('Сигнал');"""),phase,15)

def verify_showcase():
    global phase
    phase='showcase'
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:m['visible']('button[data-identity-contact]'),phase,25)
    click(browser,'button[data-identity-contact]')
    sel='[data-profile-card="contact"]'
    wait(lambda:m['visible'](sel+' .pc-bio'),phase,20)
    click(browser,sel+' [data-card-tab="materials"]')
    wait(lambda:m['visible'](sel+' [data-card-material]'),phase,15)
    assert browser.panel("""
        const c=win.document.querySelector('[data-profile-card=contact]');
        return c.querySelector('.pc-name span').innerText==='Кедр' &&
          c.querySelector('.pc-bio').innerText==='Обсерватория на Севере' &&
          !!c.querySelector('.bm-mark[data-glyph=comet][data-palette=frost]') &&
          c.querySelector('.pc-cid b').innerText==='Звёздная карта' &&
          c.querySelector('.pc-cid code').textContent===args[0];
    """,m['material'])
    click(browser,'section[data-identity-contact] button.id-back')

def mark(index=1):
    global phase
    assert index in (1,2,3)
    label='После паузы' if index==1 else f'Повтор {index}'
    material=m['material'] if index==1 else 'b'+base64.b32encode(
        bytes([1,85,18,32])+hashlib.sha256(label.encode()).digest()).decode().lower().rstrip('=')
    phase='mark'
    check()
    click(browser,'.rep-tabs button:last-child')
    wait(lambda:m['visible']('.rep-composer input[placeholder="bafy…"]'),phase,10)
    for selector,value in (('.rep-composer input[placeholder="bafy…"]',material),
                           ('.rep-composer input[maxlength="120"]',label)):
        click(browser,selector)
        browser.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',value)
        subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True,timeout=5,capture_output=True)
        wait(lambda:browser.panel("return win.document.querySelector(args[0]).value===args[1];",selector,value),phase,10)
    m['action']('mark',{},'.rep-composer button.rep-save')
    wait(lambda:check()['changes']==index,'mark applied',35)

def seed():
    global phase
    phase='enroll'
    assert browser.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0]===null;")
    answer=m['begin_identity'](browser,(root/'device-fixture.js').read_text(encoding='utf-8'))
    send(status='request',request=answer)
    setup=read()
    ctx['managed']=setup.pop('bridges',False) is True
    send(status='saved',**save_identity(browser,setup))

def save_identity(browser,setup):
    linked=setup.pop("linked",False)
    item=browser.script(ws['WINDOW']+"""
        const f=w.__seedMail;if(!arguments[1])delete w.__seedMail;
        return arguments[0].requests?f.primary(arguments[0].requests):
            f.secondary(arguments[0].response,arguments[0].id,arguments[0].index);""",setup,linked)
    if linked:
        row=browser.script(ws['WINDOW']+"""
          const f=w.__seedMail;delete w.__seedMail;
          return f.replica(arguments[0],arguments[1],null);
        """,item['row']['vault'],setup.get('index',1))
        assert browser.panel("win.localStorage.setItem(args[0],args[1]);return win.localStorage.getItem(args[0])===args[1];",row['name'],row['value'])
        assert browser.panel("for(const [k,v] of Object.entries(args[0]))win.localStorage.setItem(k,v);return true;",row["parts"])
        Path(os.environ["HOME"]).joinpath("synthetic-slot").write_text(row["name"])
    assert browser.panel("return (await win.altNetRecords.batch('altnet-account-v1',[{op:'put',key:'current',value:{expected:0,next:args[0]}}]))[0]===true;",item.pop('row'))
    return item

def day_journey(reopen=False):
    """Проверяем результат действия в интерфейсе. В журнале только этапы и количество нажатий."""
    global phase
    actions=[]
    clicks=0
    def see(selector):
        wait(lambda:m['visible'](selector),phase,18)
    def press(selector):
        nonlocal clicks
        see(selector)
        click(browser,selector)
        clicks+=1
    def rail(label):
        press('.an-rail-link[aria-label="'+label+'"]')
    def fill(selector,text,submit=False):
        press(selector)
        browser.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',text)
        subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True,timeout=5,capture_output=True)
        wait(lambda:browser.panel("return win.document.querySelector(args[0]).value===args[1];",selector,text),phase,10)
        if submit:
            subprocess.run(["xdotool","key","--clearmodifiers","Return"],check=True,timeout=5,capture_output=True)
    phase='day-open'
    if not reopen:
        rail('Лента')
        press('.gs-welcome button:last-child')
        see('.gs-dialog[open] article li')
        press('.gs-dialog .gs-action')
        actions.append('guide')
    else:
        rail('Музыка')
    phase='day-playlist'
    see('[data-media-section=music] .ms-library')
    press('[data-video-tab="Плейлисты"]')
    title='В дорогу'
    if not reopen:
        fill('.ms-form input[aria-label="Плейлист"]',title,True)
    wait(lambda:browser.panel("return win.document.querySelector('.ms-info h1')?.textContent===args[0];",title),phase,15)
    actions.append('restore' if reopen else 'playlist')
    if not reopen:
        phase='day-duplicate'
        # Та же коллекция с другим регистром. Поле нельзя очищать при ошибке.
        field='.ms-form input[aria-label="Плейлист"]'
        fill(field,title.upper(),True)
        see('form.ms-form [role=alert]')
        assert browser.panel("""
            const d=win.document;
            return d.querySelector(args[0]).value===args[1].toUpperCase()&&
              d.querySelector('.ms-info h1').textContent===args[1]&&
              d.querySelector('form.ms-form [role=alert]').textContent.includes('уже есть');
        """,field,title)
        actions.append('duplicate')
        phase='day-cancel'
        press('button[aria-label="Удалить плейлист"]')
        press('.ms-library > form.ms-form button[aria-label="Удалить плейлист"] + button')
        wait(lambda:not m['visible']('.ms-library > form.ms-form button[aria-label="Удалить плейлист"] + button'),phase,10)
        see('.ms-form button[aria-pressed=true]')
        actions.append('cancelDelete')
        phase='day-sound'
        # Три синтетических файла без доступа к диску. Выбор папки ОС здесь не тестируется.
        assert browser.panel("""
          const el=win.document.querySelector('[data-local-music]');
          const dt=new content.DataTransfer(),b=new Uint8Array(44+16000*2*10),v=new DataView(b.buffer);
          function text(i,t){for(let j=0;j<t.length;j++)b[i+j]=t.charCodeAt(j);}
          text(0,'RIFF');v.setUint32(4,b.length-8,true);text(8,'WAVEfmt ');
          v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);
          v.setUint32(24,16000,true);v.setUint32(28,32000,true);
          v.setUint16(32,2,true);v.setUint16(34,16,true);text(36,'data');v.setUint32(40,b.length-44,true);
          for(let i=44;i<b.length;i+=2)v.setInt16(i,200*Math.sin(i*.05),true);
          for(const [name,bytes] of [['one.wav',b],['bad.wav',b.slice(0,8)],['two.wav',b]]){
            dt.items.add(new content.File(Cu.cloneInto([bytes],content),name,Cu.cloneInto({type:'audio/wav'},content)));
          }
          el.files=dt.files;
          el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
          return true;
        """)
        def track(label):
            wait(lambda:browser.panel("""
              const d=win.document,el=d.querySelector('.lm-deck audio');
              return !!el&&el.src.startsWith('blob:')&&el.readyState>=2&&
                d.querySelector('.lm-deck bdi').textContent.includes(args[0]);
            """,label),phase,15)
        track('one.wav')
        press('.lm-deck [aria-label="Следующий трек"]')
        track('two.wav')
        wait(lambda:browser.panel("return win.document.querySelector('.lm-deck [role=status]')?.textContent.includes('Пропущено');"),phase,8)
        press('.lm-deck [aria-label="Свернуть плеер"]')
        see('.lm-deck [aria-label="Развернуть плеер"]')
        actions.append('skipBadTrack')
        phase='day-mail'
        rail('Почта')
        see('.im-address')
        see('.lm-deck [aria-label="Развернуть плеер"]')
        press('.lm-deck [aria-label="Развернуть плеер"]')
        track('two.wav')
        press('.lm-deck [aria-label="Закрыть локальный плеер"]')
        wait(lambda:not m['visible']('.lm-deck'),phase,10)
        actions.append('mail')
        phase='day-browser'
        rail('Браузер .alt')
        search='.bd-start input'
        fill(search,'alt://site/private')
        press('.bd-scope button:nth-child(2)')
        wait(lambda:browser.panel("return win.document.querySelector(args[0])?.value==='';",search),phase,10)
        fill(search,'mail.alt',True)
        see('.bd-start [role=alert]')
        assert not m['visible']('.tw-visit')
        actions.append('blockedInternal')
        phase='day-preview'
        fill(search,'music for work',True)
        press('.tw-visit summary')
        see('.tw-visit bdi')
        assert browser.panel("return win.document.querySelector('.tw-visit bdi').textContent.startsWith('https://duckduckgo.com/');")
        press('.tw-visit footer button:last-child')
        wait(lambda:not m['visible']('.tw-visit'),phase,10)
        actions.append('cancelVisit')
        phase='day-back'
        press('.browser-return')
        see('.im-address')
        actions.append('returnToMail')
    phase='day-settings'
    rail('Профиль')
    see('.gs-panel')
    for name in ('space','bridge'):
        selector='[data-settings-'+name+']'
        if not m['visible'](selector+'[open] > p'):
            press(selector+' > summary')
        see(selector+'[open] > p')
        press(selector+' > summary')
        actions.append(name)
    profile()
    return dict(actions=actions,clicks=clicks)


def visit_sections(offset):
    """Фиксируем отрисовку конкретного содержимого, а не только смену адреса."""
    global phase
    screens=[
        ("profile","[data-identity-action=lock]"),("feed",".an-overview"),
        ("messages","[data-dialog-empty],.an-preferences,.dm-panel"),("servers",".cm-empty h1,.cm-room"),
        ("video","[data-video-hub=anon][data-media-section=video]"),("music","[data-video-hub=anon][data-media-section=music]"),("explore","[data-communities]"),
        ("mail",".im-address"),("reputation",".rep-page"),
        ("security","[data-security-center=anon]"),
        ("builder",".builder-sidebar .studio-widgets,button[aria-label='Открыть панель виджетов']"),
        ("browser",".browser-return"),
    ]
    assert offset in (0,4,8)
    rows=[]
    for _ in range(4):
        for name,selector in screens[offset:]+screens[:offset]:
            phase="load-"+name
            start=time.monotonic()
            browser.panel("win.location.hash='#section/'+args[0];return true;",name)
            wait(lambda:browser.panel("""
              const [name,selector]=args,d=win.document;
              const active=name==='browser'||name==='builder'||d.querySelector('[data-section="'+name+'"]');
              return !!active && [...d.querySelectorAll(selector)].some(el=>el.getClientRects().length &&
                  win.getComputedStyle(el).visibility!=='hidden');
            """,name,selector),phase,20)
            rows.append([name,round(1000*(time.monotonic()-start))])
            time.sleep(.92)
    profile()
    return rows


def run():
    global phase,browser
    base=Path(sys.argv[1]).resolve(strict=True)
    assert base.parent==Path('/dev/shm') and base.name.startswith('altnet-gecko-profile.')
    ctx['linux']=Path(sys.argv[2]).resolve(strict=True).parent/'Browser/altnet-linux'
    with tempfile.TemporaryDirectory(dir=base) as folder, ExitStack() as stack:
        os.environ['HOME']=folder
        os.environ['TMPDIR']=folder
        os.umask(0o077)
        for step in range(5):
            if step==1 and ctx['managed']:
                m['start_manager'](stack)
            expected=ctx['bridge_runtime'].RUNTIME/'socks' if step and ctx['managed'] else None
            phase='open'
            with ws['session'](Path(folder),executable=sys.argv[2],headless=step==0,
                               require_tor_status=False,expected_socket=expected) as browser:
                ctx['browser']=browser
                ctx['browser_pid']=browser.script('return Services.appinfo.processID;')
                browser.client.sock.settimeout(100)
                wait(lambda:m['visible']('.altnet-header-actions'),phase,40)
                if step==0:
                    seed()
                    continue
                login()
                locked=False
                send(status='ready')
                while True:
                    phase='waiting'
                    msg=read()
                    op=msg['op']
                    if op in ('restart','finish'):
                        if not locked:m['lock']()
                        if op=='finish':return
                        break
                    if op=='replica':
                        phase='replica'
                        slot=Path(os.environ["HOME"]).joinpath("synthetic-slot").read_text()
                        sealed=browser.panel("""return {
                            parts:Object.fromEntries(Array.from({length:win.localStorage.length},(_,i)=>win.localStorage.key(i))
                              .filter(k=>k?.startsWith("altnet.device-part.v1.")).map(k=>[k,win.localStorage.getItem(k)])),
                            value:win.localStorage.getItem(args[0]),
                            mail:win.localStorage.getItem(args[0].replace('device-space','profile-mail')),
                            vault:(await win.altNetRecords.batch('altnet-account-v1',[{op:'read',key:'current'}]))[0].vault,
                            alert:!!win.document.querySelector('[data-login-alert]'),
                            amber:win.document.documentElement.dataset.accent==='amber'
                        };""",slot)
                        m['begin_identity'](browser,(root/'device-fixture.js').read_text(encoding='utf-8'))
                        info=browser.script(ws['WINDOW']+"""
                          const f=w.__seedMail;delete w.__seedMail;
                          return f.replica(arguments[0],0,arguments[1],arguments[2],arguments[3]);
                        """,sealed['vault'],sealed['value'],sealed['mail'],sealed['parts'])
                        send(status='replica',info={**info,'alert':sealed['alert'],'amber':sealed['amber']})
                        continue
                    if op=='dismiss':
                        phase='dismiss'
                        for _ in range(3):
                            if not m['visible']("[data-login-alert]"):break
                            click(browser,"[data-login-alert] button:last-child")
                            time.sleep(.6)
                        wait(lambda:not m['visible']("[data-login-alert]"),phase,15)
                        send(status='done')
                        continue
                    if op=='day':
                        assert not locked
                        send(status='journey',result=day_journey(msg.get('reopen',False)))
                        continue
                    if op=='sections':
                        assert not locked
                        send(status='visited',rows=visit_sections(msg['offset']))
                        continue
                    if op=='check':
                        current=check()
                        startup=m['mailbox_sample']() if ctx['managed'] and current['phase']=='bridge' else None
                        send(status='state',state=current,bridge=m['bridge_sample'](),mailboxBootstrap=startup)
                        continue
                    if op=='live-mark':
                        pair=m['private_pair']()
                        assert len(pair)==2
                        mark(msg['index'])
                        send(status='live-marked',kept=pair==m['private_pair']())
                        continue
                    if op=='verify-bridge':
                        assert ctx['managed']
                        send(status='verified',transport=m['verify_bridge']())
                        continue
                    if op in ('on','off'):select(msg['peer'],op=='on')
                    elif op=='lock':
                        m['lock']();locked=True
                        wait(lambda:not m['private_pair'](),'stop',25)
                    elif op=='mark':mark(msg.get('index',1))
                    elif op=='verify':verify()
                    elif op=='showcase':verify_showcase()
                    else:raise ValueError()
                    send(status='done')
        raise RuntimeError()

if __name__=='__main__':
    try:
        run();send(status='finished')
    except Exception as e:
        lines=[f.lineno for f in traceback.extract_tb(e.__traceback__) if Path(f.filename).parent==root]
        send(status='failed',phase=phase,step=ctx.get('phase'),lines=lines,kind=type(e).__name__)
        sys.exit(1)
