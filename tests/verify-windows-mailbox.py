"""Проверка изолированной копии AltNet Windows. Без подмены Tor, жестов и криптографии."""
import argparse
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile

HERE = Path(__file__).resolve().parent
tools = runpy.run_path(str(HERE/'verify-mailbox-3vm.py'))
qa = tools['qa']
ui = runpy.run_path(str(HERE/'ubuntu-mailbox-guest.py'))['login'].__globals__
ws = ui['ws']
wait = ws['wait']
started = time.monotonic()
report = dict(installed=False, testOnly=True, userProfile=False, accepted=False, events=[])


def log(event):
    row = dict(seconds=round(time.monotonic()-started,1),event=event)
    report['events'].append(row)
    print(row,flush=True)


def delivery_windows(events):
    """По опросам обоих клиентов отделить повторную потерю моста от ожидания записи."""
    times={p['event']:p['seconds'] for p in events if type(p['event']) is str}
    windows={}
    for name,begin,end,limit in [('queue','queue survived restart','Windows to Ubuntu saved',300),
                                 ('reply','Windows to Ubuntu saved','Ubuntu to Windows saved',300),
                                 ('restart','both reopened','both retained after restart',220)]:
        if begin not in times:
            continue
        start=times[begin]
        # При таймауте не включать закрытие процессов и очистку профилей.
        stop=times.get(end,min(events[-1]['seconds'],start+limit))
        spans={'unknown':0,'windowsOnlyMissing':0,'ubuntuOnlyMissing':0,'bothMissing':0,'ready':0}
        position=start
        previous='unknown'
        losses=0
        first=None
        for sample in events:
            at=sample['seconds']
            if at>stop:
                break
            if name=='restart' and at<start:
                # Состояние до закрытия относится к предыдущим экземплярам Tor.
                continue
            states=sample['event']
            if type(states) is not list or len(states)!=2 or not all(type(v) is dict for v in states):
                continue
            w,u=(v.get('transport') in ('obfs4','snowflake','webtunnel') for v in states)
            state=('ready' if w else 'windowsOnlyMissing') if u else ('ubuntuOnlyMissing' if w else 'bothMissing')
            if at<=start:
                previous=state
                first=0 if state=='ready' else None
                continue
            spans[previous]+=at-position
            position=at
            if state!='ready' and previous=='ready':
                losses+=1
            previous=state
            if state=='ready' and first is None:
                first=at-start
        spans[previous]+=stop-position
        spans['unavailable']=sum(spans[k] for k in ('windowsOnlyMissing','ubuntuOnlyMissing','bothMissing'))
        windows[name]=dict(seconds=round(stop-start,1),confirmed=end in times,
                           firstReady=None if first is None else round(first,1),losses=losses,
                           **{key:round(value,1) for key,value in spans.items()})
    return windows


def device_documents(rows,index):
    return len(rows)==2 and all(r['marks']==[1,2] and r['contact'] and r['vote']
        and r['changes']==index and r['count']==2+index for r in rows)


def device_confirmed(rows,index):
    return device_documents(rows,index) and all(
        r['phase']=='listening' and r['confirmed']==r['enabled']==r['connected']==1
        and not r['review'] and not r['errors'] for r in rows)


def device_windows(events):
    """Замеры по снимкам интерфейса. Видимость данных и квитанции различаются."""
    windows=[]
    start=applied=None
    for sample in events:
        at,value=sample['seconds'],sample['event']
        if type(value) is dict and 'round' in value:
            if windows and windows[-1]['round']==value['round']:
                windows[-1]['roundPassed']=True
            start=applied=None
            continue
        if type(value) is not list:
            continue
        if start is None:
            start=at
            windows.append(dict(round=len(windows),bothVisible=None,afterVisible=None,
                                receipts=False,roundPassed=False))
        window=windows[-1]
        index=window['round']
        if applied is None and device_documents(value,index):
            applied=at
            window['bothVisible']=round(at-start,1)
        if applied is not None and not window['receipts']:
            window['afterVisible']=round(at-applied,1)
            window['receipts']=device_confirmed(value,index)
    return windows


def click(browser, selector):
    assert browser.panel("""
      const el=win.document.querySelector(args[0]);
      el.scrollIntoView({block:'center',behavior:'instant'});return true;
    """,selector)
    time.sleep(.45)
    assert browser.panel("""
      const el=win.document.querySelector(args[0]),r=el.getBoundingClientRect();
      const x=r.x+r.width/2,y=r.y+r.height/2;
      if(!r.width||!r.height||!el.contains(win.document.elementFromPoint(x,y)))return false;
      for(const type of ['mousemove','mousedown','mouseup'])
        content.synthesizeMouseEvent(type,x,y,{button:0,clickCount:1,
          identifier:content.windowUtils.DEFAULT_MOUSE_POINTER_ID,inputSource:content.MouseEvent.MOZ_SOURCE_MOUSE},
          {isDOMEventSynthesized:true,isWidgetEventSynthesized:false,isAsyncEnabled:false});
      return true;
    """,selector)


def select(peer):
    time.sleep(.65)
    assert ui['browser'].panel("""
      const el=win.document.querySelector('[data-mail-peer]');
      el.value=args[0];el.dispatchEvent(new content.Event('change',{bubbles:true}));
      return el.value===args[0];
    """,peer)
    wait(lambda:ui['visible']('[data-mail-state]'),'selected')


def actions(op, peer):
    select(peer)
    ui['action'](op,{'peer':peer})


