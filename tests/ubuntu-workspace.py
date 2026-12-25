"""Проверить настоящую панель, перезапуск профиля или открытие сайта в нативной вкладке."""
import argparse
import base64
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import uuid

native = runpy.run_path(str(Path(__file__).with_name("tor-native-ui.py")))
Client, receive, wait = (native[k] for k in ("Client","receive","wait_for"))
WINDOW = "let w=Services.wm.getMostRecentWindow('navigator:browser'), b=w.gBrowserInit.altNetWorkspace?.client;"
NS = "{73a6fe31-595d-460b-a920-fcc0f8843232}"


def custody_setup(browser,person,volunteer,approve=None):
    """Только временные контакты. Проверяем согласие именно через сетевой центр."""
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:browser.panel("""
      const doc=win.document;
      if(doc.querySelector('section[data-identity-contact="'+args[0]+'"] [data-contact-files]'))return true;
      const row=doc.querySelector('button[data-identity-contact="'+args[0]+'"]');
      if(row)row.click();else doc.querySelector('button.id-back')?.click();
      return false;""",person),"карточка",40)
    sel='section[data-identity-contact] [data-reputation-control=person] select'
    if approve:
        approve("trust-copy",{},sel)
    else:
        assert browser.panel("""
          const el=win.document.querySelector(args[0]);el.value='trusted';
          el.dispatchEvent(new content.Event('change',Cu.cloneInto({bubbles:true},content)));return true;""",sel)
    wait(lambda:browser.panel("const el=win.document.querySelector(args[0]);return el?.value==='trusted'&&!el.disabled;",sel),"доверие",30)
    if volunteer:
        def tap(selector):
            def press():
                return browser.panel("const el=win.document.querySelector(args[0]);if(!el||el.disabled)return false;el.click();return true;",selector)
            wait(press,selector,30)
        tap('[data-download-center]')
        tap('.an-downloads[open] [data-net-tab="storage"]')
        tap('.an-downloads[open] [data-custody-plan="0"] summary')
        assert browser.panel("""
          const doc=win.document,el=doc.querySelector('[data-custody-mode]'),amount=doc.querySelector('[data-custody-quota]');
          if(el.value!=='0'||amount.value!=='128')return false;
          Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(amount,'256');
          amount.dispatchEvent(new content.Event('input',Cu.cloneInto({bubbles:true},content)));
          el.value='2';el.dispatchEvent(new content.Event('change',Cu.cloneInto({bubbles:true},content)));
          return true;""")
        tap('[data-custody-apply]')
        wait(lambda:browser.panel("return win.document.querySelector('[data-custody-plan]')?.dataset.custodyPlan==='2'&&win.document.querySelector('[data-custody-quota]').value==='256';"),"квота",25)
        tap('.an-downloads[open] .an-download-head button')
        wait(lambda:browser.panel("return !win.document.querySelector('.an-downloads[open]');"),"закрытие сетевого центра",10)
    return True


def offline_attachment(browser,peer,task,helper,count,channel=False,approve=None):
    """Доступ через интерфейс. Не передаём тесту ключи или первичный файл с узла на узел."""
    import hashlib
    if task in ("trust-copy","volunteer"):return custody_setup(browser,peer,task=="volunteer",approve)
    assert task in ("send","keep","proof","receive","paused","resume","held","two","three")
    assert count in (68000,710000,920000,5592404,5700000)
    def see(selector,timeout=40):
        def probe():
            ok,notice=browser.panel("""
              const el=win.document.querySelector(args[0]);
              const message=win.document.querySelector('.cf-keeper p[role=status],.cf-body>p[role=status],.cf-panel>p[role=status]');
              return [!!el,message?.textContent?.slice(0,120)];""",selector)
            if not ok and notice and notice.startswith(("Не удалось","Проверьте доступ","Локальная","Операция","Проверка отклонила","Проверка не завершена","Выберите непустой")):
                raise RuntimeError(notice)
            return ok
        wait(probe,selector,timeout)
    def tap(selector):
        see(selector)
        assert browser.panel("const el=win.document.querySelector(args[0]);if(el.disabled)return false;el.click();return true;",selector)
    if channel:
        base='[data-channel-files] '
        see('[data-channel-files]',60)
        browser.panel("win.document.querySelector('[data-channel-files]').open=true;return true;")
    else:
        browser.panel("win.location.hash='#section/messages';return true;")
        tap('button[data-dm-contact="'+peer.split("/")[0]+'"]')
        base='[data-dm-thread] '
        tap(base+'> details > summary')
    see(base+'.cf-body')
    if task in ("keep","held"):
        tap(base+"[data-custody] summary")
        if task=="keep":
            see(base+'[data-keep-file]',90)
            tap(base+'[data-keep-file]')
        see(base+'[data-held-file=true]',215)
        assert browser.panel("return !win.document.querySelector(args[0]) && !win.document.querySelector(args[1]);",
                             base+"[data-file-caption]",base+"a[download]")
        return True
    see(base+'[data-attachment-route]')
    assert browser.panel("""
      const el=win.document.querySelector(args[0]+'[data-attachment-route]');
      el.value=args[1];el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
      return el.value===args[1];""",base,helper)
    caption="Письмо из канала" if channel else "Привет из сети"
    if task=="send":
        assert browser.panel(r"""
          const el=win.document.querySelector(args[0]+'input[type=file][hidden]');
          const text='\ufeff'+'AltNet-safe-'.repeat(args[1])+'\r\n';
          const dt=new content.DataTransfer();
          dt.items.add(new content.File(Cu.cloneInto([text],content),'private.txt',Cu.cloneInto({type:'text/plain'},content)));
          el.files=dt.files;
          el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
          return true;""",base,count)
        selector=base+('[data-channel-caption]' if channel else '[data-dm-caption]')
        see(selector)
        assert browser.panel(r"""
          const field=win.document.querySelector(args[0]);
          Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(field,args[1]);
          field.dispatchEvent(new content.Event('input',Cu.cloneInto({bubbles:true},content)));
          return true;""",selector,caption)
        tap(base+('[data-channel-send]' if channel else '[data-dm-send-file]'))
        see(base+'[data-file-row=sent]',210 if count==710000 else 100)
        see(base+'[data-file-proof=false]')
        return True
    if task in ("proof","two","three"):
        if helper=="auto":
            def proof():
                return browser.panel("""
                  const doc=win.document,el=doc.querySelector(args[0]+'[data-file-proof]');
                  const label=doc.querySelector(args[0]+'.cf-body>p[role=status]')?.textContent;
                  if(label?.includes(args[1]))return true;
                  if(el&&!el.disabled)el.click();
                  return false;""",base,"3 из 3" if task=="three" else "2 из 2" if task=="two" else "1 из 1")
            import time
            for _ in range(300 if task=="three" else 80):
                if proof():return True
                time.sleep(2)
            raise AssertionError("Нет подтверждения автодоставки")
        tap(base+'[data-file-proof]')
        see(base+'[data-file-proof=true]',85)
        return True
    see(base+'[data-file-row=incoming]',300 if count==710000 else 125)
    cid="cidv1-sha256-"+hashlib.sha256(b"AltNet-safe-"*count+b"\n").hexdigest()
    row=browser.panel("""
      const el=win.document.querySelector(args[0]+'[data-file-row=incoming]');
      return [el.querySelector('small').title,el.querySelector('[data-file-caption]').textContent,
              el.dataset.filePaused==='true',Number(el.dataset.fileCount),!!el.querySelector('a[download]')];""",base)
    assert row[:3]==[cid,caption,task=="resume"] and not row[4]
    assert (row[3]>0)==(task=="resume")
    if task=="paused":
        browser.panel("""
          const doc=win.document,sel=args[0];
          const observer=new win.MutationObserver(()=>{
            const n=Number(doc.querySelector(sel+'[data-file-stage=receive]')?.dataset.fileDone);
            const pause=doc.querySelector(sel+'[data-file-pause]');
            if(n>=1&&pause){observer.disconnect();pause.click();}
          });
          observer.observe(doc.querySelector(sel+'.cf-body'),Cu.cloneInto({subtree:true,attributes:true,childList:true},content));
          return true;""",base)
    tap(base+"[data-file-receive]")
    if task=="paused":
        see(base+"[data-file-paused=true]",125)
        return True
    if count==5700000:
        see(base+'[data-stream-save]',230)
        tap(base+'[data-stream-save]')
        wait(lambda:browser.panel("return win.document.querySelector('.cf-body>p[role=status]')?.textContent?.includes('Downloads');"),"сохранение",25)
        digest=browser.script("""
          const path=Services.dirsvc.get("Home",Ci.nsIFile).path+"/Downloads";
          return IOUtils.getChildren(path).then(entries=>{
            const matches=entries.filter(x=>/altnet-[0-9a-f]{16}[.]txt$/.test(x));
            if(matches.length!==1)throw Error();
            return IOUtils.computeHexDigest(matches[0],"sha256");
          });""")
        assert "cidv1-sha256-"+digest==cid
        return True
    see(base+'a[download]',480 if count==710000 else 225)
    assert browser.panel(r"""
      const el=win.document.querySelector(args[0]+'a[download]');
      const data=await (await win.fetch(el.href)).text();
      return /^altnet-[0-9a-f]{8}\.txt$/.test(el.download) && data==='AltNet-safe-'.repeat(args[1])+'\n';
    """,base,count)
    return True