def owned(exe,*,tor_ids=False):
    # Считаем только обработчики и транспорт данной одноразовой сборки.
    import win32api,win32process,pywintypes
    names=[]
    for pid in win32process.EnumProcesses():
        try:
            handle=win32api.OpenProcess(0x410,False,pid)
            try:path=Path(win32process.GetModuleFileNameEx(handle,0))
            finally:handle.Close()
            if path.parent==exe.parent/'altnet-mail':
                if not tor_ids:names.append(path.stem)
                elif path.stem=='tor':names.append(pid)
        except pywintypes.error:
            continue
    return sorted(names)


def stopped(folder, exe):
    return (not owned(exe) and not list(folder.glob('altnet-mail-*'))
            and not (set(Path(tempfile.gettempdir()).glob('altnet-mail-*'))-baseline))


@contextmanager
def session(folder,exe):
    assert stopped(folder,exe)
    ui['phase']='startup'
    profile=folder/'profile'
    env={**os.environ,'TEMP':str(folder),'TMP':str(folder),'TMPDIR':str(folder),
         'MOZ_DISABLE_NONLOCAL_CONNECTIONS':'1',
         'MOZ_HEADLESS':'1','TOR_SKIP_LAUNCH':'1','TOR_SKIP_CONTROLPORTTEST':'1'}
    for key in ('APPDATA','LOCALAPPDATA'):
        (folder/key).mkdir(exist_ok=True)
        env[key]=str(folder/key)
    profile.mkdir(exist_ok=True)
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1',0))
        port=reserve.getsockname()[1]
    prefs={'marionette.port':port, 'privacy.spoof_english':2,'network.proxy.type':1,
        'network.proxy.socks':'127.0.0.1','network.proxy.socks_port':1,'network.proxy.socks_remote_dns':True,
        'media.peerconnection.enabled':False,'browser.startup.homepage_override.mstone':'ignore'}
    (profile/'user.js').write_text(''.join(f'user_pref("{k}",{json.dumps(v)});\n' for k,v in prefs.items()),encoding='ascii')
    proc=subprocess.Popen([str(exe),'-no-remote','-profile',str(profile),'-headless',
        '-marionette','--remote-allow-system-access','about:blank'],env=env,cwd=exe.parent,
        creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        def connect():
            assert proc.poll() is None
            try:return socket.create_connection(('127.0.0.1',port),1)
            except OSError:return None
        with wait(connect,'Gecko',40) as sock:
            # Холодный запуск с общего диска ВМ может задержать создание сессии.
            sock.settimeout(220)
            ws['receive'](sock)
            client=ws['Client'](sock)
            client.call('WebDriver:NewSession',{'capabilities':{'alwaysMatch':{'unhandledPromptBehavior':'ignore'}}})
            sock.settimeout(100)
            client.call('WebDriver:SetTimeouts',{'script':85000})
            client.call('Marionette:SetContext',{'value':'chrome'})
            browser=ws['Browser'](client)
            ui.update(browser=browser,click=click)
            try:
                wait(lambda:browser.script(ws['WINDOW']+"return b?.contentTitle==='AltNet'"),'window',27)
                wait(lambda:ui['visible']('.altnet-header-actions'),'panel',30)
                assert browser.panel("return !!win.altNetAccount && !!win.altNetSecurity?.mailbox && (await win.altNetSecurity.read()).sessionLocked;")
                yield browser
            finally:
                try:client.call('Marionette:Quit',{'flags':['eAttemptQuit']})
                except (RuntimeError,OSError):pass
        assert proc.wait(timeout=35)==0
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=12)
        wait(lambda:stopped(folder,exe),'release',22)


def seed(browser,files,remote=None):
    assert browser.panel('return await win.altNetAccount.read()===null;')
    fixture=files['mailbox-fixture.js'].decode()
    if not remote:
        other=ui['begin_identity'](browser,fixture)
        ui['finish_identity'](browser,[])
    else:
        other=remote.receive('card')['card']
    local=ui['begin_identity'](browser,fixture)
    assert other['issuer']!=local['issuer']
    if remote:
        remote.peer=local['issuer']+'/'+local['device']
        remote.guest.send({'peers':[local],'bridges':True})
    row=ui['finish_identity'](browser,[other],ui['material'])
    assert browser.panel("return await win.altNetAccount.write(0,args[0]);",row)
    log('isolated identity saved')
    return other['issuer']+'/'+other['device']


def state(remote=None):
    data=remote.order('status','state')['state'] if remote else ui['state']()
    assert data['phase'] in ('starting','bridge','retry','listening','policy','idle','locked')
    assert data['transport'] in ('none','obfs4','snowflake','webtunnel')
    assert set(data)==set('phase transport paired saved pending count linking disabled route secure receipt local'.split())
    assert all(type(v) is int for k,v in data.items() if k not in ('phase','transport'))
    return data


def until(ok,remote=None,limit=220):
    end=time.monotonic()+limit
    previous=None
    while time.monotonic()<end:
        rows=[state(),state(remote) if remote else None]
        if rows!=previous:
            log(rows)
            previous=rows
        if ok(*rows):return rows
        time.sleep(2)
    raise TimeoutError()


def lock(folder,exe):
    before=time.monotonic()
    try:
        ui['lock']()
    except Exception:
        log(dict(handlers=owned(exe),released=stopped(folder,exe)))
        raise
    wait(lambda:stopped(folder,exe),'no children or Tor directories after lock',20)
    log(dict(locked=True,handlerClosed=True,secondsToLock=round(time.monotonic()-before,2)))


def smoke(folder,exe,files):
    with session(folder,exe) as browser:
        peer=seed(browser,files)
    with session(folder,exe) as browser:
        ui['login']()
        log('unlocked')
        # Уникальный безвредный файл только в проверенной тестовой копии.
        # Файл с любым лишним именем должен остановить запуск до генерации ключа.
        with tempfile.NamedTemporaryFile(dir=exe.parent/'altnet-mail',prefix='qa-integrity-',suffix='.txt'):
            try:actions('auto',peer)
            except ValueError:
                assert ui['phase']=='auto-result-invalid'
                assert stopped(folder,exe)
                assert state()['phase']=='locked'
                log('extra file rejected before pairing')
            else:raise AssertionError()
        actions('auto',peer)
        until(lambda w,u:w['phase']=='listening' and w['linking']==1 and w['transport']!='none')
        assert owned(exe)==['lyrebird','python','tor','tor']
        lock(folder,exe)


class Node2:
    def __init__(self,guest):
        self.guest=guest
        self.peer=None
        self.last_bridge=None
        self.last_bootstrap=None

    def receive(self,expected):
        raw=self.guest.stdout.readline()
        if not raw or len(raw)>250000:raise RuntimeError()
        data=json.loads(raw)
        if data.get('status')=='failed':
            log(dict(node2Error=[n for n in data['lines'] if type(n) is int]))
        if data.get('status')!=expected:raise RuntimeError()
        bridge=data.get('bridge')
        if bridge is not None and bridge!=self.last_bridge:
            assert type(bridge) is dict
            if bridge.get('available') is False:
                assert set(bridge)=={'available'}
            else:
                counters={'starts','process','control','circuit','hop','deferred'}
                assert set(bridge)==counters|{'connected','progress','probes','internet','available'}
                assert bridge['available'] is True and type(bridge['connected']) is bool
                assert bridge['internet'] in ('unchecked','checking','verified','https','unreachable')
                assert all(type(bridge[k]) is int and bridge[k]>=0 for k in counters|{'progress','probes'})
                assert bridge['progress']<=100 and bridge['probes']<=2
            self.last_bridge=bridge
            log(dict(ubuntuBridge=bridge))
        if expected=='state':
            sample=data.get('mailboxBootstrap')
            if sample is not None:
                bits={'established','confirmed','warning'}
                assert type(sample) is dict and set(sample)==bits|{'progress'}
                assert type(sample['progress']) is int and 0<=sample['progress']<=100
                assert all(type(sample[k]) is bool for k in bits)
                assert not sample['confirmed'] or sample['established']
                assert data['state']['phase']=='bridge'
                if sample!=self.last_bootstrap:
                    log(dict(ubuntuMailboxBootstrap=sample))
            self.last_bootstrap=sample
        return data

    def order(self,op,expected='done'):
        self.guest.send({'op':op,'peer':self.peer})
        return self.receive(expected)


@contextmanager
def node2(files,installed=None,*,name='node2'):
    assert name in ('node1','node2')
    helper=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](helper['MESH'])==helper['MESH_SHA']
    settings=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))[name]
    client=runpy.run_path(str(helper['MESH']))['PinnedSSH']({**settings,'authTimeout':45,'bannerTimeout':60},None)
    stage=guest=None
    try:
        assert qa['command'](client,'hostname').strip()==name
        stage=qa['Stage'](name,client,files)
        report[name+'Files']=stage.hashes
        guest=qa['GeckoGuest'](stage,'ubuntu-mailbox-guest.py',installed=installed,
                               candidate=installed.get('candidate') if installed else None)
        remote=Node2(guest)
        yield remote
        remote.order('finish','finished')
        guest.finish()
    finally:
        try:
            if guest and not guest.closed:
                guest.stdin.channel.shutdown_write()
                guest.stdout.channel.settimeout(45)
                guest.stdout.read()
                guest.stdout.channel.recv_exit_status()
            if stage:
                for retry in range(5):
                    try:
                        if guest:
                            qa['assert_no_stage_processes'](client,[guest.profile,stage.directory])
                            guest.cleanup_profile()
                        stage.cleanup()
                        report[name+'Clean']=True
                        break
                    except Exception:
                        if retry==4:raise
                        time.sleep(2)
        finally:
            client.close()