def contact_files(browser,peer,task,profile):
    """Файл выбирает только отправитель. Проверяем байты из выданной получателю ссылки."""
    import hashlib
    assert profile in ("anon","fast")
    assert task in ("send","pause","resume","outside","receive","stop","block","denied")
    if task in ("outside","denied"):
        # Запрашиваем сырую выдачу до открытия панели и её периодического опроса.
        # Ни отказ соединения, ни фильтрация при расшифровке не доказывают пустой список.
        def probe():
            return browser.panel("""
              const api=win.altNetRecords;
              const request=Cu.cloneInto([{op:'attachment',key:'list',
                  value:{profile:args[0],issuer:args[1],device:args[2]}}],content);
              let rows;
              try{rows=await api.batch('contact-attachments',request);}
              catch{return 'unavailable';}
              return new win.TextDecoder().decode(rows[0])==='[]'?'empty':'unexpected';
            """,profile,peer.split('/')[0],peer.split('/')[1])
        if task=="denied":
            assert probe()=="unavailable"
            return True
        import time
        for attempt in range(3):
            result=probe()
            if result=="empty":return True
            assert result=="unavailable","В ответе постороннему контакту есть данные"
            if attempt<2:time.sleep(2)
        raise AssertionError("Нет подтверждённого ответа отправителя")
    browser.panel("win.location.hash='#section/profile';return true;")
    wait(lambda:browser.panel("""
      const doc=win.document;
      if(doc.querySelector('section[data-identity-contact="'+args[0]+'"] [data-contact-files]'))return true;
      const row=doc.querySelector('button[data-identity-contact="'+args[0]+'"]');
      if(row)row.click();else doc.querySelector('button.id-back')?.click();
      return false;""",peer.split("/")[0]),"проверенный контакт",30)
    assert browser.panel("""
      const el=win.document.querySelector('[data-contact-files]');el.open=true;
      return el.querySelector('summary').textContent.includes(args[0]);
    ""","Tor" if profile=="anon" else "Yggdrasil")
    wait(lambda:browser.panel("return !!win.document.querySelector('.cf input[type=file]');"),"файлы")
    cid="cidv1-sha256-"+hashlib.sha256(b"AltNet-safe-"*68000+b"\n").hexdigest()
    if task=="send":
        assert browser.panel(r"""
          const el=win.document.querySelector('.cf input[type=file]');
          const text='\ufeff'+'AltNet-safe-'.repeat(68000)+'\r\n';
          const dt=new content.DataTransfer();
          dt.items.add(new content.File(Cu.cloneInto([text],content),'private.txt',Cu.cloneInto({type:'text/plain'},content)));
          el.files=dt.files;
          el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
          return true;""")
    if task=="block":
        browser.panel("""
          const el=win.document.querySelector('section[data-identity-contact] [data-reputation-control=person] select');
          el.value='blocked';
          el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
          return true;""")
        wait(lambda:browser.panel("return !!win.document.querySelector('[data-files-blocked]') && !win.document.querySelector('[data-contact-files]');"),"запрет передачи",20)
        return True
    def state():
        return browser.panel("""
          const el=win.document.querySelector('[data-file-row]');
          const notice=win.document.querySelector('.cf-body>p[role=status]')?.textContent;
          if(!el&&notice&&!notice.startsWith("Предложение готово")&&!notice.startsWith("Раздача остановлена"))throw Error(notice);
          return el && [el.dataset.fileRow,Number(el.dataset.fileCount),el.dataset.filePaused==='true',
            el.querySelector('small').title,!!el.querySelector('a[download]')];""")
    try:
        row=wait(state,"предложение",95)
        assert row[3]==cid
        if task in ("send","stop"):
            assert row[:3]==["sent",5,False]
            if task=="stop":
                browser.panel("win.document.querySelector('.cf-row button[aria-label]').click();return true;")
                wait(lambda:not state(),"отзыв")
            return True
        assert row[0]=="incoming" and not row[4]
        if task=="resume":
            assert row[2] and 0<row[1]<5
        else:
            assert not row[2] and row[1]==0
        assert browser.panel("""
          const doc=win.document;
          if(args[0]!=='resume'){
            const observer=new win.MutationObserver(()=>{
              const done=Number(doc.querySelector('[data-file-stage=receive]')?.dataset.fileDone);
              const pause=doc.querySelector('[data-file-pause]');
              if(pause&&done>=1&&done<5){
                observer.disconnect();
                if(args[0]==='pause')pause.click();
                else doc.querySelector('[data-contact-files]').open=false;
              }
            });
            observer.observe(doc.querySelector('.cf-body'),Cu.cloneInto({subtree:true,attributes:true,childList:true},content));
          }
          doc.querySelector('[data-file-receive]').click();return true;""",task)
        if task=="receive":
            wait(lambda:browser.panel("return !win.document.querySelector('.cf-body');"),"выход из раздела",90)
            browser.panel("win.document.querySelector('[data-contact-files]').open=true;return true;")
            restored=wait(state,"возврат к загрузке")
            assert 0<restored[1]<5 and not restored[2] and not restored[4]
            # Вторая загрузка должна продолжиться без повторной команды.
        if task=="pause":
            wait(lambda:(state() or [None,None,False])[2],"пауза",90)
            paused=state()
            assert 0<paused[1]<5 and not paused[4]
            return paused[1]
        wait(lambda:(state() or [False])[-1],"локальная проверка",150)
        assert browser.panel(r"""
          const el=win.document.querySelector('.cf-row a[download]');
          const data=await (await win.fetch(el.href)).text();
          return /^altnet-[0-9a-f]{8}\.txt$/.test(el.download) && data==='AltNet-safe-'.repeat(68000)+'\n';
        """)
        return row[1] if task=="resume" else True
    except Exception as failure:
        status=browser.panel("""
          const el=win.document.querySelector('.cf-body');
          return [el?.dataset.fileState,el?.querySelector('[role=status]')?.textContent?.slice(0,120),
            el?.querySelector('[data-file-row]')?.dataset.fileCount];""")
        raise AssertionError(str(failure)[:110]+" "+str(status)) from failure