def replica_exchange(folder,exe,files,archive):
    """Только автор получает тестовый архив. У читателя одна пара, с Windows."""
    import hashlib
    site=archive.read_bytes()
    assert hashlib.sha256(site).hexdigest()=='bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3'
    assert 'atlas.car' not in files
    def who(card):return card['issuer']+'/'+card['device']
    def usage():
        return ui['browser'].panel("return await win.altNetSecurity.torCopies({op:'status',key:''});")
    def received():
        info=usage()
        assert info['automatic'] and info['quota']==134217728
        if not info['items']:return False
        assert info['items']==[dict(cid=ui['material'],bytes=len(site))]
        return True
    with node2(files,name='node1') as reader:
        with node2({**files,'atlas.car':site}) as author:
            with session(folder,exe) as b:
                remotes=(author,reader)
                contacts=[r.receive('card')['card'] for r in remotes]
                local=ui['begin_identity'](b,files['mailbox-fixture.js'].decode())
                assert len({c['issuer'] for c in contacts+[local]})==3
                for r in remotes:
                    r.peer=who(local)
                    r.guest.send({'peers':[local],'bridges':False})
                row=ui['finish_identity'](b,contacts,ui['material'])
                assert b.panel("return await win.altNetAccount.read()===null;")
                assert b.panel("return await win.altNetAccount.write(0,args[0]);",row)
                log('three independent identities')
            for r in remotes:r.receive('ready')
            with session(folder,exe) as b:
                ui['login']()
                for r,c in zip(remotes,contacts):
                    r.order('auto')
                    actions('auto',who(c))
                last=None
                def ready():
                    nonlocal last
                    w=state()
                    pairs=[state(r)['paired'] for r in remotes]
                    status=dict(phase=w['phase'],bridge=w['transport'],windowsPairs=w['paired'],ubuntuPairs=pairs)
                    if status!=last:log(status)
                    last=status
                    if w['paired']==2 and w['transport']!='none' and w['phase']=='listening' and pairs==[1,1]:
                        return True
                    time.sleep(2)
                    return False
                wait(ready,'Windows Tor and Ubuntu pairs',360)
                log('Windows connected to both Ubuntu profiles via Tor')
                author.order('edit-card','edited')
                author.order('distribution','configured')
                assert usage()['used']==usage()['quota']==0
                assert b.panel("""
                  try{await win.altNetSecurity.torCopies({op:'configure',key:'',
                        value:{quota:1,reserve:0,automatic:true}});return false;}catch{return true;}
                """)
                assert not usage()['automatic']
                click(b,'[data-tor-copies]')
                wait(lambda:ui['visible']('[data-copy-quota]'),'quota',15)
                for sel in ('[data-copy-preset="128"]','[data-copy-auto]','[data-copy-apply]'):click(b,sel)
                wait(lambda:usage()['automatic'],'volunteer opt-in',15)
                click(b,'dialog[open] [data-copy-close]')
                for r,c in zip(remotes,contacts):
                    r.order('cards')
                    actions('cards',who(c))
                    wait(ready,'reload contacts',240)
                wait(lambda:all(r.order('card-status','cards')['counts']==[1,1] for r in remotes),
                     'signed cards on both VMs',280)
                end=time.monotonic()+240
                while not received():
                    if time.monotonic()>end:raise TimeoutError('Windows automatic copy')
                    time.sleep(3)
                report['windowsAutomatic']=True
                log('Windows saved the publication without opening it')
                lock(folder,exe)
                assert b.panel("try{await win.altNetSecurity.torCopies({op:'status',key:''});return false;}catch{return true}")
                assert b.panel("try{await win.altNetSecurity.contactCar(args[0]);return false;}catch{return true}",ui['material'])
                report['windowsLocked']=True
        assert report['node2Clean']
        log('Ubuntu author stopped')
        reader.order('restart','ready')
        reader.order('no-copy','empty')
        with session(folder,exe) as b:
            ui['login']()
            assert received()
            report['windowsRetained']=True
            wait(lambda:state()['phase']=='listening' and state()['transport']!='none','restart Tor',280)
            wait(lambda:reader.order('card-status','cards')['counts']==[1,1],'reader rediscovered Windows',220)
            start=time.monotonic()
            reader.order('address-cid','site')
            report['secondsFromWindows']=round(time.monotonic()-start,1)
            log('Ubuntu reader opened site from Windows after restart with author offline')
            assert b.panel("""const car=await win.altNetSecurity.contactCar(args[0]);
              return car instanceof content.ArrayBuffer && car.byteLength===args[1];""",ui['material'],len(site))
            report['windowsLocalRead']=True
            click(b,'[data-tor-copies]')
            wait(lambda:ui['visible']('[data-copy-pause]'),'pause',15)
            click(b,'[data-copy-pause]')
            wait(lambda:usage()['quota']==0,'paused',15)
            assert usage()['used']==len(site) and not usage()['automatic']
            report['zeroQuotaPreservesCopy']=True
            click(b,'dialog[open] [data-copy-close]')
            lock(folder,exe)
    assert report['node1Clean']


def recovery_flags(version):
    # Признаки последней попытки и суммарные длительности этапов с повторными поисками.
    flags=ui['browser'].panel("""
        const status=await win.altNetSecurity.mailStatus();
        const saved=status.peers.flatMap(p=>p.jobs).filter(j=>j.saved);
        if(saved.length!==1)return null;
        const v=saved[0].recovery;
        return [!!v, !!v?.descriptor, !!v?.parallel, !!v?.recovered,saved[0].timing??null];
    """)
    timing=flags.pop()
    if timing is not None:
        assert set(timing)==set('attempts refreshes spares renewals renewalWins routeMs secureMs receiptMs'.split())
        assert all(type(v) is int and 0<=v<=2147483647 for v in timing.values())
        assert timing['attempts']>=1 and timing['renewalWins']<=timing['renewals']<=timing['spares']<=timing['refreshes']
    assert isinstance(flags,list) and len(flags)==4 and all(type(x) is bool for x in flags)
    refreshed,descriptor,parallel,recovered=flags
    assert (not recovered or parallel) and (refreshed or not any(flags))
    log(dict(delivery=version,refreshed=refreshed,descriptor=descriptor,
             parallel=parallel,recovered=recovered,timing=timing))


def revisions(remote,peer,exe,receipt_image=None):
    browser=ui['browser']
    def votes(expected):
        counts=remote.order('votes','votes')['counts']
        assert counts==expected
        log(dict(verifiedVotes=counts))
    votes([1,0,0])
    select(peer)
    wait(lambda:ui['visible']('[data-mail-delivery=saved]'),'first receipt')
    before=owned(exe,tor_ids=True)
    assert len(before)==2
    click(browser,'.rep-composer .rep-tabs button:last-child')
    wait(lambda:ui['visible']('.rep-composer input[placeholder]'),'material')
    assert browser.panel("""
        const el=win.document.querySelector('.rep-composer input[placeholder]');
        Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(el,args[0]);
        el.dispatchEvent(new content.Event('input',{bubbles:true}));
        const mark=win.document.querySelector('.rep-composer select');
        mark.value='caution';mark.dispatchEvent(new content.Event('change',{bubbles:true}));return true;
    """,ui['material'])
    ui['action']('change',{},selector='.rep-composer button.rep-save')
    wait(lambda:ui['visible']('.rep-mark-caution'),'changed mark',20)
    for version in (2,3):
        if version==3:
            ui['action']('withdraw',{},selector='.rep-item button[aria-label^="Удалить отметку"]')
            wait(lambda:ui['visible']('[data-reputation-withdrawn]'),'withdrawal')
            click(browser,'[data-reputation-withdrawn] button')
        select(peer)
        wait(lambda:ui['visible']('[data-mail-delivery=changed]'),'previous receipt is obsolete',25)
        assert not ui['visible']('[data-mail-delivery=saved]')
        assert state(remote)['count']==version-1
        edited=owned(exe,tor_ids=True)
        started_send=time.monotonic()
        actions('send',peer)
        confirmed=time.monotonic()
        until(lambda w,u:w['saved']==1 and not w['pending'] and u['count']==version,remote,300)
        active=owned(exe,tor_ids=True)
        same_stream=browser.panel("""return (await win.altNetSecurity.mailStatus()).peers.some(
            p=>p.jobs.some(j=>j.saved && j.reused===true));""")
        log(dict(version=version,keptOnEdit=before==edited,keptOnSend=len(edited)==2 and active==edited,
                 sameStream=same_stream,
                 afterPrompt=round(time.monotonic()-confirmed,2),withUI=round(time.monotonic()-started_send,2)))
        recovery_flags(version)
        before=active
        votes([0,1,0] if version==2 else [0,0,0])
        wait(lambda:ui['visible']('[data-mail-delivery=saved]'),'current receipt')
        if browser.panel("return !!win.document.querySelector('.rep-deliveries');"):
            assert browser.panel("""
                const list=win.document.querySelector('.rep-deliveries');
                list.open=true;
                return list.querySelectorAll('[data-delivery-row=saved]').length===1 &&
                  !list.querySelector('[data-delivery-row=changed],[data-delivery-row=pending]');
            """)
            wait(lambda:ui['visible']('[data-delivery-row=saved]'),'visible receipt')
            log(dict(visibleReceipt=version))
            if version==2 and receipt_image:
                # Только тестовая пара после закрытия подтверждения, без ручных кодов.
                browser.client.call('WebDriver:SetWindowRect',{'width':1280,'height':1180})
                time.sleep(.3)
                assert browser.panel("""
                  if(win.document.querySelector('[data-mail-code], [data-mail-manual][open]'))return false;
                  const receipt=win.document.querySelector('[data-mail-delivery=saved]');
                  receipt.scrollIntoView({block:'start',behavior:'instant'});
                  for(let p=receipt.parentElement;p;p=p.parentElement){
                    if(p.scrollTop>0 && p.scrollHeight>p.clientHeight){
                      p.scrollBy({top:-90,behavior:'instant'});
                      break;
                    }
                  }
                  return true;
                """)
                time.sleep(.4)
                raw=browser.script(ws['WINDOW']+"""
                  return (async()=>{const img=await b.browsingContext.currentWindowGlobal.drawSnapshot(null,1,'white');
                  const canvas=w.document.createElementNS('http://www.w3.org/1999/xhtml','canvas');
                  canvas.width=img.width;canvas.height=img.height;canvas.getContext('2d').drawImage(img,0,0);
                  img.close();return canvas.toDataURL('image/png').split(',')[1]})();""")
                png=base64.b64decode(raw,validate=True)
                assert png.startswith(b'\x89PNG')
                with receipt_image.open('xb') as f:f.write(png)


def check_reply(remote):
    # На Ubuntu это первая отправка. Повторно можно использовать только
    # соединение, по которому пришла оценка с Windows.
    same=remote.order('same-tor','checked')['same']
    reused=remote.order('reply-proof','proof')['reused']
    assert type(same) is bool and type(reused) is bool
    log(dict(ubuntuKeptOnSend=same,replyOnIncomingStream=reused))
    report['replyOnIncomingStream']=reused