def community(browser, click, cid, profile, task, approve=None, peer=None):
    """Только временный профиль испытаний. У получателей ищем подписанную публикацию."""
    import re
    assert re.fullmatch("b[a-z2-7]{58}",cid) and profile in ("anon","fast")
    group=("live2","live3","connect","speak1","speak2","speak3","offline2","see-all","see-return","after-revoke","see-final")
    group+=("checkpoint","rollback","mesh2","mesh3","volunteer","paired","direct2","direct3","answer3","recover","reconciled","no-pair")
    assert task in group or task in ("announce","join","leave","reopen","withdraw","removed","grant","revoke","received","reply","review","revoked","outside","restored")
    def visible(selector,timeout=25):
        return wait(lambda:browser.panel("return !!win.document.querySelector(args[0])?.getClientRects().length;",selector),
                    "сообщество "+selector.split('=')[0],timeout)
    def press(selector):
        visible(selector)
        # После разблокировки переход ещё движется, а панель подсказок может
        # оказаться поверх кнопки. Дожидаемся доступности для реальной мыши.
        def ready():
            return browser.panel("""
              const doc=win.document,el=doc.querySelector(args[0]);
              if(!el||el.disabled)return false;
              el.scrollIntoView({block:'center',behavior:'instant'});
              const r=el.getBoundingClientRect(),under=doc.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
              if(under?.closest('.security-coach')){
                doc.querySelector('.security-coach button[title="Закрыть все"]')?.click();
                return false;
              }
              return !!r.width&&!!r.height&&el.contains(under);
            """,selector)
        wait(ready,"доступность кнопки",15)
        click(browser,selector)
    # Переход через профиль работает и при повторном входе с того же адреса.
    browser.panel("win.location.hash='#section/profile';return true;")
    visible('[data-identity-state=unlocked]')
    browser.panel("win.location.hash='#section/explore';return true;")
    visible('[data-communities='+profile+']')
    card='[data-community="'+cid+'"]'
    room='[data-community-room="'+cid+'"]'
    def publish():
        target='[data-community-publish]'
        visible(target)
        if approve:approve(target)
        else:press(target)
    if task=="announce":
        press('[data-community-create]')
        visible('[data-community-source]')
        assert browser.panel("""
          const el=win.document.querySelector('[data-community-source]');
          el.value=args[0];el.dispatchEvent(new content.Event('change',{bubbles:true}));
          return el.value===args[0];
        """,cid)
        wait(lambda:browser.panel("return !!win.document.querySelector('[data-community-name]')?.value;"),"материал",12)
        publish()
        visible(room,45)
        visible('[data-community-edit]')
        return True
    if task=="removed":
        visible(".cm-missing",195)
        return browser.panel("return !win.document.querySelector(args[0]);",card)
    visible(card,195)
    if task in ("join","leave","outside"):
        press(card+" summary")
        visible(card+" .cm-proof")
        assert browser.panel("return !win.document.querySelector('[data-community-open],iframe');")
        press(card+" [data-community-join]")
    else:press(card+" [data-community-open]")
    visible(room)
    if task in group or task in ("grant","revoke","received","reply","review","revoked","outside","restored"):
        def fill(sel,value):
            visible(sel)
            assert browser.panel("""
              const el=win.document.querySelector(args[0]);
              const select=el.localName==='select';
              if(select)el.value=args[1];
              else Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(el,args[1]);
              el.dispatchEvent(new content.Event(select?'change':'input',{bubbles:true}));
              return el.value===args[1];
            """,sel,value)
        def send():
            sel='[data-room-send]'
            visible(sel)
            if approve:approve(sel)
            else:press(sel)
            visible('[data-room-sent]',45)
        if task in ("checkpoint","rollback"):
            # Только одноразовый профиль ВМ. Запоминаем закрытый документ в
            # памяти драйвера внутри гостя, не выносим его на компьютер оператора.
            assert (profile=="fast" and Path.home()==Path("/tmp/home")) or (
                profile=="anon" and Path.home().parent.parent==Path("/dev/shm"))
            visible('[data-room-live=active]')
            if task=="checkpoint":
                pair=browser.panel(r"""
                  const s=win.localStorage, keys=Array.from({length:s.length},(_,i)=>s.key(i))
                    .filter(k=>/^altnet\.channels\.v1\.[0-9a-f]{64}$/.test(k));
                  if(keys.length!==1||win.document.querySelector('[data-room-waiting],[data-room-direct]'))return null;
                  return [keys[0],s.getItem(keys[0])];
                """)
                assert pair and re.fullmatch(r"[a-zA-Z0-9_-]+\.\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+",pair[1])
                browser.keeper_checkpoint=pair
                return True
            key,raw=browser.keeper_checkpoint
            del browser.keeper_checkpoint
            assert browser.panel("""
              const s=win.localStorage, current=s.getItem(args[0]);
              if(!current||current===args[1]||current.includes('Offline one')||current.includes('Offline two')
                ||win.document.querySelectorAll('[data-room-waiting]').length!==2)return false;
              s.setItem(args[0],args[1]);
              win.dispatchEvent(new content.Event("altnet:rooms"));
              return s.getItem(args[0])===args[1];
            """,key,raw)
            return wait(lambda:browser.panel("return !win.document.querySelector('[data-room-waiting]');"),"откат тестовой очереди",15)
        if task in ("volunteer","paired","recover"):
            visible('[data-room-storage]',195)
            press('[data-room-storage]')
            if task=="volunteer":
                press('[data-room-volunteer]')
                send()
                visible('[data-room-paired]')
            else:
                visible('[data-room-paired=yes]',195)
                if task=="recover":
                    assert browser.panel("return !win.document.querySelector('[data-room-waiting]');")
                    press('[data-room-restore]')
                    visible('[data-room-restored="2"]',195)
                    return browser.panel("""
                      const rows=[...win.document.querySelectorAll('[data-room-waiting] p')];
                      return rows.length===2&&rows[0].textContent==='Offline one'&&rows[1].textContent==='Offline two';
                    """)
            return True
        if task in ("direct2","direct3","reconciled","no-pair"):
            visible('[data-room-live]',195)
            if task=="no-pair":
                return wait(lambda:browser.panel("return !win.document.querySelector('[data-room-storage],[data-room-direct]');"),"отзыв взаимного хранения",180)
            texts=["Offline one","Offline two"] if task=="direct2" else ["Direct reply"]
            if task=="reconciled":texts+=["Offline one","Offline two"]
            return wait(lambda:browser.panel("""
              const doc=win.document, list=[...doc.querySelectorAll(args[1]?'[data-room-post] p':'[data-room-direct] p')];
              return args[0].every(t=>list.filter(el=>el.textContent===t).length===1)&&
                (doc.querySelector('[data-room-access=owner]')!==null||!doc.querySelector('.cr-panel').textContent.includes('Staff'))&&
                (!args[1]||!doc.querySelector('[data-room-waiting],[data-room-direct]'));
            """,texts,task=="reconciled"),"история "+task,180)
        if task=="connect":
            visible('[data-room-access=writer]',195)
            visible('[data-room-connect]',195)
            press('[data-room-connect]')
            send()
            visible('[data-room-live=active]')
            return True
        if task in ("answer3","speak2","speak3","speak1","offline2","see-all","see-return","after-revoke","see-final"):
            visible('[data-room-live]',195)
            def confirmed(text):
                return browser.panel("""
                  return [...win.document.querySelectorAll('[data-room-post] p')].filter(p=>p.textContent===args[0]).length===1
                    && !win.document.querySelector('[data-room-review]') && !win.document.querySelector('[data-room-waiting]');
                """,text)
            if task.startswith("see-"):
                messages=['Group station one','Group station two','Group station three']
                if task in ("see-return","see-final"):messages+=['Offline one','Offline two']
                if task=="see-final":messages+=['After removal']
                wait(lambda:all(confirmed(t) for t in messages),"подтверждение общей ленты "+task,180)
                return browser.panel("""
                  const doc=win.document;
                  return doc.querySelector('[data-room-access=owner]')!==null ||
                    (doc.querySelectorAll('[data-room-channel]').length===1 && !doc.querySelector('.cr-panel').textContent.includes('Staff'));
                """)
            for text in {"speak1":["Group station one"],"speak2":["Group station two"],
                         "speak3":["Group station three"],"answer3":["Direct reply"],"offline2":["Offline one","Offline two"],
                         "after-revoke":["After removal"]}[task]:
                fill('[data-room-text]',text)
                press('[data-room-post-add]')
                wait(lambda:browser.panel("return win.document.querySelector('[data-room-text]')?.value==='';"),"запись в очередь",20)
            if task=="offline2":
                return browser.panel("return win.document.querySelectorAll('[data-room-waiting]').length===2;")
            return True
        if task=="outside":
            visible('[data-room-access=waiting]')
            return browser.panel("return !win.document.querySelector('[data-room-post],[data-room-channel],[data-room-send]');")
        if task=="revoked":
            visible('[data-room-access=removed]',195)
            return browser.panel("return !win.document.querySelector('[data-room-post],[data-room-channel],[data-room-text]');")
        if task in ("received","restored","reply"):
            visible('[data-room-access=writer]',195)
            assert browser.panel("""
                const doc=win.document;
                return doc.querySelectorAll('[data-room-channel]').length===1 &&
                  doc.querySelector('[data-room-post]')?.textContent.includes('Open bulletin') &&
                  !doc.querySelector('.cr-panel').textContent.includes('Staff') &&
                  !doc.querySelector('[data-room-grant],[data-room-create]');
            """)
            if task=="reply":
                fill('[data-room-text]','Station two reporting')
                press('[data-room-post-add]')
                send()
            return True
        visible('[data-room-access=owner]')
        if task=="review":
            visible('[data-room-review]',195)
            assert browser.panel("return win.document.querySelector('[data-room-review]').textContent.includes('Station two reporting');")
            press('[data-room-allow=true]')
            return wait(lambda:browser.panel("return [...win.document.querySelectorAll('[data-room-post]')].some(p=>p.textContent.includes('Station two reporting'));"),"решение владельца",20)
        assert re.fullmatch(r"[a-f0-9]{64}",peer)
        if task=="grant":
            press('[data-room-create]')
            fill('[data-room-name]','Staff')
            fill('[data-room-min]','moderator')
            press('[data-room-create-add]')
            wait(lambda:browser.panel("return win.document.querySelector('[data-room-channel][aria-pressed=true]')?.textContent.includes('Staff');"),"закрытый канал",20)
            fill('[data-room-text]','Staff only')
            press('[data-room-post-add]')
            visible('[data-room-post]')
            press('[data-room-channel="1"]')
            fill('[data-room-text]','Open bulletin')
            press('[data-room-post-add]')
            visible('[data-room-post]')
        visible('[data-room-peer]')
        key=browser.panel("return [...win.document.querySelector('[data-room-peer]').options].find(o=>o.value.startsWith(args[0]+':'))?.value;",peer)
        assert key
        fill('[data-room-peer]',key)
        role="removed" if task=="revoke" else "writer"
        fill('[data-room-role]',role)
        if task in ("live2","live3","mesh2","mesh3"):press('[data-room-auto]')
        if task in ("mesh2","mesh3"):press('[data-room-mesh]')
        press('[data-room-grant]')
        visible('[data-room-granted='+role+']')
        press('[data-room-prepare]')
        send()
        return True
    if task=="withdraw":
        press('[data-community-edit]')
        press('[data-community-withdraw]')
        publish()
        visible("[data-communities]",45)
        return browser.panel("return !win.document.querySelector(args[0]);",card)
    assert browser.panel("return !win.document.querySelector('[data-community-edit]');")
    if task=="leave":
        press('[data-community-leave]')
        press('[data-community-confirm]')
        visible(card)
        return browser.panel("return !win.document.querySelector('[data-community-open]');")
    press('[data-server-video]')
    visible('[data-video-open="'+cid+'"]')
    return browser.panel("return !!win.document.querySelector('.vh-grid')?.textContent.includes('От владельца');")