def cross_platform(folder,exe,files,installed=None,receipt_image=None,connected=False,offline_seconds=0):
    with node2(files,installed) as remote:
        log('node2 staged')
        with session(folder,exe) as browser:
            peer=seed(browser,files,remote)
        with session(folder,exe) as browser:
            ui['login']()
            remote.receive('ready')
            log('two authenticated users')
            actions('auto',peer)
            assert remote.order('auto')['code'] is None
            w,u=until(lambda w,u:all(r['phase']=='listening' and r['paired']==1 and not r['linking']
                and not r['count'] and not r['pending'] for r in (w,u)),remote,300)
            assert w['transport'] in ('obfs4','snowflake') and owned(exe)==['lyrebird','python','tor','tor']
            wait(lambda:ui['visible'](f'[data-mail-transport="{w["transport"]}"]'),'bridge indicator',15)
            assert browser.panel("""return !win.document.body.innerText.includes('Нет данных от локального клиента')""")
            assert remote.order('verify-bridge','verified')['transport']==u['transport']
            log('pairing and both bridge indicators verified')
            if connected:
                # Отдельный замер без вмешательства в доступность получателя.
                # Получатель отвечает на ту же привязку, затем автор меняет и отзывает оценку.
                before=owned(exe,tor_ids=True)
                log('both online')
                actions('send',peer)
                until(lambda w,u:w['saved']==1 and not w['pending'] and u['count']==1,remote,300)
                log('Windows to Ubuntu saved')
                recovery_flags(1)
                log(dict(windowsKeptOnSend=before==owned(exe,tor_ids=True)))
                remote.order('watch','watching')
                remote.order('send')
                until(lambda w,u:all(r['saved']==1 and r['pending']==0 and r['count']==1 for r in (w,u)),remote,300)
                log('Ubuntu to Windows saved')
                check_reply(remote)
                revisions(remote,peer,exe,receipt_image)
                lock(folder,exe)
                remote.order('restart','ready')
                assert remote.order('votes','votes')['counts']==[0,0,0] and state(remote)['count']==3
                log('signed withdrawal retained after restart')
                return
            remote.order('lock','locked')
            locked_at=time.monotonic()
            actions('send',peer)
            until(lambda w,u:u['phase']=='locked' and w['pending']==1 and w['route']==1,remote,160)
            if offline_seconds:
                while (remaining:=offline_seconds-(time.monotonic()-locked_at))>0:
                    time.sleep(min(5,remaining))
                    w,u=state(),state(remote)
                    assert not w['saved'] and w['pending']==1 and u['phase']=='locked'
                log(dict(recipientOfflineSeconds=round(time.monotonic()-locked_at,1)))
            lock(folder,exe)
        with session(folder,exe):
            ui['login']()
            until(lambda w,u:w['pending']==1 and w['paired']==1 and u['phase']=='locked',remote,45)
            log('queue survived restart')
            remote.order('login','ready')
            until(lambda w,u:w['saved']==1 and not w['pending'] and u['count']==1,remote,300)
            log('Windows to Ubuntu saved')
            recovery_flags(1)
            remote.order('watch','watching')
            remote.order('send')
            until(lambda w,u:all(r['saved']==1 and r['pending']==0 and r['count']==1 for r in (w,u)),remote,300)
            log('Ubuntu to Windows saved')
            check_reply(remote)
            lock(folder,exe)
        remote.order('restart','ready')
        with session(folder,exe):
            ui['login']()
            log('both reopened')
            until(lambda w,u:all(r['paired']==r['count']==r['saved']==1 and not r['pending']
                and r['phase']=='listening' and r['transport']!='none' for r in (w,u)),remote)
            log('both retained after restart')
            revisions(remote,peer,exe,receipt_image)
            remote.order('restart','ready')
            assert remote.order('votes','votes')['counts']==[0,0,0] and state(remote)['count']==3
            log('signed withdrawal retained after restart')
            actions('disable',peer)
            until(lambda w,u:w['phase']=='idle' and not w['paired'] and not w['pending'] and w['count']==1,remote,40)
            lock(folder,exe)
        with session(folder,exe):
            ui['login']()
            until(lambda w,u:w['phase']=='idle' and not w['paired'] and w['count']==1,remote,40)
            assert stopped(folder,exe)
            lock(folder,exe)
            log('disabled after restart')


def device_images(browser,folder):
    # Меняем только ширину тестовой панели. Профиль, состояние и данные настоящие.
    browser.client.call('WebDriver:SetWindowRect',{'width':1520,'height':1180})
    wait(lambda:browser.panel("""return win.document.querySelector('[data-own-exchange]')?.dataset.confirmed==='1'"""),
         'confirmed device in reputation',20)
    if not browser.panel("return win.document.querySelector('[data-own-exchange]').open;"):
        click(browser,'[data-own-exchange] summary')
    assert browser.panel("return !!win.document.querySelector('[data-own-exchange][open] [data-sync-state=synced]');")
    for mode,width in [('narrow',390),('wide',1310)]:
        if width>390:
            browser.script(ws['WINDOW']+"""
              const panel=b.parentElement;
              panel.style.maxWidth='none';panel.style.width='1310px';return true;""")
        time.sleep(.45)
        assert browser.panel("""
            const doc=win.document, main=doc.querySelector('.rep-scroll');
            main.scrollTop=0;
            return !doc.querySelector('[data-mail-code], [data-mail-manual][open],input[type=password]') &&
              [...doc.querySelectorAll('.rep-page,.rep-work,.own-exchange,.own-body,[data-tor-own]')]
              .every(e=>e.scrollWidth<=e.clientWidth+1);""")
        time.sleep(.25)
        raw=browser.script(ws['WINDOW']+"""
          return (async()=>{const img=await b.browsingContext.currentWindowGlobal.drawSnapshot(null,1,'white');
          const canvas=w.document.createElementNS('http://www.w3.org/1999/xhtml','canvas');
          canvas.width=img.width;canvas.height=img.height;canvas.getContext('2d').drawImage(img,0,0);
          img.close();return canvas.toDataURL('image/png').split(',')[1]})();""")
        png=base64.b64decode(raw,validate=True)
        assert png.startswith(b'\x89PNG')
        actual=int.from_bytes(png[16:20],'big')
        assert abs(actual-width)<25
        with (folder/('sync-'+mode+'.png')).open('xb') as f:f.write(png)
        log(dict(deviceImage=mode,width=actual))