def video_hub(browser, click, cid, profile, task):
    """Только одноразовое окно испытаний. Выбираем ролик по CID из полученной карточки."""
    import re,time
    began=time.monotonic()
    assert re.fullmatch("b[a-z2-7]{58}",cid) and profile in ("anon","fast")
    assert task in ("start","resume","after-lock","publish","listed")
    def visible(selector,timeout=22):
        return wait(lambda:browser.panel("return !!win.document.querySelector(args[0])?.getClientRects().length;",selector),
                    "видео "+selector[:22],timeout)
    def press(selector):
        visible(selector)
        click(browser,selector)
    browser.panel("win.location.hash='#section/video';return true;")
    visible('[data-video-hub='+profile+']')
    row='[data-video-open="'+cid+'"]'
    if task=="publish":
        press('[data-video-link]')
        press('[data-video-address]')
        browser.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',"ipfs://"+cid)
        subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True,timeout=5)
        press('.vh-page form button')
        visible('[data-video-player="'+cid+'"]',90)
        press('.vh-share summary')
        visible('.vh-share select')
        assert browser.panel("""
          const el=win.document.querySelector('.vh-share select');
          el.value='altdev';el.dispatchEvent(new content.Event('change',{bubbles:true}));return true;
        """)
        wait(lambda:browser.panel("return win.document.querySelector('.vh-share b')?.textContent==='▶ #altdev Орбита';"),"метка",10)
        return True
    visible(row,195)
    listed=time.monotonic()
    if task=="listed":
        assert browser.panel("return win.document.querySelector('.vh-grid .an-text-action')?.textContent==='#altdev';")
        return True
    if task=="start":
        press('.vh-grid .vh-channel')
        press('[data-video-follow][aria-pressed=false]')
        visible('[data-video-follow][aria-pressed=true]')
    press('[data-video-tab="Подписки"]')
    visible(row)
    if task=="start":
        press('[data-video-save][aria-pressed=false]')
    visible('[data-video-save][aria-pressed=true]')
    press('[data-video-tab="Сохранённые"]')
    visible(row)
    if task=="after-lock":
        press('[data-video-tab="История"]')
        visible('.vh-welcome')
        return browser.panel("return !win.document.querySelector('[data-video-open]');")
    # Время загрузки отсчитывается от нажатия после прокрутки к кнопке.
    assert browser.panel("""
      const doc=win.document;
      const observe=e=>{
        if(!e.target.closest('[data-video-open],[data-video-resume]'))return;
        doc.removeEventListener('click',observe,true);
        doc.documentElement.setAttribute('data-qa-open-ms',String(win.performance.now()));
      };
      doc.addEventListener('click',observe,true);
      return true;
    """)
    if task=="resume":
        press('[data-video-tab="Для вас"]')
        visible('[data-video-resume]')
        saved=browser.panel("return win.document.querySelector('[data-video-resume] progress').value;")
        assert 2<saved<15
        press('[data-video-resume]')
    else:
        saved=0
        press(row)
    visible('[data-video-player="'+cid+'"]',135)
    def video(js):
        return browser.panel("""
          const f=content.document.querySelector('iframe.vh-frame');
          if(!f || f.sandbox.value!=='allow-scripts')return false;
          const d=f.contentDocument,v=d?.querySelector("video");
          if(!v)return false;
        """+js)
    wait(lambda:video("return !!d.querySelector('.alt-media-load') && !v.currentSrc;"),"плеер до запуска",25)
    open_ms=browser.panel("""
      const el=win.document.documentElement;
      const ms=Number(el.getAttribute('data-qa-open-ms'));
      el.removeAttribute('data-qa-open-ms');
      return ms>0?Math.round(win.performance.now()-ms):null;
    """)
    assert open_ms and open_ms>0
    launch=time.monotonic()
    assert video("v.muted=true;d.querySelector('.alt-media-load').click();return true;")
    wait(lambda:video("return !v.error && v.videoHeight>0 && v.currentSrc.startsWith('blob:') && v.currentTime>0.15 && !v.seeking;"),"первый кадр",100)
    playback_ms=round((time.monotonic()-launch)*1000)
    start=video("return v.currentTime;")
    assert saved-.25<=start<saved+2.5,(start,saved)
    wait(lambda:video("return !v.error && v.currentTime>"+str(saved+3.5)+";"),"движение видео",45)
    end=video("v.pause();return v.currentTime;")
    press('[data-video-close]')
    press('[data-video-tab="История"]')
    visible(row)
    wait(lambda:browser.panel("return Math.abs(win.document.querySelector('.vh-cover progress').value-args[0])<0.35;",end),"история",12)
    return dict(fromSeconds=round(saved,2),firstFrameSeconds=round(start,2),pausedSeconds=round(end,2),
                channelWaitMs=round((listed-began)*1000),indexAndPlayerMs=open_ms,playbackMs=playback_ms)