def devices(folder,exe,files,installed,restarts,role=None,live_edit=False,images=None):
    tools['devices'](files)
    device_ui=runpy.run_path(str(HERE/'ubuntu-device-tor-guest.py'))
    controls=device_ui['select'].__globals__
    checks=report['checks']={}
    def unlock(browser):
        controls.update(browser=browser,m=ui,click=click)
        controls['login']()
    with node2(files,installed) as remote:
        def synced(index=0):
            begin=time.monotonic()
            end=begin+360
            ready=None
            ubuntu_ready=None
            both_ready=None
            seen=None
            previous=None
            while time.monotonic()<end:
                w=controls['check']()
                u=remote.order('check','state')['state']
                rows=[w,u]
                if ready is None and w['phase']=='listening' and w['transport'] in ('obfs4','snowflake'):
                    ready=round(time.monotonic()-begin,2)
                if ubuntu_ready is None and u['phase']=='listening' and u['transport'] in ('obfs4','snowflake','webtunnel'):
                    ubuntu_ready=round(time.monotonic()-begin,2)
                if both_ready is None and all(s['phase']=='listening' and s['transport']!='none' for s in rows):
                    both_ready=round(time.monotonic()-begin,2)
                if seen is None and w['connected']==u['connected']==1:
                    seen=round(time.monotonic()-begin,2)
                if previous!=rows:
                    log(rows)
                    previous=rows
                if device_confirmed(rows,index):
                    assert state()['transport'] in ('obfs4','snowflake')
                    assert u['transport'] in ('obfs4','snowflake','webtunnel')
                    assert remote.order('verify-bridge','verified')['transport']==u['transport']
                    checks['ubuntuBridgeVerified']=True
                    assert owned(exe)==['lyrebird','python','tor','tor']
                    assert None not in (ready,ubuntu_ready,both_ready,seen)
                    assert w['startup']==u['startup']
                    assert w['probes']+u['probes']<=2
                    wait(lambda:ui['browser'].panel("""return win.document.querySelector(
                        '[data-own-exchange][data-enabled="1"][data-confirmed="1"] [data-sync-state=synced]')!==null;"""),
                        'own device status in reputation',18)
                    checks['reputationStatus']=True
                    metrics=dict(round=index,windowsReady=ready,ubuntuReady=ubuntu_ready,bothReady=both_ready,
                                 bothSeen=seen,startup=bool(w['startup']+u['startup']),
                                 probes=w['probes']+u['probes'],
                                 confirmed=round(time.monotonic()-begin,2))
                    report.setdefault('rounds',[]).append(metrics)
                    log(metrics)
                    return
                time.sleep(2)
            raise TimeoutError('No two-way synchronization')
        with session(folder,exe) as browser:
            assert browser.panel('return await win.altNetAccount.read()===null;')
            request=remote.receive('request')['request']
            ui['begin_identity'](browser,files['device-fixture.js'].decode())
            own=browser.script(ws['WINDOW']+"""
                const f=w.__seedMail;delete w.__seedMail;return f.primary([arguments[0]],arguments[1]);
            """,request,role)
            assert browser.panel("return await win.altNetAccount.write(0,args[0]);",own.pop('row'))
            remote.guest.send(dict(index=2,response=own['replies'][0],id=own['id'],bridges=True))
            peer=remote.receive('saved')['device']
            remote.peer=own['device']
            assert peer!=remote.peer
            report['windowsRole']='listen' if remote.peer<peer else 'dial'
            assert role is None or report['windowsRole']==role
            log('two enrolled devices')
        with session(folder,exe) as browser:
            unlock(browser)
            remote.receive('ready')
            remote.order('on')
            u=remote.order('check','state')['state']
            w=controls['check']()
            assert w['marks']==[1] and u['marks']==[2] and not w['enabled'] and u['enabled']==1
            assert not w['contact'] and not w['vote'] and u['contact'] and u['vote']
            checks['consentBothSides']=True
            controls['select'](peer,True,reputation=live_edit)
            synced()
            checks['twoWaySync']=True
            if images:device_images(browser,images)
            controls['verify']()
            remote.order('verify')
            checks['verifiedVoteBothSides']=True
            log('contact, marks and signature verified')
            lock(folder,exe)
        for index in range(1,restarts+1):
            if restarts>1:
                cached=list(folder.rglob('altnet-tor-directory-v1.bin'))
                assert len(cached)==1 and 0<cached[0].stat().st_size<=34*1024**2
            remote.guest.send(dict(op='mark',index=index))
            remote.receive('done')
            assert remote.order('check','state')['state']['changes']==index
            assert stopped(folder,exe)
            checks['changeWhileLocked']=True
            if restarts>1:
                remote.order('restart','ready')
                assert remote.order('check','state')['state']['changes']==index
            with session(folder,exe) as browser:
                unlock(browser)
                synced(index)
                if index==restarts:
                    checks['catchUpAfterRestart']=True
                    if live_edit:
                        before=owned(exe,tor_ids=True)
                        started_live=time.monotonic()
                        remote.guest.send(dict(op='live-mark',index=index+1))
                        change=remote.receive('live-marked')
                        confirmed=time.monotonic()
                        synced(index+1)
                        report['live']=dict(ubuntuKept=change['kept'],windowsKept=len(before)==2 and before==owned(exe,tor_ids=True),
                            withUI=round(time.monotonic()-started_live,2),afterEdit=round(time.monotonic()-confirmed,2))
                        log(report['live'])
                        checks['liveDelivery']=True
                    controls['select'](peer,False,reputation=live_edit)
                    if live_edit:checks['reputationControls']=True
                lock(folder,exe)
        with session(folder,exe) as browser:
            unlock(browser)
            def persisted():
                w=controls['check']()
                if w['phase']=='idle' and w['custom'] and w['contact'] and w['vote']:
                    return w
            w=wait(persisted,'disabled after restart',25)
            log(dict(disabledState=w))
            assert w['phase']=='idle' and not w['enabled'] and w['custom'] and w['contact'] and w['vote']
            assert w['changes']==restarts+int(live_edit)
            assert stopped(folder,exe)
            checks['disabledAfterRestart']=True
            lock(folder,exe)
            log(checks)


def main():
    global baseline
    parser=argparse.ArgumentParser()
    parser.add_argument('browser',type=Path)
    parser.add_argument('dist',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--node2',action='store_true')
    parser.add_argument('--replica-car',type=Path)
    parser.add_argument('--require-duplex',action='store_true',help='Требовать первую встречную квитанцию по входящему потоку')
    parser.add_argument('--receipt-image',type=Path)
    parser.add_argument('--connected',action='store_true',help='Оставить оба тестовых профиля открытыми для замеров')
    parser.add_argument('--offline-seconds',type=int,default=0,help='Минимальное время блокировки получателя перед перезапуском отправителя')
    parser.add_argument('--installed-manifest',type=Path)
    parser.add_argument('--candidate-root',help='Полная временная сборка в /dev/shm вместо установки ВМ')
    parser.add_argument('--devices',action='store_true')
    parser.add_argument('--live-edit',action='store_true',help='Изменить ещё одну отметку без закрытия обоих клиентов')
    parser.add_argument('--device-images',type=Path,help='Папка снимков синхронизации одноразовой пары')
    parser.add_argument('--windows-role',choices=('listen','dial'),help='Направление встречи для новой тестовой пары')
    parser.add_argument('--restarts',type=int,choices=(1,2,3),default=1)
    args=parser.parse_args()
    if args.replica_car:
        assert args.node2 and not (args.installed_manifest or args.devices or args.receipt_image or
            args.connected or args.offline_seconds or args.require_duplex)
    if args.require_duplex and (not args.node2 or args.devices):
        parser.error('--require-duplex требует проверки оценок на node2')
    if args.offline_seconds and (not args.node2 or args.devices or args.connected or not 1<=args.offline_seconds<=600):
        parser.error('--offline-seconds от 1 до 600 доступно только для проверки очереди на node2')
    exe=args.browser.resolve(strict=True)
    base=qa['QA'].resolve(strict=True)
    dist=args.dist.resolve(strict=True)
    assert sys.platform=='win32' and __debug__ and base.drive.upper()=='H:'
    if args.receipt_image:
        assert args.node2 and not args.devices and args.receipt_image.resolve().is_relative_to(base)
        assert args.receipt_image.suffix=='.png' and not args.receipt_image.exists()
    if args.connected:
        assert args.node2 and not args.devices
        report['connected']=True
    assert dist.parent==base and args.output.parent.resolve()==base and not args.output.exists()
    assert exe.is_relative_to(base) and exe.name=='firefox.exe' and exe.parents[1].name.startswith('altnet-bundled-workspace-')
    assert Path(tempfile.gettempdir()).resolve().drive.upper()=='H:'
    baseline=set(Path(tempfile.gettempdir()).glob('altnet-mail-*'))
    with zipfile.ZipFile(exe.parent/'omni.ja') as z:
        assert 'altnet-native/installed.json' not in z.namelist()
        if args.installed_manifest is not None:
            verify=runpy.run_path(str(HERE/'ubuntu-installation-manifest.py'))['check_ui']
            report['windowsAssets']=verify(z,dist,linux=False)
        manifest=json.loads(z.read('altnet-native/mail.json'))
        assert {k:qa['sha'](exe.parent/'altnet-mail'/k) for k in manifest}==manifest
    if args.devices:
        assert args.node2 and args.installed_manifest
    elif args.live_edit or args.device_images:
        parser.error('Для живой правки и снимков нужен режим --devices')
    elif args.restarts!=1 or args.windows_role:
        parser.error('--restarts и --windows-role требуют --devices')
    if args.live_edit and args.restarts>2:
        parser.error('Для живой правки предусмотрено до двух перезапусков')
    if args.device_images:
        assert args.device_images.is_dir() and args.device_images.resolve().is_relative_to(base)
        assert not any(args.device_images.glob('sync-*.png'))
    report['devices']=args.devices
    installed=None
    if args.installed_manifest is not None:
        assert args.node2
        installed=json.loads(args.installed_manifest.read_text(encoding='utf-8'))
        assert 'candidate' not in installed
        if args.candidate_root:
            installed['candidate']=args.candidate_root
            report['node2CandidateBuild']=installed['package']
        else:
            report['node2InstalledBuild']=installed['package']
    else:
        assert not args.candidate_root
    files=tools['build'](dist,installed=installed is not None)
    report.update(node2=args.node2,windowsOmni=qa['sha'](exe.parent/'omni.ja'),handler=manifest)
    try:
        with tempfile.TemporaryDirectory(prefix='alt-win-qa-') as name:
            folder=Path(name).resolve(strict=True)
            assert folder.parent==Path(tempfile.gettempdir()).resolve() and folder.name.startswith('alt-win-qa-')
            if args.replica_car:replica_exchange(folder,exe,files,args.replica_car)
            elif args.devices:devices(folder,exe,files,installed,args.restarts,args.windows_role,args.live_edit,args.device_images)
            elif args.node2:cross_platform(folder,exe,files,installed,args.receipt_image,args.connected,args.offline_seconds)
            else:smoke(folder,exe,files)
        if args.require_duplex:
            assert report.get('replyOnIncomingStream') is True
        report['accepted']=not folder.exists()
        log('complete')
    except Exception as exc:
        while exc:
            frames=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)
                    if Path(f.filename).resolve().parent==HERE]
            category=next((k for k in ('unexpected alert open','script timeout','no such window','javascript error')
                if k in str(exc).lower()),'unknown')
            log(dict(error=type(exc).__name__,category=category,phase=ui['phase'],lines=frames))
            exc=exc.__context__
        raise SystemExit(1) from None
    finally:
        if args.node2 and not args.devices:
            report['deliveryWindows']=delivery_windows(report['events'])
        if args.devices:
            report['deviceWindows']=device_windows(report['events'])
        with args.output.open('x',encoding='utf-8') as out:
            json.dump(report,out,indent=2)


if __name__=='__main__':main()