def child(stack, args, **kwargs):
    proc = subprocess.Popen(args, **kwargs)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    stack.callback(stop)
    return proc


@contextmanager
def sound(root):
    # This private Pulse server has no hardware module and its socket lives in a 0700 directory.
    with ExitStack() as stack:
        pulse = root / "pa"
        pulse.mkdir(mode=0o700)
        sock = pulse / "socket"
        conf = pulse / "server.pa"
        conf.write_text(f"load-module module-native-protocol-unix socket={sock} auth-anonymous=1\n"
                        "load-module module-null-sink sink_name=mic rate=48000 channels=1\n"
                        "load-module module-null-sink sink_name=speakers rate=48000 channels=1\n"
                        "set-default-source mic.monitor\nset-default-sink speakers\n")
        os.environ.update(PULSE_RUNTIME_PATH=str(pulse), PULSE_SERVER="unix:" + str(sock),
                          PULSE_SOURCE="mic.monitor", PULSE_SINK="speakers")
        log = stack.enter_context((root/"pulse.log").open("wb"))
        child(stack, ["pulseaudio", "-n", "-F", str(conf), "--daemonize=no", "--use-pid-file=no",
                      "--exit-idle-time=-1", "--log-target=stderr"], stdout=log, stderr=log)
        wait(lambda: sock.exists() and subprocess.run(["pactl","info"],capture_output=True).returncode == 0, "private Pulse server")
        yield


def watch_video(script, activate, marker):
    """Только синтетическая публикация и виртуальный выход тестового PulseAudio."""
    import array, math, time
    sink = os.environ.get("PULSE_SERVER","")
    assert sink.startswith("unix:") and sink.endswith("/pa/socket") and os.environ["PULSE_SINK"]=="speakers"
    assert Path(sink[5:]).is_socket()
    with tempfile.TemporaryFile(dir=Path(sink[5:]).parent) as output:
        with ExitStack() as stack:
            proc=child(stack, ["parec","--device=speakers.monitor","--latency-msec=40","--raw",
                               "--format=s16le","--channels=1","--rate=16000"],stdout=output,stderr=subprocess.DEVNULL)
            activate()
            wait(lambda:script("return !v.error && v.currentSrc.startsWith('blob:') && v.videoWidth===640 && v.currentTime>0.25;"),
                 "video-start",60)
            assert script("return v.duration>51 && v.duration<53 && !v.muted && !v.paused && v.playbackRate===1;")
            marker()
            t0=time.monotonic()
            metrics=script("""
              return new Promise(resolve=>{
                const clock=()=>Date.now()/1000, since=clock(), win=v.ownerDocument.defaultView;
                let last=since, gap=0, waits=0, pauses=0, frames=0, presented=0, id, timer;
                const series=[], waitingAt=[], first=v.currentTime, heights=[], counts={};
                const selector=v.ownerDocument.querySelector("select[aria-label='Качество видео']");
                let manual=false;
                function frame(now,info) {
                  const time=clock();
                  gap=Math.max(gap,time-last); last=time;
                  frames++; presented=info.presentedFrames;
                  if(selector) {
                    const h=info.height;
                    if(selector.value!=="-1")manual=true;
                    counts[h]=(counts[h]||0)+1;
                    if (heights.at(-1)?.[1]!==h && heights.length<60) heights.push([+info.mediaTime.toFixed(2),h]);
                  }
                  if (!v.ended) id=v.requestVideoFrameCallback(frame);
                }
                id=v.requestVideoFrameCallback(frame);
                v.addEventListener("waiting",()=>{if (!v.ended) { waits++; waitingAt.push(+v.currentTime.toFixed(3)); }});
                v.addEventListener("pause",()=>{if (!v.ended) pauses++});
                function tick(){
                  let buffered=0;
                  const t=v.currentTime;
                  for(let i=0;i<v.buffered.length;i++)
                    if (v.buffered.start(i)<=t+0.08 && v.buffered.end(i)>t) buffered=v.buffered.end(i)-t;
                  const wall=clock()-since;
                  if (!series.length || wall>=series.length*0.25)
                    series.push([Math.round(t*100),Math.round(buffered*100),frames]);
                  if(v.ended || v.error || wall>69){
                    win.clearInterval(timer);v.cancelVideoFrameCallback(id);
                    resolve({ended:v.ended,error:v.error?.code||0,first,end:t,waits,waitingAt,pauses,frames,presented,
                      ...(selector?{heights,counts,manual,options:selector.options.length}:{}),
                      frameGapMs:Math.round(gap*1000),wall:+wall.toFixed(3),series});
                  }
                }
                timer=win.setInterval(tick,100);tick();
              });
            """)
            metrics["observed"]=round(time.monotonic()-t0,3)
            assert proc.poll() is None
            time.sleep(.35)
        output.seek(0)
        pcm=array.array("h",output.read())
    # Измеряем на выходе браузера наличие 440 Гц в каждом окне 20 мс.
    # Начальное и конечное молчание не входят в интервалы внутри ролика.
    wave=[math.sin(2*math.pi*440*i/16000) for i in range(320)]
    cosine=[math.cos(2*math.pi*440*i/16000) for i in range(320)]
    hits=[]
    for j in range(0,len(pcm)-319,320):
        block=pcm[j:j+320]
        energy=sum(x*y for x,y in zip(block,wave))**2 + sum(x*y for x,y in zip(block,cosine))**2
        if energy>(320*100)**2:hits.append(j//320)
    metrics.update(toneMs=len(hits)*20,quietMs=20*(hits[-1]-hits[0]+1-len(hits)) if hits else None,
                   longestQuietMs=max([20*(b-a-1) for a,b in zip(hits,hits[1:])],default=None))
    return metrics


def continuity(metrics, cut):
    """Сводка с моментом обрыва относительно начала наблюдения за плеером."""
    points=metrics.pop("series")
    pos=round(4*cut)
    assert 0<pos<len(points)-1
    at,stock,frames=points[pos]
    # Буфер в момент сигнала не должен содержать окончание файла.
    after=next((i for i,p in enumerate(points[pos+1:],1) if p[0]+p[1]>at+stock+60),None)
    metrics.update(cutSeconds=round(cut,3),position=at/100,bufferAtCut=stock/100,
                   maxBuffer=max(row[1] for row in points)/100,framesAtCut=frames,
                   nextGrowthSeconds=after/4 if after else None)
    # Отдельно проверяем продвижение изображения и часов вокруг разрыва.
    window=points[max(0,pos-8):pos+41]
    metrics["minFramesPerSecondNearCut"]=min(window[i+4][2]-window[i][2] for i in range(len(window)-4))
    return metrics


def check_auto_video(m):
    assert m["options"]==4 and not m["manual"]
    counts={int(k):v for k,v in m["counts"].items()}
    assert set(counts)<={360,720,1080} and counts[360]>0 and counts.get(720,0)+counts.get(1080,0)>24
    assert sum(counts.values())==m["frames"] and m["heights"][0][1]==360


def check_playback(m):
    assert m["ended"] and not m["error"] and m["end"]>51.8 and m["first"]<2
    assert not m["waits"] and not m["pauses"] and m["frameGapMs"]<500
    assert m["frames"]>850
    assert m["toneMs"]>51000 and m["longestQuietMs"]==0 and m["quietMs"]==0


def check_continuity(m):
    check_playback(m)
    assert 4<m["position"]<39 and 1<m["bufferAtCut"] and m["position"]+m["bufferAtCut"]<49
    assert m["nextGrowthSeconds"] and m["framesAtCut"]>0 and m["frames"]>m["framesAtCut"]+100
    assert m["minFramesPerSecondNearCut"]>0


class Browser:
    def __init__(self, client):
        self.client = client

    def script(self, js, *args):
        return self.client.call("WebDriver:ExecuteScript", {"script": js, "args": list(args)})["value"]

    def panel(self, js, *args):
        # Выполнить проверку в контексте штатной панели с теми же открытиями DOM, что и React.
        frame = """let win=content.wrappedJSObject;
          Promise.resolve().then(async()=>{BODY}).then(value=>sendAsyncMessage('altnet-test-result',{value}),
            e=>sendAsyncMessage('altnet-test-result',{error:String(e),stack:String(e?.stack).slice(0,400)}));"""
        expr = frame.replace("BODY", "const args="+json.dumps(args,ensure_ascii=True)+";"+js)
        result = self.script(WINDOW + """const mm=b.messageManager;return new Promise(resolve=>{
          mm.addMessageListener("altnet-test-result",function finish(m){mm.removeMessageListener("altnet-test-result",finish);resolve(m.data)});
          mm.loadFrameScript("data:application/javascript;charset=utf-8,"+encodeURIComponent(arguments[0]),false)});""",expr)
        if "error" in result:
            raise RuntimeError(result)
        return result.get("value")

    def address(self, text):
        self.script(WINDOW+"w.gURLBar.focus();w.gURLBar.select();")
        element = self.client.call("WebDriver:FindElement", {"using":"css selector","value":"#urlbar-input"})["value"][native["ELEMENT"]]
        self.client.call("WebDriver:ElementSendKeys", {"id":element,"text":text+"\ue007"})


@contextmanager
def session(root, *, executable="/opt/altnet-browser/altnet-browser", headless=True, require_tor_status=True, expected_socket=None, startup_timeout=60):
    data = root / "appdata"
    profile = data / "altnet/browser-profile"
    profile.mkdir(parents=True,exist_ok=True)
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1",0))
        port=reserve.getsockname()[1]
    (profile/"user.js").write_text(f'user_pref("marionette.port",{port});\nuser_pref("privacy.spoof_english",2);\n')
    env={**os.environ,"XDG_DATA_HOME":str(data),"XDG_CACHE_HOME":str(root/"cache")}
    with (root/"firefox.log").open("ab") as log:
        args = [str(executable), *(["-headless"] if headless else []), "-marionette", "--remote-allow-system-access", "about:blank"]
        proc=subprocess.Popen(args,env=env,stdout=log,stderr=log)
        try:
            def connect():
                if proc.poll() is not None: raise RuntimeError("Gecko завершился, см. "+str(log.name))
                try: return socket.create_connection(("127.0.0.1",port),1)
                except OSError: return None
            with wait(connect,"Gecko startup",startup_timeout) as sock:
                sock.settimeout(150)
                receive(sock); client=Client(sock)
                client.call("WebDriver:NewSession",{"capabilities":{}})
                client.call("WebDriver:SetTimeouts",{"script":140000})
                client.call("Marionette:SetContext",{"value":"chrome"})
                browser=Browser(client)
                wait(lambda:browser.script(WINDOW+"return b?.contentTitle === 'AltNet';"),"startup panel",35)
                assert browser.script('const {AddonManager}=ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");return AddonManager.getAddonByID(arguments[0]).then(a=>!!a?.isActive);',NS), "NoScript"
                proxy=browser.script("return [Services.prefs.getIntPref('network.proxy.type'), Services.prefs.getStringPref('network.proxy.socks'), Services.prefs.getIntPref('network.proxy.socks_port'), Services.prefs.getBoolPref('network.proxy.socks_remote_dns')];")
                expected = [1,expected_socket.as_uri(),0,True] if expected_socket else [1,"127.0.0.1",9050,True]
                assert proxy == expected, proxy
                if require_tor_status:
                    wait(lambda: browser.panel("return !!win.document.body.innerText.includes(args[0])","Tor · SOCKS доступен"),"индикатор транспорта Ubuntu",50)
                try: yield browser
                finally:
                    try: client.call("Marionette:Quit",{"flags":["eAttemptQuit"]})
                    except (RuntimeError,OSError): pass
                    # При ошибке теста оболочка первого запуска тоже должна дождаться
                    # записи настроек Gecko до удаления одноразового профиля.
                    exit_code=proc.wait(timeout=40)
            assert exit_code==0, "Аварийный выход Gecko"
        finally:
            if proc.poll() is None:
                proc.terminate(); proc.wait(timeout=12)


def persistence(root):
    marker=uuid.uuid4().hex
    for seed in (True,False):
        with session(root) as browser:
            result=browser.panel("""
              if(!win.altNetRecords)throw Error("Не подключён интерфейс хранения AltNet");
              const key='altnet.test.bookmark', value=args[1], records=win.altNetRecords;
              if(args[0]) win.localStorage.setItem(key, value);
              let pass=win.localStorage.getItem(key)===value;
              for(const bucket of ['altnet-sitebuilder-drafts','altnet-published-sites','altnet-ipfs-site-cache']){
                const bytes=bucket==='altnet-ipfs-site-cache';
                if(args[0]){
                  const change=Cu.cloneInto([{op:'put',key:'probe',value:bytes?new TextEncoder().encode(value).buffer:{title:value}}],content);
                  await records.batch(bucket,change);
                }
                const rows=await records.batch(bucket,Cu.cloneInto([{op:'read',key:'probe'}],content));
                pass &&= (bytes ? new TextDecoder().decode(rows[0]) : rows[0]?.title)===value;
              }
              return {pass,ui:!!win.document.querySelector('#root')?.childElementCount};
            """,seed,marker)
            assert result=={"pass":True,"ui":True}, result
            print("PASS", "запись" if seed else "после штатного перезапуска", "настройки, черновик, публикация, двоичный CAR, NoScript", flush=True)


def publish_site(root, title=None):
    with session(root) as browser:
        def button(text):
            def click():
                return browser.panel("""const match=[...win.document.querySelectorAll('button')].find(b=>!b.disabled &&
                    (b.textContent.trim()===args[0] || b.title===args[0] || b.getAttribute('aria-label')===args[0]));
                    if(!match)return false;match.click();return true;""",text)
            try: wait(click,text,22)
            except AssertionError:
                print(browser.panel("return win.document.body.innerText.slice(-2200)"),flush=True)
                raise
        if title: browser.panel("""win.localStorage.setItem('altnet.sitebuilder.v1',JSON.stringify({title:args[0],blocks:[
          {id:'head',type:'h1',text:args[0]}]}));return true;""",title)
        if not browser.panel("return [...win.document.querySelectorAll('button')].some(b=>b.textContent.trim()==='Браузер')"):
            button("Ещё")
        button("Браузер")
        button("Создать сайт")
        button("Раздача через Tor")
        if title: button("Опубликовать через Yggdrasil и Tor")
        def links():
            return browser.panel("""const codes=[...win.document.querySelectorAll('[aria-label="Временная раздача через Tor"] code')].map(x=>x.innerText);
              const error=win.document.querySelector('[aria-label="Временная раздача через Tor"] [role=alert]')?.innerText;
              if(error)throw Error(error);return codes.length?codes:null;""")
        result=wait(links,"ссылки работающей раздачи",45)
        print("PASS публичные ссылки в конструкторе" if not title else "PASS конструктор сформировал и опубликовал CAR",flush=True)
        print(json.dumps(result),flush=True)


def read_site(root, address, title, profile):
    # The protected selector requires a real user gesture, even on a fresh install.
    with session(root, headless=False, require_tor_status=False) as browser:
        browser.panel("win.location.hash='#section/profile';return true;")
        wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-state=absent]')"),"чистый профиль",35)
        if profile=="fast":
            click=runpy.run_path(str(Path(__file__).with_name("ubuntu-password-driver.py")))["click"]
            click(browser,".an-profile-options button:last-child")
        wait(lambda:browser.panel("""
          const policy=await win.altNetSecurity.read();
          return policy.profile===args[0] && !policy.panic && !win.document.querySelector('[inert]');
        """,profile),"выбор маршрута",35)
        cold=browser.panel("""
          const key='profile:'+args[0]+':'+args[1], rows=await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto([{op:'read',key}],content));
          return rows[0]===undefined;
        """,profile,address.rsplit("/",1)[-1])
        assert cold, "Проверка требует пустого кэша"
        browser.address(address)
        client=browser.client
        client.call("Marionette:SetContext",{"value":"content"})
        def loaded():
            info=browser.script("return {frame:!!document.querySelector('iframe'),error:document.querySelector('[role=alert]')?.textContent,uri:location.href}")
            if info.get("error"): raise RuntimeError(info["error"])
            return info["frame"]
        wait(loaded,"вкладка с сайтом",145)
        el=client.call("WebDriver:FindElement",{"using":"css selector","value":"iframe"})["value"]
        client.call("WebDriver:SwitchToFrame",{"element":el})
        wait(lambda:title in browser.script("return document.body?.innerText || '';"),"текст страницы",10)
        print("PASS",profile,"пустой кэш → адресная строка → сайт в изолированном фрейме:",title,flush=True)
        client.call("WebDriver:SwitchToFrame",{})
        img=client.call("WebDriver:TakeScreenshot",{"full":False})["value"]
        (root/"render.png").write_bytes(base64.b64decode(img,validate=True))


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inspect-publication",action="store_true"); ap.add_argument("--publish-title"); ap.add_argument("--address"); ap.add_argument("--title"); ap.add_argument("--profile",choices=("fast","anon"))
    args=ap.parse_args()
    root=Path(tempfile.mkdtemp(prefix="altnet-browser-acceptance-"))
    print(root,flush=True)
    if args.inspect_publication: publish_site(root)
    elif args.publish_title: publish_site(root,args.publish_title)
    elif args.address: read_site(root,args.address,args.title,args.profile)
    else: persistence(root)
