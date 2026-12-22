"""Drive a staged AltNet native browser in a fresh per-run Linux profile and Pulse server."""
import argparse
import array
import math
from contextlib import ExitStack
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time

media = runpy.run_path(str(Path(__file__).with_name("ubuntu-voice-room.py")))
native = media["workspace"]
tap, wait = media["tap"], media["wait"]


class Panel:
    def __init__(self, browser):
        self.b = browser

    def set_download_limit(self,container,rate):
        self.wait(container+" [data-queue-limit]:enabled")
        assert self.b.panel("""
          const el=win.document.querySelector(args[1]+' [data-queue-limit]');
          el.value=args[0];
          el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
          return el.value===args[0];
        """,str(rate),container)
        self.wait(container+" [data-queue-apply]:enabled")
        tap(self.b,container+" [data-queue-apply]")
        wait(lambda:self.b.panel("""
          const d=win.document.querySelector(args[1]);
          return !d.querySelector('[data-queue-apply]')&&d.querySelector('[data-queue-limit]:enabled')?.value===args[0];
        """,str(rate),container),"скорость сохранена")

    def large_movie(self):
        # Только в изолированном профиле издателя. Передаём в File частями,
        # чтобы тестовый канал не хранил весь WebM в виде одной строки.
        import base64,tempfile
        assert Path.home()==Path("/tmp/home")
        with tempfile.TemporaryFile(dir="/dev/shm") as clip:
            subprocess.run(["ffmpeg","-v","error","-nostdin","-f","lavfi","-i",
                "testsrc2=size=1280x720:rate=24:duration=78,noise=alls=30:allf=t+u:all_seed=47","-f","lavfi","-i",
                "sine=frequency=440:sample_rate=48000:duration=78","-c:v","libvpx","-g","48",
                "-threads","3","-b:v","10000k","-minrate","10000k","-maxrate","10000k","-bufsize","10000k","-deadline","realtime","-cpu-used","5",
                "-c:a","libopus","-b:a","96k","-f","webm","-y","/proc/self/fd/1"],
                stdout=clip,check=True,timeout=140)
            size=clip.seek(0,2)
            assert 64*1024**2<size<150*1024**2,size
            clip.seek(0)
            self.b.panel("win.testParts=new content.Array();return true;")
            while chunk:=clip.read(1024**2):
                assert self.b.panel("""
                  const a=Uint8Array.from(atob(args[0]),x=>x.charCodeAt(0));
                  win.testParts.push(Cu.cloneInto(a,content));return true;
                """,base64.b64encode(chunk).decode("ascii"))
            assert self.b.panel("""
                const el=win.document.querySelector("[data-film-files]"), dt=new content.DataTransfer();
                dt.items.add(new content.File(win.testParts,"test.webm",Cu.cloneInto({type:"video/webm"},content)));
                delete win.testParts;
                el.files=dt.files;
                el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                return el.files[0].size===args[0];
            """,size)
            self.wait("[data-film-encoding]")
            assert self.b.panel("""
                const select=win.document.querySelector("[data-film-encoding]");
                select.value="source";select.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                return select.value==="source";
            """)
            return size

    def visible(self, selector):
        return self.b.panel("return [...win.document.querySelectorAll(args[0])].some(e=>e.getClientRects().length);", selector)

    def wait(self, selector):
        # The acceptance VM can have >30 runnable tasks for two vCPUs; avoid a wall-clock race
        # with an already successful transaction while Gecko is resuming the profile.
        return wait(lambda: self.visible(selector), selector, 120)

    def dismiss_tips(self):
        close='button[title="Закрыть все"]'
        clicked=self.b.panel("""const b=[...win.document.querySelectorAll(args[0])].find(e=>e.getClientRects().length);
          if(!b)return false; b.click();return true;""",close)
        if clicked:wait(lambda:not self.visible(close),"завершение анимации подсказок")

    def click(self, selector, label=None):
        if selector.startswith(("[data-contact-call","[data-identity-field","[data-air-","[data-network-","[data-link-")):
            # Switching personas can reopen the onboarding tips above the input.
            self.dismiss_tips()
            tap(self.b, selector, label)
            return
        def click_visible():
            return self.b.panel("""
                const el=[...win.document.querySelectorAll(args[0])].find(e=>e.getClientRects().length && !e.disabled &&
                     (!args[1] || e.innerText.trim().startsWith(args[1]) || e.getAttribute('aria-label')===args[1]));
                if(!el) return false;
                el.scrollIntoView({block:'center',behavior:'instant'}); el.click();return true;
                """,selector,label)
        wait(click_visible,selector+" "+str(label),100)

    def action(self, name):
        if name in ("enroll-preview","enroll-approve","enroll-finish","enroll-create","revoke","trust","unlock"):
            self.dismiss_tips()
            return tap(self.b,f'[data-identity-action="{name}"]')
        self.click(f'[data-identity-action="{name}"]')

    def open(self, name):
        self.click(f'[data-identity-open="{name}"]')

    def field(self, name, value):
        selector = f'[data-identity-field="{name}"]'
        self.wait(selector)
        if self.b.panel("return win.document.querySelector(args[0]).localName==='textarea';",selector):
            # A genuine paste drives React's controlled textarea and Gecko's input events.
            # The clipboard belongs to this disposable Xvfb, never the user's desktop.
            self.click(selector)
            self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',value)
            subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
            wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,value),name+" paste")
            return
        self.b.panel("""
          const el=[...win.document.querySelectorAll(args[0])].find(e=>e.getClientRects().length);
          const proto=el.localName==="textarea"?win.HTMLTextAreaElement.prototype:win.HTMLInputElement.prototype;
          win.Object.getOwnPropertyDescriptor(proto,"value").set.call(el,args[1]);
          el.dispatchEvent(new win.Event("input",{bubbles:true}));
          return true;""", selector, value)

    def value(self, name):
        return wait(lambda:self.b.panel("""
          const el=win.document.querySelector('[data-identity-value="'+args[0]+'"]');
          return el && (el.value || el.getAttribute('title') || el.textContent);""",name), name, 18)

    def home(self):
        self.b.panel("win.location.hash='#section/profile';return true;")
        self.wait("[data-identity-state]")
        self.dismiss_tips()

    def fast(self):
        # Wait inside Gecko. Repeated Marionette round-trips on a loaded VM can outlive
        # the entire host polling interval while React is already mounting the new panel.
        result=self.b.panel("""
          return await new win.Promise(resolve=>{
            const doc=win.document, attr='[data-identity-mode="fast"]';
            const observer=new win.MutationObserver(check);
            const timer=win.setTimeout(()=>finish(false),90000);
            function finish(value){observer.disconnect();win.clearTimeout(timer);resolve(value);}
            function check(){
              const button=doc.querySelector(attr);
              if(!button || !doc.querySelector('[data-identity-state="unlocked"]')) return;
              if(button.getAttribute('aria-pressed')==='true'){finish(true);return;}
              if(!button.disabled) button.click();
            }
            observer.observe(doc.documentElement,Cu.cloneInto({subtree:true,childList:true,attributes:true},content));
            check();
          });""")
        if not result:
            raise RuntimeError("The unlocked fast persona is unavailable")

    def devices(self):
        return self.b.panel("""return [...win.document.querySelectorAll('[data-identity-device]')].map(e=>({
            id:e.dataset.identityDevice, own:e.textContent.includes('Это устройство'), revoked:e.textContent.includes('Отозвано')
        }));""")

    def contacts(self):
        if not self.visible('[data-identity-open="invite"]'):
            self.click("button.id-back","К контактам")
        self.wait('[data-identity-open="invite"]')

    def open_link(self,data):
        if data.get("desktop"):
            import os
            env={**os.environ,"XDG_DATA_HOME":str(args.root/"appdata")}
            try:
                opened=subprocess.run(["gio","open",data["link"]],env=env,timeout=8,capture_output=True)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Ubuntu timed out opening the registered AltNet handler") from None
            if opened.returncode:raise RuntimeError("Ubuntu could not open its registered AltNet handler")
        else:
            self.b.address(data["link"])

    def read_pairing_images(self,step,images):
        """Only transport the rendered PNGs. The panel must decode them itself."""
        assert step in ("request","response") and 0<len(images)<=96
        selector=f'[data-device-reader="{step}"] input'
        self.wait(selector)
        for index,url in enumerate(reversed(images)):
            assert url.startswith("data:image/png;base64,") and len(url)<400000
            self.b.panel("""
                const input=win.document.querySelector(args[0]);
                const dt=new win.DataTransfer(), buffer=win.Uint8Array.from(win.atob(args[1]),s=>s.charCodeAt(0));
                const list=new win.Array();list.push(buffer);
                dt.items.add(new win.File(list,"scan.png",Cu.cloneInto({type:"image/png"},content)));
                input.files=dt.files;
                input.dispatchEvent(new win.Event("change",Cu.cloneInto({bubbles:true},content)));
                return true;""",selector,url.split(",",1)[1])
            wait(lambda:self.b.panel("return !win.document.querySelector(args[0]).disabled;",selector),"QR decode",40)
            status=self.b.panel("return win.document.querySelector(args[0]).closest('[data-device-reader]').querySelector('[role=status]')?.textContent;",selector)
            if not status or not status.startswith("Прочитано частей" if index+1<len(images) else "QR-код прочитан"):
                raise RuntimeError("QR "+step+" frame "+str(index+1)+" "+str(status)[:120])
        assert self.b.panel("return !!win.document.querySelector(args[0]).value;",f'[data-identity-field="{step}"]')

    def pairing_images(self,step):
        assert step in ("request","response")
        selector=f'details[data-device-qr="{step}"]'
        self.click(selector+" summary")
        images=[]
        while len(images)<96:
            frame=wait(lambda:self.b.panel("""
              const el=win.document.querySelector(args[0]+' img');
              return el && Number(el.dataset.part)===args[1] && el.complete && el.naturalWidth>0 ?
                {url:el.src,count:Number(el.dataset.count)}:null;""",selector,len(images)+1),"QR render",35)
            images.append(frame["url"])
            if len(images)==frame["count"]:return images
            self.click(selector+" [data-qr-next]")
        raise RuntimeError("Unexpected QR count")

    def handle(self, op, data):
        if op=="linked_quick":
            self.home();self.fast()
            base='[data-quick-method="pin"]'
            self.wait(base)
            def submit(pin,setup=False):
                self.b.panel("""
                  const f=win.document.querySelector('[data-quick-method="pin"]');
                  f.elements.namedItem("pin").value=args[0];
                  if(args[1]){
                    f.elements.namedItem("repeat").value=args[0];
                    f.elements.namedItem("password").value=args[1];
                  }
                  f.querySelector("button").click();
                  return true;""",pin,data["password"] if setup else "")
            submit(data["pin"],True)
            self.wait("[data-screen-lock]")
            self.click("[data-screen-lock]")
            self.wait("[data-identity-state=locked]")
            self.wait(base)
            submit(data["pin"]+"1")
            wait(lambda:self.b.panel("return !!win.document.querySelector('.id-quick [role=status]')?.textContent.includes('Осталось попыток');"),
                 "отклонение неверного PIN",35)
            assert not self.visible("[data-identity-state=unlocked]")
            submit(data["pin"])
            self.wait("[data-identity-state=unlocked]")
            self.fast()
            self.wait("[data-screen-lock]")
            self.action("lock")
            self.wait("[data-identity-state=locked]")
            assert not self.visible(base)
            return self.handle("unlock",{"password":data["password"]})
        if op=="linked_enable":
            self.home();self.fast()
            selector="[data-space-switch]"
            self.wait(selector)
            self.click(selector)
            wait(lambda:self.b.panel("return !!win.document.querySelector(args[0])?.checked;",selector),"история",20)
            selector="[data-media-switch]"
            self.click(selector)
            wait(lambda:self.b.panel("return !!win.document.querySelector(args[0])?.checked;",selector),"вложения",20)
            return True
        if op=="linked_notice":
            if not self.visible("[data-login-alert]"):return False
            self.click("[data-login-alert] button:last-child")
            wait(lambda:not self.visible("[data-login-alert]"),"прочитанное уведомление",15)
            return True
        if op in ("device_sync_auto","device_sync_auto_status","device_sync_conflicts","device_sync_resolve"):
            self.home();self.fast();self.wait(".id-device-sync summary")
            if not self.b.panel("return win.document.querySelector('.id-device-sync').open;"):
                self.click(".id-device-sync summary")
            if op=="device_sync_auto":
                selector=".id-device-sync input[type=checkbox]"
                current=self.b.panel("return win.document.querySelector(args[0]).checked;",selector)
                if current is not data["enabled"]:tap(self.b,selector)
                wait(lambda:self.b.panel("return win.document.querySelector(args[0]).checked===args[1];",selector,data["enabled"]),"режим синхронизации",30)
                return True
            if op=="device_sync_auto_status":
                return self.b.panel("""return await win.altNetVoice.air('airOwnSyncStatus',JSON.stringify({device:args[0]}));""",data["device"])
            self.action("device-sync-status")
            wait(lambda:self.b.panel("return !!win.document.querySelector('.id-device-sync [role=status]');"),"проверка конфликтов",60)
            if op=="device_sync_resolve":
                self.wait('[data-identity-action="device-sync-resolve"]')
                self.action("device-sync-resolve")
                wait(lambda:self.b.panel("return !win.document.querySelector('[data-identity-action=device-sync-resolve]');"),"разрешение конфликта",60)
                return True
            return self.b.panel("return win.document.querySelectorAll('[data-identity-action=device-sync-resolve]').length;")
        if op in ("device_sync_create","device_roster_create","device_sync_receive","device_sync_receive_may_defer"):
            self.home()
            profile=data["profile"]
            if profile not in ("anon","fast"):raise ValueError("Unknown profile")
            button=f'button[data-identity-mode="{profile}"]'
            self.click(button)
            self.wait(button+'[aria-pressed="true"]')
            self.wait(".id-device-sync summary")
            if not self.b.panel("return win.document.querySelector('.id-device-sync').open;"):
                self.click(".id-device-sync summary")
            selector="[data-device-roster-recipient]" if op=="device_roster_create" else "[data-device-sync-recipient]" if op=="device_sync_create" else "[data-device-sync-sender]"
            index=self.b.panel("return [...win.document.querySelector(args[0]).options].findIndex(x=>x.value===args[1]);",selector,data["device"])
            if index<1:raise RuntimeError("Own device is not available")
            self.b.panel("""const el=win.document.querySelector(args[0]);
                el.value=args[1]; el.dispatchEvent(new win.Event('change', Cu.cloneInto({bubbles:true},content)));
                return el.value;""",selector,data["device"])
            wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,data["device"]),"выбор своего устройства",30)
            if op in ("device_sync_create","device_roster_create"):
                self.action("device-roster-create" if op=="device_roster_create" else "device-sync-create")
                return self.value("device-roster-packet" if op=="device_roster_create" else "device-sync-packet")
            self.field("device-sync-input",data["packet"])
            self.action("device-sync-receive")
            result=wait(lambda:self.b.panel("return win.document.querySelector('.id-device-sync [role=status]')?.textContent || win.document.querySelector('.id-device-sync [role=alert]')?.textContent;"),"приём пакета",120)
            if op=="device_sync_receive_may_defer":
                # The roster can be saved while data remains intentionally unacknowledged.
                return "saved" if "сохран" in result.lower() else "deferred"
            if "сохран" not in result.lower():raise RuntimeError("Не подтверждён приём пакета")
            return True
        if op == "reputation_delete":
            self.handle("reputation_read",{"profile":data["profile"]})
            clicked=self.b.panel("""const row=[...win.document.querySelectorAll('.rep-list .rep-item')]
              .find(e=>e.querySelector('strong')?.textContent===args[0]);
              const b=row?.querySelector('button[aria-label^="Удалить отметку"]');if(!b)return false;b.click();return true;""",data["label"])
            if not clicked:raise RuntimeError("Отметка не найдена")
            wait(lambda:self.b.panel("""return ![...win.document.querySelectorAll('.rep-list .rep-item')]
              .some(e=>e.querySelector('strong')?.textContent===args[0]);""",data["label"]),"удаление отметки",60)
            return True
        if op == "storage_split_check":
            # Keep encrypted values inside the disposable browser process only;
            # return no account ciphertext, identity, or private content to the controller.
            return self.b.panel("""const changes=Cu.cloneInto([{op:'read',key:'current'}],content);
              const [row]=await win.altNetRecords.batch('altnet-account-v1',changes);
              if(!row)throw Error('Missing isolated account row');
              if(args[0]==='capture') {win.__qaSplitRow={book:row.book,vault:row.vault,reputation:row.reputation};return true;}
              const old=win.__qaSplitRow;delete win.__qaSplitRow;
              return !!old && typeof row.reputation==='string' && row.book===old.book &&
                row.vault===old.vault && row.reputation!==old.reputation;""",data["stage"])
        if op == "reputation_network_ready":
            # The dialog is unmounted while closed. Open it using its public UI
            # event, then require an enabled contact from the native book.
            return self.b.panel("""const doc=win.document;
              if (!doc.querySelector('[data-air-contacts]')) {
                win.dispatchEvent(new win.CustomEvent('altnet-open-contact-air'));
                return false;
              }
              const ready=!![...doc.querySelectorAll('[data-air-contact]')]
                .find(e=>e.dataset.airContact===args[0] && !e.disabled);
              if(ready)doc.querySelector('[data-air-contacts] button[aria-label="Закрыть Эфир"]')?.click();
              return ready;""",data["contact"])
        if op == "reputation_network_delivery":
            self.click(".rep-send button.rep-close","Проверить доставку")
            self.wait("[data-reputation-delivery]")
            return self.b.panel("""return [...win.document.querySelectorAll('[data-reputation-delivery] li')]
              .map(e=>e.dataset.state);""")
        if op == "reputation_network_raw_count":
            return self.b.panel("""const e=win.document.querySelector('[data-reputation-received-count]');
              return Number(e?.textContent.match(/([0-9]+) *$/)?.[1] ?? -1);""")
        if op == "reputation_capture_graph":
            self.home();self.fast();self.b.panel("win.location.hash='#section/reputation';return true;")
            self.wait(".rep-page")
            selected=self.b.panel("""const row=[...win.document.querySelectorAll('.rep-item')].find(e=>e.querySelector('strong')?.textContent===args[0]);
              const b=row?.querySelector('button[aria-label^="Поделиться отметкой"]');if(!b)return false;b.click();return true;""",data["label"])
            if not selected:raise RuntimeError("Test mark missing")
            self.click("[data-reputation-export-graph]")
            self.wait('textarea[aria-label="Подписанная отметка"]')
            return self.b.panel("return win.document.querySelector('textarea[aria-label=\"Подписанная отметка\"]').value;")
        if op == "reputation_replay_graph":
            # Test-only button forwards the earlier synthetic bundle using the
            # real native bridge and a real pointer gesture. No profile data
            # or token is printed in the test report.
            self.b.panel("""const old=win.document.querySelector('[data-qa-replay]');old?.remove();
              const b=win.document.createElement('button');b.dataset.qaReplay='1';b.textContent='QA';
              b.style.cssText='position:fixed;left:8px;top:8px;z-index:2147483647';
              b.addEventListener('click',()=>{win.altNetVoice.air('airReputationSend',JSON.stringify({contact:args[0],token:args[1]}))
                .then(()=>{b.dataset.result='queued'},()=>{b.dataset.result='failed'});},{once:true});
              win.document.body.append(b);return true;""",data["contact"],data["token"])
            tap(self.b,"[data-qa-replay]")
            result=wait(lambda:self.b.panel("return win.document.querySelector('[data-qa-replay]')?.dataset.result;"),"повтор старого пакета",30)
            self.b.panel("win.document.querySelector('[data-qa-replay]')?.remove();return true;")
            return result=="queued"
        if op in ("reputation_network_send","reputation_network_count","reputation_network_summary"):
            self.home()
            self.fast()
            self.b.panel("win.location.hash='#section/reputation';return true;")
            self.wait(".rep-page")
            if op == "reputation_network_send":
                selected=self.b.panel("""const row=[...win.document.querySelectorAll('.rep-item')].find(
                  e=>e.querySelector('strong')?.textContent===args[0]);
                  const b=row?.querySelector('button[aria-label^="Поделиться отметкой"]');
                  if(!b)return false;b.scrollIntoView({block:'center',behavior:'instant'});b.click();return true;""",data["label"])
                if not selected:raise RuntimeError("Test mark missing")
                self.wait("[data-reputation-recipient]")
                index=self.b.panel("""return [...win.document.querySelector('[data-reputation-recipient]').options]
                  .findIndex(option=>option.value===args[0]);""",data["contact"])
                if index<1:raise RuntimeError("Recipient missing from verified contact options")
                tap(self.b,"[data-reputation-recipient]")
                subprocess.run(["xdotool","key","--clearmodifiers","Home",*["Down"]*index,"Return"],check=True)
                prepare="[data-reputation-withdraw]" if data.get("withdraw") is True else "[data-reputation-prepare]"
                wait(lambda:self.b.panel("""const s=win.document.querySelector('[data-reputation-recipient]');
                  const b=win.document.querySelector(args[1]);
                  return s?.value===args[0] && !!b && !b.disabled;""",data["contact"],prepare),"выбор получателя",30)
                self.click(prepare)
                self.wait("[data-reputation-send]")
                # This must be a physical input event: both native bridge layers
                # reject DOM-generated clicks and missing user activation.
                self.dismiss_tips()
                tap(self.b,"[data-reputation-send]")
                outcome=wait(lambda:self.b.panel("""return win.document.querySelector('[data-reputation-queued]')?'queued':
                  win.document.querySelector('.rep-send [role=alert]')?'rejected':null;"""),"отправка оценки",120)
                if outcome!="queued":raise RuntimeError("Native bridge rejected reputation send")
                return True
            if op == "reputation_network_count":
                self.wait("[data-reputation-received-count]")
                return self.b.panel("""const s=win.document.querySelector('[data-reputation-received-count]').textContent;
                  return Number(s.match(/([0-9]+) *$/)?.[1] ?? -1);""")
            self.wait("[data-reputation-subject]")
            index=self.b.panel("""return [...win.document.querySelector('[data-reputation-subject]').options]
              .findIndex(option=>option.value==='content');""")
            if index<0:raise RuntimeError("Content subject option missing")
            tap(self.b,"[data-reputation-subject]")
            subprocess.run(["xdotool","key","--clearmodifiers","Home",*["Down"]*index,"Return"],check=True)
            self.wait("[data-reputation-target-cid]")
            tap(self.b,"[data-reputation-target-cid]")
            self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',data["cid"])
            subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
            wait(lambda:self.b.panel("return win.document.querySelector('[data-reputation-target-cid]')?.value===args[0];",data["cid"]),"идентификатор материала",30)
            self.click("[data-reputation-summary]")
            self.wait('[data-reputation-count="trusted"]')
            return self.b.panel("""return Object.fromEntries(['trusted','caution','blocked'].map(
              n=>[n,Number(win.document.querySelector('[data-reputation-count="'+n+'"] dd').textContent)]));""")
        if op in ("reputation_set", "reputation_read"):
            self.home()
            mode = data["profile"]
            if mode not in ("anon", "fast"):
                raise ValueError("Unknown profile")
            self.click('button[data-identity-mode="'+mode+'"]')
            self.wait('button[data-identity-mode="'+mode+'"][aria-pressed="true"]')
            self.b.panel("win.location.hash='#section/reputation';return true;")
            self.wait(".rep-page")
            if op == "reputation_set":
                self.click(".rep-tabs button", "Материал")
                self.wait('.rep-composer input[placeholder="bafy…"]')
                for selector,value in (
                    ('.rep-composer input[placeholder="bafy…"]',data["cid"]),
                    ('.rep-composer input[maxlength="120"]',data["label"]),
                ):
                    tap(self.b,selector)
                    # Не зависеть от задержек clipboard в соседнем профиле Xvfb.
                    self.b.panel("""
                        const el=win.document.querySelector(args[0]);
                        win.Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype,"value").set.call(el,args[1]);
                        el.dispatchEvent(new win.Event("input",Cu.cloneInto({bubbles:true},win)));
                        return true;
                    """,selector,value)
                    wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,value),
                         "поле личной отметки",30)
                selector=".rep-composer select"
                if data["mark"] not in ("trusted","caution","blocked"):
                    raise ValueError("Unknown personal mark")
                tap(self.b,selector)
                keys=["Home"]+["Down"]*("trusted","caution","blocked").index(data["mark"])+["Return"]
                subprocess.run(["xdotool","key","--clearmodifiers",*keys],check=True)
                wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,data["mark"]),
                     "выбор личной отметки",30)
                tap(self.b,".rep-composer button.rep-save")
                wait(lambda:self.b.panel("return !!win.document.querySelector('.rep-composer [role=status]');"),"сохранение отметки",60)
            return self.b.panel("""return [...win.document.querySelectorAll('.rep-list .rep-item')]
              .map(e=>({label:e.querySelector('strong')?.textContent,
                        mark:e.querySelector('.rep-mark')?.textContent,
                        detail:e.querySelector('small')?.textContent}));""")
        if op=="return_to_card":
            # При возврате из браузера адрес панели остаётся прежним. Нужна кнопка возврата.
            tap(self.b,".browser-return")
            self.wait("[data-identity-state=unlocked]")
            self.wait("[data-profile-card=contact]")
            return True
        if op=="fast_unknown":
            self.home()
            self.fast()
            self.contacts()
            return self.b.panel("""
              const contacts=Array.from(win.document.querySelectorAll('button[data-identity-contact]'));
              return contacts.some(e=>e.dataset.identityContact===args[0]) &&
                !contacts.some(e=>e.dataset.identityContact===args[1]);
            """,data["known"],data["other"])
        if op in ("movie_publish","movie_mirror","movie_resume"):
            assert Path.home()==Path("/tmp/home")
            large=data.get("large",False)
            if op=="movie_publish":
                if large:assert not data.get("movies")
                else:assert len(data["movies"])==(1 if data.get("encode") else 2) and all(0<len(m)<3500000 for m in data["movies"])
            else:
                assert "movies" not in data and len(data["cid"])==59
            self.home()
            self.fast()
            self.wait("[data-fast-store]")
            self.b.panel("win.document.querySelector('[data-fast-store]').open=true;return true;")
            self.wait("[data-film-library]")
            self.b.panel("win.document.querySelector('[data-film-library]').open=true;return true;")
            if op=="movie_resume":
                self.wait("[data-film-library] [data-queue-limit]:enabled")
                assert self.b.panel("return win.document.querySelector('[data-film-library] [data-queue-limit]').value==='2048';")
                wait(lambda:self.visible("[data-film-library] [data-queue-state=running]"),"автостарт",90)
                self.set_download_limit("[data-film-library]",0)
                wait(lambda:self.visible("[data-film-library] [data-queue-complete]"),"возобновление",240)
                return self.b.panel("""
                  const d=win.document.querySelector("[data-film-library] [data-queue-complete]").dataset;
                  win.document.querySelector("[data-fast-store]").open=false;
                  return {count:Number(d.queueReused),same:d.queueComplete===args[0],bytes:Number(d.queueBytes)};
                """,data["cid"])
            if op=="movie_mirror":
                self.click("[data-film-library] button","Хранить по ссылке")
                self.wait("[data-film-address]")
                tap(self.b,"[data-film-address]")
                self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',"ipfs://"+data["cid"])
                subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
            else:
                self.wait("[data-film-title]")
                tap(self.b,"[data-film-title]")
                self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',"Орбита")
                subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
                if large:size=self.large_movie()
                else:assert self.b.panel("""
                    const el=win.document.querySelector("[data-film-files]");
                    const dt=new content.DataTransfer();
                    for(const [i,s] of args[0].entries()){
                      const a=Uint8Array.from(atob(s),x=>x.charCodeAt(0));
                      const ext=args[0].length===1?"mp4":"webm";
                      dt.items.add(new content.File(Cu.cloneInto([a],content),i+"."+ext,Cu.cloneInto({type:"video/"+ext},content)));
                    }
                    el.files=dt.files;
                    el.dispatchEvent(new content.Event("change",Cu.cloneInto({bubbles:true},content)));
                    return el.files.length===args[0].length;
                """,data["movies"])
            if data.get("encode"):
                self.wait("[data-film-encoding]")
                assert self.b.panel("return win.document.querySelector('[data-film-encoding]').value==='auto';")
                tap(self.b,"[data-film-prepare]")
            else:self.click("[data-film-prepare]")
            for action in ("[data-film-store]","[data-film-result=saved]"):
                wait(lambda:self.visible(action) or self.visible("[data-film-library] [role=alert]"),action,
                     260 if op=="movie_publish" and data.get("encode") and action=="[data-film-store]" else 160)
                assert self.visible(action),self.b.panel("return win.document.querySelector('[data-film-library] [role=alert]')?.textContent?.slice(0,125);")
                if action=="[data-film-store]":
                    if data.get("encode"):
                        versions=self.b.panel(r"""
                          const text=win.document.querySelector('[data-film-root]').previousElementSibling.textContent;
                          return Array.from(text.matchAll(/(\d+)p · /g),m=>Number(m[1]));
                        """)
                        assert versions==[360,720,1080],("Prepared heights",versions)
                    tap(self.b,action)
                    if data.get("interrupt"):
                        wait(lambda:self.visible("[data-film-library] [data-queue-job]") or self.visible("[data-film-library] [role=alert]"),"очередь",30)
                        assert self.visible("[data-film-library] [data-queue-job]"),self.b.panel("""
                          const [q]=await win.altNetRecords.batch('media-storage',Cu.cloneInto([{op:'queue',key:''}],content));
                          return {ticket:q.ticket,count:q.items.length};
                        """)
                        self.wait("[data-film-library] [data-queue-all]:enabled")
                        tap(self.b,"[data-film-library] [data-queue-all]")
                        self.wait("[data-film-library] [data-queue-all][aria-pressed=true]:enabled")
                        def sample():
                            return self.b.panel("""
                              const d=win.document.querySelector("[data-film-library] [data-queue-job]")?.dataset;
                              return d?{present:Number(d.queuePresent),total:Number(d.queueCount),speed:Number(d.queueSpeed)}:null;
                            """)
                        self.set_download_limit("[data-film-library]",2048)
                        paused=sample()
                        time.sleep(1)
                        assert paused and sample()==paused and paused["speed"]==0
                        tap(self.b,"[data-film-library] [data-queue-all]")
                        peak=0
                        def check_first():
                            nonlocal peak
                            row=sample() or {}
                            peak=max(peak,row.get("speed",0))
                            return row.get("present",0)>paused["present"]
                        wait(check_first,"записаны первые тома",140)
                        assert peak>0
                        return sample()
            cid=self.b.panel("""
                const root=win.document.querySelector("[data-film-root]").textContent.slice(7);
                win.document.querySelector("[data-fast-store]").open=false;
                return root;
            """)
            return dict(size=size,cid=cid) if large and op=="movie_publish" else cid
        if op=="fast_cut_range":
            # Закрываем только транспорт одноразового клиента. pidfd исключает
            # повторное использование номера процесса между проверкой и сигналом.
            import os,signal
            assert Path.home()==Path("/tmp/home") and not Path("/etc/altnet-browser/mesh.json").exists()
            pid=self.b.script("return Services.appinfo.processID;")
            assert type(pid) is int and pid>1
            children=set()
            for group in (Path("/proc")/str(pid)/"task").iterdir():
                try:children.update((group/"children").read_text().split())
                except FileNotFoundError:pass
            expected=b"/opt/altnet-browser/Browser/altnet-linux/voice_transport.py"
            def is_worker(path):
                return (path.stat().st_uid==os.getuid() and
                        (path/"stat").read_text().rsplit(")",1)[1].split()[1]==str(pid) and
                        (path/"cmdline").read_bytes().split(bytes([0]))[-3:]==[expected,b"--contact-air",b""] and
                        b"HOME=/tmp/home" in (path/"environ").read_bytes().split(bytes([0])))
            matches=[]
            for child in children:
                path=Path("/proc")/child
                try:
                    if is_worker(path):matches.append(path)
                except (FileNotFoundError,ProcessLookupError,PermissionError):pass
            path,=matches
            handle=os.pidfd_open(int(path.name))
            try:
                assert is_worker(path)
                # Индикатор начала отправки берём из локального бюджета профиля.
                # Получатель независимо доказывает, что успел принять часть ответа.
                policy=Path.home()/".local/share/altnet/replica-policy"
                meter,=policy.glob("monthly-*.json")
                def counter():
                    assert meter.resolve(strict=True)==meter and meter.stat().st_size<=1024
                    return json.loads(meter.read_bytes())["sent"]
                start=counter()
                end=time.monotonic()+35
                print(json.dumps({"armed":True}),flush=True)
                while time.monotonic()<end:
                    delta=counter()-start
                    if delta>=(96 if data.get("playback") else 1280)*1024:
                        assert is_worker(path)
                        signal.pidfd_send_signal(handle,signal.SIGTERM)
                        return delta
                    time.sleep(.005)
                raise TimeoutError("Нет ожидаемой выдачи блоков, учтено "+str(delta))
            finally:os.close(handle)
        if op=="movie_sources":
            return self.b.panel("""
              const [u]=await win.altNetRecords.batch('replica-settings',Cu.cloneInto([{op:'status',key:''}],content));
              return u.stats?.dualReads||0;
            """)
        if op in ("fast_publish","fast_join","fast_status","fast_pressure","fast_release","fast_neighbor","fast_remove_fixture","fast_confirmed_ui","fast_watch","fast_measure","fast_batch"):
            assert Path.home()==Path("/tmp/home") and not Path("/etc/altnet-browser/mesh.json").exists()
            if op in ("fast_measure","fast_batch"):
                return self.b.panel("""
                  const [bytes]=await win.altNetRecords.batch('site-transport',Cu.cloneInto(
                    [{profile:'fast',cid:args[0],select:args[1]}],content));
                  if(!args[2])return bytes.byteLength;
                  const hash=await win.crypto.subtle.digest("SHA-256",bytes);
                  return [bytes.byteLength,ChromeUtils.base64URLEncode(hash,{pad:false})];
                """,data["cid"],data["ids"],op=="fast_batch")
            if op=="fast_status":
                return self.b.panel("""
                  const [u]=await win.altNetRecords.batch('replica-settings',Cu.cloneInto([{op:'status',key:''}],content));
                  const rows=await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto(
                    ['fast','anon'].map(p=>({op:'read',key:'profile:'+p+':'+args[0]})),content));
                  return {cached:rows.some(r=>r!==undefined),used:u.used,has:!!u.items?.some(i=>i.cid===args[0]),
                    automatic:u.contacts?.automatic===true,copies:u.stats?.copies??0,relief:u.stats?.relief??0,
                    target:u.stats?.target??0,published:u.stats?.published===true,
                    indirect:u.stats?.indirect===true,via:u.stats?.viaStored??0,
                    assist:u.contacts?.assist===true,accept:u.contacts?.accept===true,
                    rendered:Number(win.document.querySelector('[data-fast-report]')?.dataset.fastReport??-1),
                    comparison:!!win.document.querySelector('[data-fast-speed]'),
                    samples:u.stats?.speedSamples??0,choices:u.stats?.speedChoices??0,
                    best:u.stats?.chosenKiBps??0,other:u.stats?.alternativeKiBps??0,
                    dual:u.stats?.dualReads??0,sent:u.stats?.outgoingBytes??0,
                    parallel:u.stats?.parallelBlocks??0,split:u.stats?.lastSplit??[],reassigned:u.stats?.reassignedBlocks??0,
                    recovery:u.stats?.lastRecovery??null,
                    reserve:u.reserve,stored:u.stats?.stored??0};
                """,data["cid"])
            self.home()
            self.fast()
            publish=op=="fast_publish"
            if publish:
                import base64,hashlib
                car=base64.b64decode(data["car"],validate=True)
                if data.get("generated"):
                    small,large=(8,24) if data.get("album") else (1,3)
                    assert small*1024**2<len(car)<large*1024**2 and hashlib.sha256(car).hexdigest()==data["generated"]
                else:
                    assert hashlib.sha256(car).hexdigest()=="bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3"
                assert re.fullmatch("b[a-z2-7]{58}",data["cid"])
                created=self.b.panel("""
                  const car=Uint8Array.from(atob(args[1]),s=>s.charCodeAt(0)).buffer;
                  const [r]=await win.altNetRecords.batch('site-publication',Cu.cloneInto(
                    [{op:'start',key:args[0],value:{mode:'both',car}}],content));
                  return r.active && r.mesh && r.cid===args[0];
                """,data["cid"],data["car"])
                assert created
            self.wait("[data-fast-store]")
            self.b.panel("win.document.querySelector('[data-fast-store]').open=true;return true;")
            self.wait("[data-fast-contacts]")
            if op=="fast_watch":
                self.wait("[data-fast-report]")
                return True
            if op=="fast_confirmed_ui":
                wait(lambda:self.visible('[data-fast-report="1"] [data-fast-indirect="yes"]'),"подтверждение через контакт",35)
                self.b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")
                return True
            if op=="fast_remove_fixture":
                wait(lambda:self.b.panel("return !!win.document.querySelector('[data-fast-store] .tc-item');"),"запись на диске",25)
                assert self.b.panel("""
                  const items=win.document.querySelectorAll('[data-fast-store] .tc-item');
                  if(items.length!==1 || items[0].querySelector('code').textContent!==args[0])return false;
                  items[0].closest('details').open=true;return true;
                """,data["cid"])
                tap(self.b,"[data-fast-store] .tc-item button")
                tap(self.b,"[data-fast-store] button","Удалить копию по CID")
                tap(self.b,"[data-fast-store] [data-copy-confirm]")
                wait(lambda:self.b.panel("return !win.document.querySelector('[data-fast-store] .tc-item');"),"удаление копии",25)
                self.b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")
                return True
            if op=="fast_neighbor":
                key=data["key"]
                assert key in ("extend","assist","accept")
                self.b.panel("win.document.querySelector('[data-fast-neighbors]').open=true;return true;")
                selector="[data-fast-"+key+"]"
                wait(lambda:self.b.panel("return !win.document.querySelector(args[0]).matches(':disabled');",selector),
                     "доступность настройки "+key,25)
                if self.b.panel("return win.document.querySelector(args[0]).checked;",selector)!=data["enabled"]:
                    tap(self.b,selector)
                    tap(self.b,"[data-fast-apply]")
                wait(lambda:self.b.panel("""
                    const [u]=await win.altNetRecords.batch('replica-settings',Cu.cloneInto([{op:'status',key:''}],content));
                    return u.contacts?.[args[0]]===args[1];
                """,key,data["enabled"]),"разрешение "+key,25)
                self.b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")
                return True
            if not publish:
                fields=(("[data-fast-directory]","/tmp/home"),("[data-fast-quota]","1")) if op=="fast_join" else ()
                fields+=(("[data-fast-reserve]","1" if op=="fast_pressure" else "0"),)
                for selector,value in fields:
                    tap(self.b,selector)
                    self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',value)
                    subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
                    wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,value),
                         "поле хранилища "+selector,15)
                tap(self.b,"[data-fast-save]")
                if op!="fast_join":
                    self.wait("[data-fast-store] [role=status]")
                    # Содержимое списка монтируется только в открытом хранилище.
                    if op!="fast_pressure":
                        self.b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")
                    return True
            tap(self.b,"[data-fast-publish]" if publish else "[data-fast-auto]")
            tap(self.b,"[data-fast-apply]")
            self.wait("[data-fast-report]" if publish else "[data-fast-traffic]")
            self.b.panel("win.document.querySelector('[data-fast-store]').open=false;return true;")
            return True
        if op=="offline_files":
            if not data["channel"]:
                self.home()
                self.fast()
            return native["offline_attachment"](self.b,data["peer"],data["task"],data["helper"],data["count"],data["channel"])
        if op=="attachments":
            self.home()
            self.fast()
            return native["contact_files"](self.b,data["peer"],data["task"],"fast")
        if op=="community":
            self.home()
            self.fast()
            return native["community"](self.b,tap,data["cid"],"fast",data["task"],peer=data.get("peer"))
        if op=="video_hub":
            self.home()
            self.fast()
            return native["video_hub"](self.b,tap,data["cid"],"fast",data["task"])
        if op=="edit_showcase":
            self.home()
            self.fast()
            self.click(".pc-edit")
            self.click("[data-showcase]")
            self.click('.pc-choices button[aria-label="Комета"]')
            self.click('.pc-choices button[aria-label="Лёд"]')
            self.click(".pc-materials button.id-link")
            for selector,value in (("[data-card-bio]","Полевой атлас"),
                    ('.pc-edit-item input[maxlength="60"]',"▶ #altdev Звёздная карта" if data.get("hub") else "Звёздная карта"),
                    ('.pc-edit-item input[maxlength="200"]',data["cid"])):
                self.wait(selector)
                tap(self.b,selector)
                self.b.script('Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(arguments[0]);',value)
                subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","ctrl+v"],check=True)
                wait(lambda:self.b.panel("return win.document.querySelector(args[0]).value===args[1];",selector,value),
                     "поле витрины "+selector,15)
            tap(self.b,'[data-identity-action="rename"]')
            wait(lambda:self.visible('[data-profile-card=self] .pc-bio'),"сохранение витрины",35)
            return self.value("fingerprint")
        if op in ("has_showcase","open_showcase","open_demand"):
            self.home()
            self.fast()
            self.contacts()
            assert re.fullmatch(r"[a-f0-9]{64}",data["id"])
            self.click('button[data-identity-contact="'+data["id"]+'"]')
            sel='[data-profile-card=contact]'
            self.wait(sel)
            try:
                if not self.visible(sel+' .pc-bio'):return False
                self.click(sel+' [data-card-tab=materials]')
                self.wait(sel+' .pc-cid')
                matches=self.b.panel("""
                    const c=win.document.querySelector('[data-profile-card=contact]');
                    return c.querySelector('.pc-bio').textContent==='Полевой атлас' &&
                        !!c.querySelector('.bm-mark[data-glyph=comet][data-palette=frost]') &&
                        c.querySelector('.pc-cid code').textContent===args[0] &&
                        c.querySelector('.pc-cid b').textContent===args[1];
                """,data["cid"],"▶ #altdev Звёздная карта" if data.get("hub") else "Звёздная карта")
                if op=="has_showcase" or not matches:return matches
                self.click(sel+" [data-card-material]")
                if op=="open_showcase":
                    wait(lambda:self.b.panel("""
                      const c=win.document.querySelector('[data-profile-card=contact]');
                      return ['trusted','caution','blocked'].map(n=>c.querySelector('[data-reputation-count="'+n+'"] dd')?.textContent).join()==='1,0,0';
                    """),"итог оценок в карточке",20)
                self.click(sel+" [data-card-open]")
                self.wait(".browser-profile-import code")
                assert self.b.panel("return win.document.querySelector('.browser-profile-import code').textContent===args[0];",data["cid"])
                self.click(".browser-profile-import button","Получить через Yggdrasil")
                wait(lambda:self.visible('iframe[title="Орбита"]') or self.visible('.browser-profile-import [role=alert]'),"публикация из карточки",45)
                assert self.visible('iframe[title="Орбита"]')
                if data.get("playback"):
                    def start_player(read):
                        self.b.script(native["WINDOW"]+"w.focus();b.focus();")
                        x,y=read("""
                          if (v.currentSrc || v.hasAttribute('src'))return false;
                          v.removeAttribute("muted");v.muted=false;v.volume=1;
                          const button=d.querySelector(".alt-media-load");
                          f.scrollIntoView({block:"center",behavior:"instant"});
                          button.scrollIntoView({block:"center",behavior:"instant"});
                          const rect=f.getBoundingClientRect(),r=button.getBoundingClientRect();
                          const x=r.x+r.width/2,y=r.y+r.height/2;
                          if(d.elementFromPoint(x,y)!==button)return false;
                          return [rect.x+f.clientLeft+x,rect.y+f.clientTop+y];
                        """)
                        dx,dy=self.b.script(native["WINDOW"]+"""
                          const r=b.getBoundingClientRect();return [w.mozInnerScreenX+r.x,w.mozInnerScreenY+r.y];
                        """)
                        subprocess.run(["xdotool","mousemove",str(round(dx+x)),str(round(dy+y)),"click","1"],check=True)
                if data.get("movie"):
                    def screen(js):
                        return self.b.panel("""
                          const f=content.document.querySelector('iframe[title="Орбита"]');
                          const d=f.contentDocument,v=d.querySelector("video");
                          if(!v || f.sandbox.value!=="allow-scripts")return false;
                        """+js)
                    wait(lambda:screen("return !!d.querySelector('.alt-media-load') && !v.currentSrc;"),"видео до нажатия",25)
                    if data.get("playback"):
                        assert data.get("encode")
                        def ready():
                            if data.get("fixedHD"):
                                assert screen("""
                                  const option=d.querySelector("select[aria-label='Качество видео']");
                                  if(option?.options[3]?.textContent!=='1080p')return false;
                                  option.value='2';
                                  option.dispatchEvent(new d.defaultView.Event('change',{bubbles:true}));
                                  return option.value==='2';
                                """)
                            print('{"playing":true}',flush=True)
                        return native["watch_video"](screen,lambda:start_player(screen),ready)
                    assert screen("v.muted=true;d.querySelector('.alt-media-load').click();return true;")
                    if data.get("large"):
                        wait(lambda:screen("return v.currentSrc.startsWith('blob:') && !v.error && v.currentTime>0.3 && v.videoHeight===720 && v.duration>77;"),"начало большой записи",75)
                        assert screen("v.currentTime=73.1;return true;")
                        wait(lambda:screen("return !v.error && v.currentTime>73.4 && !v.seeking && v.videoHeight===720 && v.buffered.length>=2;"),"конец большой записи",100)
                        return screen("v.pause();return !v.error;")
                    low,high,level=(360,1080,2) if data.get("encode") else (180,360,1)
                    def playing(height, after, phase, seconds):
                        last={}
                        def sample():
                            state=screen("""return {blob:v.currentSrc.startsWith("blob:"),time:v.currentTime,
                                height:v.videoHeight,error:v.error?.code||0,seek:v.seeking,ready:v.readyState,
                                options:Array.from(d.querySelector("select")?.options||[],o=>o.textContent)};""")
                            if not state:return False
                            last.update(state)
                            return (state["blob"] and not state["error"] and state["time"]>after and
                                    not state["seek"] and state["height"]==height and len(state["options"])==level+2)
                        try:wait(sample,phase,seconds)
                        except Exception as exc:raise RuntimeError(f"{phase} {last}") from exc
                    playing(low,0.3,"низкое качество",70)
                    assert screen(f"d.querySelector('select').value='{level}';v.currentTime=12.1;return true;")
                    playing(high,12.4,"высокое качество",60)
                    assert screen("v.pause();return v.buffered.length>=2;")
                    return True
                if data.get("progressive"):
                    # Только QA-драйвер с системными правами видит изолированный документ.
                    def page_media(js):
                        return self.b.panel("""
                          const f=content.document.querySelector('iframe[title="Орбита"]');
                          if(!f || f.sandbox.value!=='allow-scripts')return false;
                          const d=f.contentDocument;
                          if(!d)return false;
                          const v=d.querySelector("video"),imgs=Array.from(d.images);
                          if(!v || imgs.length!==3)return false;
                        """+js)
                    wait(lambda:page_media("""return imgs[0].naturalWidth>100 &&
                        imgs.slice(1).every(i=>!i.hasAttribute('src')) && !v.hasAttribute('src') &&
                        d.body.innerText.includes('Северная обсерватория');"""),"отложенные медиа",40)
                    assert self.b.panel("""
                      const [row]=await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto(
                        [{op:'read',key:'profile:fast:'+args[0]}],content));
                      return row===undefined;
                    """,data["cid"])
                    for i in [1,2]:
                        assert page_media("imgs["+str(i)+"].scrollIntoView();return true;")
                        wait(lambda:page_media("return imgs["+str(i)+"].naturalWidth>100;"),"прокрутка",40)
                    if data.get("playback"):
                        return native["watch_video"](page_media,lambda:start_player(page_media),lambda:print('{"playing":true}',flush=True))
                    assert page_media("""if(v.currentSrc || v.hasAttribute('src'))return false;
                      v.muted=true;v.scrollIntoView();d.querySelector('.alt-media-load').click();return true;""")
                    wait(lambda:page_media("return !v.error && v.videoWidth===640 && v.currentTime>0.4;"),"видео",40)
                    if data.get("streaming"):
                        assert page_media("""if (!v.currentSrc.startsWith('blob:') || !(v.duration>17) ||
                          !v.buffered.length || v.buffered.end(0)>10) return false;
                          v.currentTime=14.1;return true;""")
                        wait(lambda:page_media("""return !v.error && !v.seeking && v.currentTime>14.4 &&
                          v.buffered.length>=2 && v.buffered.end(0)<10 && v.buffered.start(1)>11;"""),"переход вперёд",45)
                        assert page_media("v.currentTime=.5;return true;")
                        wait(lambda:page_media("""return v.currentSrc.startsWith('blob:') && !v.error &&
                          !v.seeking && v.currentTime>2.35 && v.currentTime<9;"""),"возврат к началу",45)
                        if data.get("measure"):return True
                        tap(self.b,".browser-tab-tools [data-download-center]")
                        self.set_download_limit(".an-downloads[open]",128)
                        tap(self.b,".an-downloads[open] [aria-label='Закрыть загрузки']")
                    tap(self.b,"[data-offline-copy]")
                    if data.get("streaming"):
                        tap(self.b,".browser-tab-tools [data-download-center]")
                        wait(lambda:self.b.panel("""
                          const d=win.document.querySelector('.an-downloads[open] [data-queue-job]')?.dataset;
                          return Number(d?.queuePresent)>=2 && Number(d.queuePresent)<Number(d.queueCount);
                        """),"проверенные блоки сайта",38)
                        progress=self.b.panel("""
                          const d=win.document.querySelector('.an-downloads[open] [data-queue-job]').dataset;
                          return {present:Number(d.queuePresent),total:Number(d.queueCount),speed:Number(d.queueSpeed)};
                        """)
                        tap(self.b,".an-downloads[open] [aria-label='Закрыть загрузки']")
                        return progress
                    wait(lambda:not self.visible(".browser-on-demand"),"полная копия",45)
                return self.b.panel("""
                    const rows=await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto(
                      ['fast','anon'].map(p=>({op:'read',key:'profile:'+p+':'+args[0]})),content));
                    return rows[0]!==undefined && rows[1]===undefined;
                """,data["cid"])
            finally:
                if op=="has_showcase":self.contacts()
        if op=="site_resume":
            self.home()
            self.fast()
            tap(self.b,"[data-download-center]")
            wait(lambda:self.visible(".an-downloads[open] [data-queue-complete]"),"автопродолжение сайта",110)
            proof=self.b.panel("""
              const d=win.document.querySelector('.an-downloads[open] [data-queue-complete]').dataset;
              const rows=await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto(
                ['fast','anon'].map(p=>({op:'read',key:'profile:'+p+':'+d.queueComplete})),content));
              return {same:d.queueComplete===args[0],reused:Number(d.queueReused),bytes:Number(d.queueBytes),
                isolated:rows[0]!==undefined && rows[1]===undefined};
            """,data["cid"])
            # Вкладки в верхней строке. Возвращаем прокрутку в начало, чтобы
            # при клике закреплённый заголовок не оказался поверх цели.
            def select_tab(name):
                selector='.an-downloads[open] [data-net-tab="'+name+'"]'
                def point():
                    return self.b.panel("""
                      const el=win.document.querySelector(args[0]);
                      el.closest('dialog').scrollTop=0;
                      const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
                      return el.contains(win.document.elementFromPoint(x,y)) ? [x,y] : null;
                    """,selector)
                # После загрузки параметров диска высота диалога меняется.
                # Не кликаем по старым координатам до окончания переразметки.
                def stable():
                    pos=point()
                    if not pos:return None
                    time.sleep(.4)
                    return pos if point()==pos else None
                x,y=wait(stable,"указатель над вкладкой "+name,8)
                bx,by,scale=self.b.script(native["WINDOW"]+"const r=b.getBoundingClientRect();return [w.mozInnerScreenX+r.x,w.mozInnerScreenY+r.y,w.devicePixelRatio];")
                x,y=round((x+bx)*scale),round((y+by)*scale)
                assert 0<x<1440 and 0<y<1000
                subprocess.run(["xdotool","mousemove",str(x),str(y),"click","1"],check=True,timeout=4)
                wait(lambda:self.visible(selector+"[aria-pressed=true]"),"выбор "+name,8)
                if name=="storage":
                    wait(lambda:self.visible(".an-downloads[open] [data-fast-contacts]"),"встроенное хранилище",25)
            for name in ("storage","hours","downloads"):select_tab(name)
            proof["pointerTabs"]=True
            tap(self.b,".an-downloads[open] [aria-label='Закрыть загрузки']")
            return proof
        if op=="rename_fast":
            self.home()
            self.fast()
            self.click("button","Изменить карточку")
            self.field("name",data["name"])
            self.field("callsign",data["callsign"])
            self.action("rename")
            wait(lambda:not self.visible('[data-identity-action="rename"]'),"сохранение позывного",30)
            return True
        if op=="contact_home":
            self.home()
            self.fast()
            self.contacts()
            return True
        if op=="browser_pid":
            return self.b.script("return Services.appinfo.processID;")
        if op=="entry_generation":
            transport=runpy.run_path("/opt/altnet-browser/Browser/altnet-linux/invite_transport.py")
            uri=transport["local_entry"]()
            return transport["entry_generation"](uri) if uri else None
        if op=="contact_labels":
            return self.b.panel("""return Object.fromEntries([...win.document.querySelectorAll('button[data-identity-contact]')].map(e=>[e.dataset.identityContact,e.innerText]));""")
        if op=="missed":
            return self.b.panel("""return [...win.document.querySelectorAll('[data-air-missed] li')].map(e=>e.innerText);""")
        if op in ("entry_on","entry_off","entry_view"):
            if not self.visible("[data-entry-state]"):
                self.home()
                self.fast()
                self.contacts()
                self.open("invite")
            if op == "entry_view":
                state = self.b.panel("""const el=win.document.querySelector('[data-entry-state]');
                    el.closest('section').scrollIntoView({block:'center',behavior:'instant'});
                    return {state:el.dataset.entryState,link:!!win.document.querySelector('[data-identity-value="join-link"]')};""")
                media["screen"](self.b,args.root/"entry.png")
                return state
            action = "start" if op == "entry_on" else "stop"
            expected = "ready" if op == "entry_on" else "off"
            selector = f'[data-entry-action="{action}"]:not(:disabled)'
            self.wait(selector)
            tap(self.b,selector)
            wait(lambda:self.visible(f'[data-entry-state="{expected}"]'),"entry "+expected,65)
            return expected
        if op=="issue_link":
            self.home()
            self.fast()
            self.contacts()
            self.open("invite")
            old=self.b.panel("""return win.document.querySelector('[data-identity-value="join-link"]')?.value;""")
            self.wait('[data-identity-action="network-link"]:not(:disabled)')
            tap(self.b,'[data-identity-action="network-link"]')
            link=wait(lambda:self.b.panel("""const el=win.document.querySelector('[data-identity-value="join-link"]');
                return el && el.value!==args[0] && el.value;""",old),"freshly issued link")
            if data.get("qr"):
                self.click("[data-link-qr] summary")
                return wait(lambda:self.b.panel("return win.document.querySelector('[data-link-qr] img')?.src;"),"one PNG QR")
            return link
        if op=="before_register":
            self.wait('[data-identity-state="absent"]')
            self.open_link(data)
            self.wait(".id-invite-note")
            return True
        if op=="open_join":
            self.home()
            self.fast()
            if "png" in data:
                self.contacts()
                self.open("receive")
                self.click(".id-qr summary")
                self.b.panel("""const bytes=Uint8Array.from(atob(args[0].split(',')[1]),c=>c.charCodeAt(0));
                  const file=new win.File(Cu.cloneInto([bytes.buffer],content),'invite.png',Cu.cloneInto({type:'image/png'},content));
                  const transfer=new win.DataTransfer();transfer.items.add(file);
                  const input=win.document.querySelector('.id-qr input[type=file]');input.files=transfer.files;
                  input.dispatchEvent(new win.Event('change',Cu.cloneInto({bubbles:true},content)));return true;""",data["png"])
            elif not data.get("pending"):
                self.open_link(data)
            sel='[data-identity-action="preview"]'
            def preview():
                view=self.b.panel("""return {ready:win.document.querySelector(args[0])?.textContent==='Войти по приглашению',
                    status:win.document.querySelector('.id-qr [role=status]')?.textContent};""",sel)
                if view.get("status") and view["status"]!="QR-код прочитан.":
                    raise RuntimeError("Чтение QR: "+view["status"])
                return view["ready"]
            wait(preview,"preview join")
            if data.get("allowMixed") is True:
                permit='.id-form label input[type="checkbox"]'
                if not self.b.panel("""const el=win.document.querySelector(args[0]);
                  return el?.closest("label")?.textContent.includes("Yggdrasil");""",permit):
                    raise RuntimeError("Expected explicit mixed-route permission")
                tap(self.b,permit)
                assert self.b.panel("return win.document.querySelector(args[0]).checked;",permit)
            tap(self.b,sel)
            self.wait("[data-link-state=waiting]")
            return True
        if op=="link_state":
            return self.b.panel("""return {state:win.document.querySelector('[data-link-state]')?.dataset.linkState,
              code:win.document.querySelector('[data-link-code]')?.textContent,joined:!!win.document.querySelector('[data-network-call]:not(:disabled)')};""")
        if op=="network_card":
            self.home()
            self.fast()
            self.contacts()
            self.click('button[data-identity-contact="'+data["contact"]+'"]')
            self.click("[data-network-invite]")
            self.wait("[data-network-sent]")
            return self.b.panel("return win.document.querySelector('[data-network-sent]').innerText;")
        if op=="pressure_cpu":
            # Только в одноразовом домашнем каталоге стенда, без повышения приоритета.
            import os as hostos
            assert Path.home()==Path("/tmp/home") and 1<=len(hostos.sched_getaffinity(0))<=4
            load="import os,time;os.nice(10);end=time.monotonic()+18\nwhile time.monotonic()<end: pass"
            tasks=[]
            try:
                for _ in hostos.sched_getaffinity(0):
                    tasks.append(subprocess.Popen([sys.executable,"-IBc",load],stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
                def pressure():
                    return self.b.panel("""
                      const [q]=await win.altNetRecords.batch('media-storage',Cu.cloneInto([{op:'queue',key:''}],content));
                      return q.resources?.flags.includes('cpu')?q.resources:null;
                    """)
                return wait(pressure,"реальная нагрузка CPU",22)
            finally:
                for task in tasks:
                    if task.poll() is None:task.terminate()
                    task.wait(timeout=4)
        if op=="network_meter":
            return self.b.panel("""
              const read=async q=>(await win.altNetRecords.batch('media-storage',Cu.cloneInto([q],content)))[0];
              const q=await read({op:'queue',key:''});
              const sample=await read({op:'traffic',key:'',value:{ticket:q.ticket}});
              return {call:sample.call,incoming:sample.incoming,outgoing:sample.outgoing,resources:sample.resources,budget:q.budget,
                scheduled:q.schedule?.enabled===true,muted:q.schedule?.sharingPaused===true,
                queueState:win.document.querySelector('[data-film-library] [data-queue-job]')?.dataset.queueState??null,
                volumes:q.items[0]?.present??0,paused:q.paused};
            """)
        if op=="network_control":
            self.home()
            self.fast()
            opener="[data-download-center]"
            box=".an-downloads[open] "
            tap(self.b,opener)
            self.wait(box+"[data-net-share]:enabled")
            def press(selector):
                # Клавиатурный ввод даёт настоящее пользовательское действие и
                # не зависит от высоты закреплённой шапки прокручиваемого окна.
                def focus():
                    return self.b.panel("""
                      const el=win.document.querySelector(args[0]);
                      if(!el||el.disabled||!el.getClientRects().length)return false;
                      el.scrollIntoView(Cu.cloneInto({block:'center',behavior:'instant'},content));
                      el.focus();
                      return win.document.activeElement===el;
                    """,box+selector)
                wait(focus,selector,20)
                subprocess.run(["xdotool","key","--clearmodifiers","space"],check=True,timeout=4)
            if data["action"]=="budget":
                assert data["mode"] in ("normal","auto","eco")
                mode="[data-eco-mode="+data["mode"]+"]"
                limit=int(data["limit"])
                press("[data-resource-mode] summary")
                self.wait(box+mode+":enabled")
                if not self.b.panel("return !!win.document.querySelector(args[0]);",box+mode+"[aria-pressed=true]"):
                    press(mode)
                    self.wait(box+mode+"[aria-pressed=true]:enabled")
                press("[data-resource-mode] summary")
                press(".nc-budget summary")
                self.wait(box+"[data-month-limit]")
                assert self.b.panel("""
                  const el=win.document.querySelector('.an-downloads[open] [data-month-limit]');
                  el.focus();
                  return win.document.activeElement===el;
                """)
                subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a",*str(limit)],check=True,timeout=4)
                press("[data-month-save]")
                self.wait(box+f'[data-month-budget="{limit}"]')
            elif data["action"]=="sharing":
                press("[data-net-tab=storage]")
                self.wait(box+"[data-network-storage=fast] [data-fast-contacts]")
                press("[data-net-share]")
                self.wait(box+"[data-net-share][aria-pressed="+str(data["paused"]).lower()+"]:enabled")
            else:
                press("[data-net-tab=hours]")
                self.wait(box+"[data-net-enabled]")
                if data["paused"]:
                    assert self.b.panel("return !win.document.querySelector('[data-net-enabled]').checked;")
                    press("[data-net-enabled]")
                    # Только послезавтра. В момент теста окно гарантированно закрыто.
                    keep=self.b.panel("return (new Date().getUTCDay()+1)%7;")
                    for i in range(7):
                        if i!=keep:press(f".nc-days button:nth-child({i+1})")
                else:
                    wait(lambda:self.b.panel("return !!win.document.querySelector('[data-net-enabled]')?.checked;"),"расписание пережило перезапуск",35)
                    press("[data-net-enabled]")
                press("[data-net-save]")
                self.wait(box+("[data-net-mode=outside]" if data["paused"] else "[data-net-mode=open]"))
            row=self.b.panel("""
              const d=win.document.querySelector(".an-downloads[open] [data-traffic-in]").dataset;
              return {incoming:Number(d.trafficIn),outgoing:Number(d.trafficOut)};
            """)
            press("[aria-label='Закрыть загрузки']")
            return row
        if op=="network_ui":
            return self.b.panel("""const d=win.document.querySelector('[data-network-offer]');
                return {sender:d?.dataset.networkOffer,issuer:d?.querySelector('code')?.textContent,
                        joined:!!win.document.querySelector('[data-network-joined]')};""")
        if op=="air_server":
            self.b.panel("win.location.hash='#section/servers/altdev/voice';return true;")
            self.wait("[data-air-choose]")
            picker='dialog[open][data-contact-air-phase="choose"]'
            if not self.visible(picker):
                self.click("[data-air-choose]")
            self.wait(picker)
            return True
        if op == "airclick":
            self.click(data["selector"])
            return True
        if op == "hd_limit":
            selector = 'select[aria-label="' + ("Передача до" if data["send"] else "Приём HD до") + '"]'
            self.wait(selector)
            return self.b.panel("""const el=win.document.querySelector(args[0]);
                el.value=args[1]; el.dispatchEvent(new win.Event('change', Cu.cloneInto({bubbles:true},content)));
                return el.value;""",selector,data["format"])
        if op == "hd_screen":
            if not data["start"]:
                tap(self.b, "button", "Остановить показ экрана")
                return True
            tap(self.b, "button", "Показать экран")
            def dialog():
                p = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "zenity"], capture_output=True)
                return p.stdout.splitlines()[-1].decode() if p.stdout.strip() else None
            # Нативное окно появляется после согласования по WAN (TCP + TLS + ответ).
            # Повторный физический клик допустим только если первый не включил показ.
            for attempt in range(2):
                deadline=time.monotonic()+42
                clicked=time.monotonic()
                window=None
                while time.monotonic()<deadline:
                    window=dialog()
                    if window:break
                    state=self.b.panel("""const d=win.document;
                      return {opening:[...d.querySelectorAll('button')].some(b=>b.innerText.trim()==='Остановить показ экрана'),
                        error:[...d.querySelectorAll('.air-track-stage ~ [role=alert]')].map(e=>e.textContent).join(' ')};""")
                    if state["error"]:raise RuntimeError("HD chooser: "+state["error"][:160])
                    if not state["opening"] and time.monotonic()-clicked>2:
                        if attempt==0:tap(self.b,"button","Показать экран")
                        break
                    time.sleep(.15)
                if window:break
            if not window:raise RuntimeError("X11 screen picker did not become visible")
            subprocess.run(["xdotool","windowfocus","--sync",window,"key","--clearmodifiers","End","Return"],check=True)
            return True
        if op == "hd_camera":
            tap(self.b, "button", "HD-камера" if data["start"] else "Выключить HD-камеру")
            return True
        if op == "hd_motion":
            return self.b.panel("""const d=win.document, box=d.createElement('div'), style=d.createElement('style');
              box.dataset.qaMotion='';style.textContent='@keyframes qaPan {to {background-position: 79px 49px}}';
              d.head.append(style);box.style.cssText='position:fixed;inset:5% 8% 50% 50%;z-index:2147483647;pointer-events:none;'+
              'background:repeating-conic-gradient(#84adff 0 25%,#ef4666 0 50%) 0 0/79px 49px;animation:qaPan .91s linear infinite';
              (d.querySelector('dialog[open]')??d.body).append(box);return true;""")
        if op == "hd_pattern":
            return self.b.panel("""let box=win.document.getElementById('qa-screen-color');
                if(!box){box=win.document.createElement('div');box.id='qa-screen-color';
                    box.style.cssText='position:fixed;inset:10% 12% 58% 60%;z-index:2147483647;pointer-events:none';
                    (win.document.querySelector("dialog[open]")??win.document.body).append(box);}
                box.style.backgroundColor=args[0];return true;""",data["color"])
        if op == "hd_changes":
            import os
            changes=sorted(Path(os.environ["ALTNET_AIR_DIAGNOSTICS"]).glob("trackQ.*"),key=lambda p:p.stat().st_mtime)
            return [p.name.split("-")[0] for p in changes[-30:]]
        if op == "hd_stages":
            return self.b.panel("""const room=(await win.altNetVoice.air("airPoll","{}")).room;
                return await win.altNetVoice.air("airTrackPoll",JSON.stringify({room,stageCounts:true}));""")
        if op == "hd_count_frames":
            # Считаем новые изображения на видимом холсте независимо от бюджета кодера.
            return self.b.panel("""const stage=win.document.querySelector('.air-track-stage');
                if(!stage)return false;
                const end=win.performance.now()+args[0]*1000;
                const tile=win.document.createElement('canvas');tile.width=32;tile.height=18;
                const ctx=tile.getContext('2d',{willReadFrequently:true});
                let previous=null,watched=null,lastDraws=null,count=0,tick=0;
                const round=String(Number(stage.dataset.qaRound||0)+1);
                stage.dataset.qaRound=stage.dataset.qaDrawing=round;
                stage.dataset.qaFrames=stage.dataset.qaDetailFrames=stage.dataset.qaDraws=stage.dataset.qaDistinct=stage.dataset.qaCoalesced='0';
                function fingerprint(canvas){
                    ctx.drawImage(canvas,0,0,32,18);
                    const pixels=ctx.getImageData(0,0,32,18).data;
                    let hash=0;for(let i=0;i<pixels.length;i+=4)
                        hash=(Math.imul(hash,31)+((pixels[i]>>4)<<8)+((pixels[i+1]>>4)<<4)+(pixels[i+2]>>4))>>>0;
                    return hash;
                }
                function watch(canvas){
                    if(canvas.dataset.qaObserving==='1')return;
                    const context=canvas.getContext('2d'),original=context.drawImage;
                    let epoch='',lastTick=null,lastHash=null;
                    context.drawImage=Cu.exportFunction(function(...params){
                        const result=Reflect.apply(original,context,params);
                        const active=stage.dataset.qaDrawing;
                        if(!active)return result;
                        if(active!==epoch){epoch=active;lastTick=null;lastHash=null;}
                        stage.dataset.qaDraws=String(Number(stage.dataset.qaDraws)+1);
                        const hash=fingerprint(canvas);
                        if(lastHash!==null && lastHash!==hash)
                            stage.dataset.qaDistinct=String(Number(stage.dataset.qaDistinct)+1);
                        const currentTick=stage.dataset.qaRefresh;
                        if(lastTick!==null && lastTick===currentTick)
                            stage.dataset.qaCoalesced=String(Number(stage.dataset.qaCoalesced)+1);
                        lastHash=hash;lastTick=currentTick;
                        return result;
                    },win);
                    canvas.dataset.qaObserving='1';
                }
                function scan(){
                    if(stage.dataset.qaDrawing!==round)return;
                    stage.dataset.qaRefresh=String(++tick);
                    const picture=stage.querySelector('canvas');
                    if(picture){
                        const draws=stage.dataset.qaDraws;
                        // На слабой машине чтение GPU каждую развёртку само отнимает
                        // время у декодера. Холст меняется только при новой отрисовке.
                        if(picture!==watched || lastDraws!==draws){
                            watch(picture);
                            const hash=fingerprint(picture);
                            if(previous!==null && previous!==hash){
                                stage.dataset.qaFrames=String(++count);
                                if(picture.height>=360)stage.dataset.qaDetailFrames=String(Number(stage.dataset.qaDetailFrames)+1);
                            }
                            previous=hash;watched=picture;lastDraws=draws;
                        }
                    }
                    if(stage.isConnected && win.performance.now()<end)win.requestAnimationFrame(scan);else delete stage.dataset.qaDrawing;
                }
                win.requestAnimationFrame(scan);return true;""",data["seconds"])
        if op == "hd_view":
            return self.b.panel("""const stage=win.document.querySelector('.air-track-stage');
                const c=stage?.querySelector('canvas'), state={visible:!win.document.hidden,
                  receive:win.document.querySelector('select[aria-label="Приём HD до"]')?.value,format:stage?.querySelector('figcaption')?.textContent,
                  painted:Number(stage?.dataset.qaFrames??0),detailFrames:Number(stage?.dataset.qaDetailFrames??0),drawn:Number(stage?.dataset.qaDraws??0),distinct:Number(stage?.dataset.qaDistinct??0),coalesced:Number(stage?.dataset.qaCoalesced??0),level:stage?.dataset.airLevel??null,hash:0,width:c?.width??0,height:c?.height??0,green:0,purple:0,
                  common:[...win.document.querySelectorAll('small[role=status]')].map(e=>e.textContent).join(' '),
                  error:[...win.document.querySelectorAll('dialog [role=alert]')].map(e=>e.textContent).join(' ')};
                if(c){const t=win.document.createElement('canvas');t.width=48;t.height=32;
                    const x=t.getContext('2d');x.drawImage(c,0,0,t.width,t.height);
                    const pixels=x.getImageData(0,0,t.width,t.height).data;
                    for(let i=0;i<pixels.length;i+=4){const r=pixels[i], g=pixels[i+1], b=pixels[i+2];
                        state.hash=(Math.imul(state.hash,31)+((r>>4)<<8)+((g>>4)<<4)+(b>>4))>>>0;
                        if(g>185 && r<70 && b<70)state.green++;
                        if(r>185 && b>185 && g<70)state.purple++;}}
                return state;""")
        if op == "air_health":
            return self.b.panel('const s=await win.altNetVoice.air("airPoll","{}"); return {phase:s.state?.phase,room:!!s.room,offer:!!s.invite,delivery:Object.values(s.delivery??{}),entry:s.links?.entryConnected??null};')
        if op == "air_test_tones":
            selector='.air-media-tools select:has(option[value="off"])'
            self.dismiss_tips()
            self.b.script(media["workspace"]["WINDOW"]+"w.focus();b.focus();")
            if not self.b.panel("""const el=win.document.querySelector(args[0]);
              if(!el || el.disabled)return false;
              el.scrollIntoView({block:"center"});el.focus();return win.document.activeElement===el;""",selector):
                raise RuntimeError("The microphone filter control is unavailable")
            subprocess.run(["xdotool","key","--clearmodifiers","--delay","120","End","Home"],check=True)
            for _ in range(18):
                if self.b.panel("""return win.document.querySelector(args[0])?.value==="off" &&
                  JSON.parse(win.localStorage.getItem("altnet.rtc.audio.v1.fast")||"{}").preset==="off";""",selector):
                    return True
                time.sleep(.1)
            raise RuntimeError("The synthetic tone test requires the unfiltered microphone")
        if op == "air_room":
            room=self.b.panel('return (await win.altNetVoice.air("airPoll","{}")).room;')
            if not isinstance(room,str) or not re.fullmatch(r"[0-9a-f]{64}",room):
                raise RuntimeError("Нет действующей комнаты Эфира")
            return room
        if op == "airview":
            return self.b.panel("""const d=win.document.querySelector('dialog[data-air-contacts]'); return {
              phase:d?.dataset.contactAirPhase??"closed",text:d?.innerText??"",selected:[...d?.querySelectorAll('input[data-air-contact]:checked')??[]].map(e=>e.dataset.airContact),
              people:[...d?.querySelectorAll('[data-person]')??[]].map(e=>({name:e.querySelector('b').textContent,speaking:e.dataset.speaking==='true'}))};""")
        if op == "persona":
            self.home()
            profile = data["profile"]
            if profile not in ("anon", "fast"):
                raise ValueError("Unknown profile")
            button = f'button[data-identity-mode="{profile}"]'
            self.click(button)
            self.wait(button + '[aria-pressed="true"]')
            devices = [d["id"] for d in self.devices() if d["own"] and not d["revoked"]]
            fingerprint = self.value("fingerprint")
            if len(devices) != 1 or not all(re.fullmatch(r"[a-f0-9]{64}", s) for s in [*devices, fingerprint]):
                raise RuntimeError("Expected one active local device and a full fingerprint")
            return {"profile":profile,"fingerprint":fingerprint,"device":devices[0],
                    "name":self.b.panel("return win.document.querySelector('[data-profile-card=self] .pc-name h2').textContent;"),
                    "pid":self.b.script("return Services.appinfo.processID;")}
        if op == "reject_password":
            self.wait('[data-identity-state="locked"]')
            self.field("password", data["password"])
            self.action("unlock")
            self.wait('[data-identity-state="locked"] [role="alert"]')
            return True
        if op == "register":
            self.home()
            self.open("register")
            for k in ("name","callsign","fastName","fastCallsign","deviceName","password"):
                self.field(k,data[k])
            self.field("confirmPassword",data["password"])
            self.action("register")
            self.wait(".id-backup")
            assert self.value("backup").count(".") == 4
            self.click(".id-backup summary")
            assert self.value("recoveryCode").startswith("ALT-R1-")
            self.click(".id-backup input[type=checkbox]")
            self.action("backup-done")
            self.fast()
            return self.value("fingerprint")
        if op == "lock_account":
            self.home()
            self.action("lock")
            self.wait('[data-identity-state="locked"]')
            return True
        if op == "is_locked":
            return self.b.panel("""return !!win.document.querySelector('[data-identity-state="locked"]');""")
        if op == "unlock":
            self.home()
            self.wait('[data-identity-state="locked"]')
            self.field("password",data["password"])
            self.action("unlock")
            wait(lambda:self.b.panel("return !!win.document.querySelector('[data-identity-state=unlocked]');"),
                 "учётная запись открыта",120)
            self.fast()
            return self.value("fingerprint")
        if op == "export":
            self.contacts()
            self.open("invite")
            self.action("invite")
            token = self.value("invite")
            self.contacts()
            return token
        if op == "trust":
            self.contacts()
            self.open("receive")
            self.field("card", data["token"])
            self.action("preview")
            self.wait(".id-preview")
            # A value taken from a different person's independent identity screen must fail.
            self.field("expectedFingerprint",data["wrong"])
            self.action("trust")
            self.wait(".id-preview [role=alert]")
            self.field("expectedFingerprint",data["expected"])
            self.action("trust")
            self.wait('[data-identity-open="invite"]')
            return self.visible('button[data-identity-contact="'+data["expected"]+'"]')
        if op == "open_contact":
            self.contacts()
            self.click('button[data-identity-contact="'+data["id"]+'"]')
            self.wait('[data-contact-phase]')
            return True
        if op == "call":
            self.click('[data-contact-call="'+data["button"]+'"]')
            return True
        if op == "state":
            return self.b.panel("""const panel=win.document.querySelector('[data-contact-phase]');return {
              phase:panel?.dataset.contactPhase, text:panel?.innerText, people:[...(panel?.querySelectorAll('[data-person]')||[])].map(e=>({
              id:e.dataset.person, name:e.querySelector('b')?.textContent, speaking:e.dataset.speaking==="true",muted:e.dataset.muted==="true"}))};""")
        if op == "devices":
            return self.devices()
        if op == "enroll_request":
            self.home()
            self.open("enroll")
            self.field("deviceName",data["deviceName"])
            self.field("password",data["password"])
            self.field("confirmPassword",data["password"])
            self.action("enroll-create")
            self.click("summary","Показать секретный код")
            if data.get("qr"):
                return {"code":self.value("pairingCode"),"images":self.pairing_images("request")}
            return {"request":self.value("request"), "code":self.value("pairingCode")}
        if op == "approve":
            self.b.panel("const el=win.document.querySelector('.id-device-sync'); if(el)el.open=false; return true;")
            self.click("summary","Подтвердить новое устройство")
            if "images" in data:self.read_pairing_images("request",data["images"])
            else:self.field("request",data["request"])
            if "images" in data or data["request"].startswith("alt-enroll-v2."):
                self.field("secretCode",data["code"])
            self.action("enroll-preview")
            if "images" in data or data["request"].startswith("alt-enroll-v2."):
                self.click("form:has([data-identity-action=enroll-approve]) input[type=checkbox]")
            else:self.field("pairingCode",data["code"])
            self.action("enroll-approve")
            if "images" in data:return self.pairing_images("response")
            return self.value("response")
        if op == "finish":
            self.click("button","У меня есть ответ")
            if "images" in data:self.read_pairing_images("response",data["images"])
            else:self.field("response",data["response"])
            self.field("expectedFastFingerprint",data["fingerprint"])
            self.field("password",data["password"])
            self.action("enroll-finish")
            self.fast()
            return {"fingerprint":self.value("fingerprint"),"devices":self.devices()}
        if op == "revoke":
            key = data["id"]
            assert re.fullmatch("[a-f0-9]{64}",key)
            self.click('[data-identity-device="'+key+'"] button')
            if data.get("both"):
                self.click("form:has([data-identity-action=revoke-pair]) input[type=checkbox]")
                tap(self.b,"[data-identity-action=revoke-pair]")
            else:self.action("revoke")
            wait(lambda:any(d["id"]==key and d["revoked"] for d in self.devices()),"отозванное устройство")
            return self.devices()
        if op == "peer_devices":
            self.contacts()
            self.click('button[data-identity-contact="'+data["id"]+'"]')
            return self.b.panel("""return [...win.document.querySelectorAll('section[data-identity-contact] .id-devices > div')].map(e=>e.innerText);""")
        if op == "refuse_stale":
            self.contacts()
            self.open("receive")
            self.field("card",data["token"])
            self.action("preview")
            self.field("expectedFingerprint",data["expected"])
            self.action("trust")
            self.wait(".id-preview [role=alert]")
            return self.b.panel("return win.document.querySelector('.id-preview [role=alert]').textContent;")
        raise ValueError("Unknown panel command")


def serve(args, root, stack):
    import os
    diag = root/"active-media"
    diag.mkdir(mode=0o700,exist_ok=True)
    os.environ["ALTNET_AIR_DIAGNOSTICS"] = str(diag)
    profile = ExitStack()
    stack.callback(profile.close)
    def start():
        return Panel(profile.enter_context(native["session"](root,executable=args.browser,headless=False,require_tor_status=False)))
    ui = start()
    ui.home()
    if args.device_qa:
        # Select the actual transport before opening an account. A simulated
        # DOM click is deliberately rejected by the native security panel.
        ui.wait('[data-identity-state="absent"]')
        click=runpy.run_path(str(Path(__file__).with_name("ubuntu-password-driver.py")))["click"]
        click(ui.b,".an-profile-options button:last-child")
        wait(lambda:ui.b.panel("return !!win.document.querySelector('[data-identity-profile=fast][data-identity-state=absent]') && !win.document.querySelector('[inert]');"),"выбран быстрый профиль",35)
        ui.dismiss_tips()
    av_probe = None
    recorder, player, recovery = None, None, None
    print(json.dumps({"ready":args.name}),flush=True)
    for line in sys.stdin:
        cmd = json.loads(line)
        op = cmd.pop("op")
        try:
            if op=="offline":
                profile.close()
                ui=None
                result=True
            elif op=="use_installed_browser":
                assert ui is None
                args.browser="/opt/altnet-browser/altnet-browser"
                result=True
            elif op=="online":
                assert ui is None
                ui=start()
                ui.home()
                ui.wait('[data-identity-state="locked"]')
                result=True
            elif op in ("expire_qa_certificate","qa_certificate"):
                import hashlib
                import os
                import ssl
                import tempfile
                cert,=root.rglob("air-devices/*/tls/cert")
                assert cert.resolve().is_relative_to(root.resolve()) and cert.is_file() and not cert.is_symlink()
                if op=="expire_qa_certificate":
                    with tempfile.TemporaryDirectory(dir=cert.parent) as tmp:
                        short=Path(tmp)/"cert"
                        subprocess.run(["openssl","req","-x509","-key",str(cert.with_name("key")),"-days","1",
                                        "-subj","/CN=AltNet Air QA","-out",str(short)],capture_output=True,check=True)
                        os.replace(short,cert)
                result={"hash":hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest(),
                        "validWeek":subprocess.run(["openssl","x509","-in",str(cert),"-noout","-checkend","604800"],capture_output=True).returncode==0}
            elif op=="account_revision":
                result=ui.b.panel("""const changes=Cu.cloneInto([{op:"read",key:"current"}],content);
                    const [row]=await win.altNetRecords.batch("altnet-account-v1",changes);return row.revision;""")
            elif op=="catalog_version":
                import sqlite3
                result=0
                for dbfile in root.rglob("fast-mail.sqlite"):
                    with sqlite3.connect("file:"+str(dbfile)+"?mode=ro",uri=True) as db:
                        if db.execute("SELECT 1 FROM sqlite_master WHERE name='directory_catalog'").fetchone():
                            result=max(result,db.execute("SELECT coalesce(max(rev),0) FROM directory_catalog").fetchone()[0])
            elif op=="network_storage":
                import sqlite3
                pins=[]
                memberships=0
                for dbfile in root.rglob("fast-mail.sqlite"):
                    with sqlite3.connect("file:"+str(dbfile)+"?mode=ro",uri=True) as db:
                        if db.execute("SELECT 1 FROM sqlite_master WHERE name='directory_catalog'").fetchone():
                            pins.extend([v[0].lower() for v in db.execute("SELECT hex(issuer) FROM directory_catalog")])
                        memberships+=db.execute("SELECT count(*) FROM mail WHERE slot='network-member'").fetchone()[0]
                result={"issuers":pins,"localMemberships":memberships,"adminConfiguration":Path("/etc/altnet-browser/meeting-network.json").exists()}
            elif op=="meeting_count":
                import sqlite3
                result=0
                for path in root.rglob("fast-mail.sqlite"):
                    with sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True) as db:
                        result+=db.execute("SELECT count(*) FROM (SELECT slot FROM meeting WHERE expires>? GROUP BY slot HAVING count(DISTINCT owner)>=2)",
                                           (int(cmd["after"]),)).fetchone()[0]
            elif op=="mail_counts":
                import sqlite3
                counts={}
                for path in root.parent.rglob("fast-mail.sqlite"):
                    with sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True) as db:
                        for slot,cnt in db.execute("SELECT slot,count(*) FROM mail GROUP BY slot"):
                            if slot in ("out","in","seen","relay"):counts[slot]=counts.get(slot,0)+cnt
                result=counts
            elif op == "restart":
                profile.close()
                ui=start()
                ui.home()
                ui.wait('[data-identity-state="locked"]')
                result=True
            elif op == "recovery_audio_start":
                assert recovery is None
                recovery = media["RecoveryAudio"](stack, args.name)
                result = True
            elif op == "air_recovery_events":
                # Only owner-created event names and their clocks. No socket IDs or addresses.
                now_mono,now_epoch=time.monotonic(),time.time()
                events={}
                for path in diag.iterdir():
                    name,_,stamp=path.name.partition("-")
                    if name in ("meshEcho","freshDial","reverseMedia","parkedMedia","forwardMedia","peerWake","reverseDial","mediaTcp","mediaTls","roomVerified","firstDecoded","guardWake","peerRedial","awaitingMedia","mediaReady","earlyMedia","dualReadyAtLoss","pinnedWake") and stamp.isdecimal():
                        events.setdefault(name,[]).append(round(now_epoch-(now_mono-int(stamp)/1e9),3))
                result={name:sorted(times) for name,times in events.items()}
            elif op == "recovery_heard":
                result = recovery.heard
            elif op == "recovery_steady":
                result = recovery.steady
            elif op == "recovery_peer_heard":
                result = recovery.peer_heard
            elif op == "recovery_audio_stop":
                recovery.close()
                result = {"longestToneGapSeconds":round(.04 * recovery.longest_quiet_frames, 2)}
                recovery = None
            elif op.startswith("av_"):
                if av_probe is None:
                    probe = runpy.run_path(str(Path(__file__).with_name("external-air-av-probe.py")))["Probe"]
                    av_probe = probe(args.name,root,stack,ui,media)
                result = av_probe.do(op,cmd)
            elif op == "record":
                with (root/"received.raw").open("wb") as out:
                    recorder=media["child"](stack,["parec","--device=speakers.monitor","--raw","--rate=16000","--channels=1","--format=s16le"],stdout=out)
                result=True
            elif op in ("play","play_room","play_duplex"):
                rate, data=media["wave_data"](args.name)
                source=root/"stimulus.raw"
                if op in ("play_room","play_duplex"):
                    hz={"node1":440,"node2":880,"node3":1220}[args.name]
                    speech=array.array("h",data)[rate+rate//9:]
                    data=array.array("h",(int(v*.55+3500*math.sin(2*math.pi*hz*i/rate)) for i,v in enumerate(speech))).tobytes()
                source.write_bytes(data*(32 if op=="play_duplex" else 8))
                player=media["child"](stack,["pacat","--device=mic","--raw","--rate="+str(rate),"--channels=1","--format=s16le",str(source)])
                result=True
            elif op == "stop":
                if player and player.poll() is None:
                    player.terminate(); player.wait(3)
                result=True
            elif op == "marker":
                hz = cmd["hz"]
                assert hz in (440,880)
                raw = root/"received.raw"
                result = media["probe"](raw,hz,tail=True) if raw.stat().st_size >= 32000 else 0
            elif op == "measure":
                recorder.terminate(); recorder.wait(3)
                raw=root/"received.raw"
                result={"Hz440":media["probe"](raw,440),"Hz880":media["probe"](raw,880),"Hz1220":media["probe"](raw,1220),"samples":raw.stat().st_size//2}
            elif op == "route":
                route=json.loads(Path("/etc/altnet-browser/voice.json").read_text())
                ips=subprocess.check_output(["ip","-6","route","get",route["peer"]],text=True)
                sockets=subprocess.check_output(["ss","-6Htnp","state","established",f"( sport = :{route['port']} or dport = :{route['port']} )"],text=True)
                assert any('['+route["peer"]+']' in r and '['+route["source"]+']' in r and '"python3"' in r for r in sockets.splitlines())
                assert " dev "+route["interface"]+" " in ips
                result={"interface":route["interface"],"port":route["port"]}
            elif op in ("air_routes","air_media_inodes"):
                def counters():
                    lines=subprocess.check_output(["ss","-6Htinpe","state","established"],text=True).splitlines()
                    sockets={}
                    for line, info in zip(lines,lines[1:]):
                        addrs=re.findall(r"\[([0-9a-f:]+)(?:%[\w.-]+)?\](?:%[\w.-]+)?:(\d+)",line)
                        if len(addrs)!=2 or '"python3"' not in line:continue
                        if "peer" in cmd and (addrs[1][0]!=cmd["peer"] or
                                not any(port=="17911" for _,port in addrs)):
                            continue
                        ports=[p for _,p in addrs if 17911<=int(p)<17939]
                        if len(ports)!=1:continue
                        inode=re.search(r"ino:(\d+)",line).group(1)
                        count=re.search(r"\bbytes_received:(\d+)",info)
                        sockets[inode]=(ports[0],addrs[0][0],addrs[1][0],int(count[1]) if count else 0)
                    return sockets
                if op=="air_media_inodes":
                    result=[k for k,v in counters().items() if v[0]=="17911"]
                else:
                    links={}
                    # Сверить выбранный приложением сокет с живым TCP в ядре и TUN.
                    # Для предыдущих сборок доступно измерение потока по счётчикам.
                    active_ids={p.name for p in diag.iterdir() if p.name.isdecimal()}
                    for inode,(port,local,peer,_) in counters().items():
                        if inode in active_ids:
                            assert port not in links
                            route=json.loads(subprocess.check_output(["ip","-j","-6","route","get",peer,"from",local]))
                            assert Path("/sys/class/net",route[0]["dev"],"tun_flags").exists()
                            links[port]={"inode":inode,"interface":route[0]["dev"]}
                    previous=counters()
                    streak=0
                    last_ids=None
                    for _ in range(0 if links else 24):
                        time.sleep(.5)
                        current=counters()
                        live={}
                        for inode,(port,local,peer,count) in current.items():
                            # A TLS standby can acknowledge a control byte in a
                            # 20+ byte record. The media stream carries continuous
                            # framed Opus or silence while these endpoints are joined.
                            if inode in previous and count>=previous[inode][3]+180:
                                live.setdefault(port,[]).append((inode,local,peer))
                        if live and set(live)=={v[0] for v in current.values()} and all(len(v)==1 for v in live.values()):
                            ids={k:v[0][0] for k,v in live.items()}
                            streak=streak+1 if ids==last_ids else 1
                            last_ids=ids
                            if streak<2:
                                previous=current
                                continue
                            for port,[(inode,local,peer)] in live.items():
                                route=json.loads(subprocess.check_output(["ip","-j","-6","route","get",peer,"from",local]))
                                assert Path("/sys/class/net",route[0]["dev"],"tun_flags").exists()
                                links[port]={"inode":inode,"interface":route[0]["dev"]}
                            break
                        streak=0
                        previous=current
                    if not links:
                        raise RuntimeError("Не найден единственный активный голосовой поток на порт.")
                    result=links
            elif op == "air_signal_listening":
                listeners=subprocess.check_output(["ss","-6Hlnpt","sport","=",":17910"],text=True)
                result=any(re.search(r"\[2[0-9a-f]{2}:[0-9a-f:]+(?:%[\w.-]+)?\](?:%[\w.-]+)?:17910",row)
                           and any(f"pid={pid}," in row for pid in cmd["workers"]) for row in listeners.splitlines())
            elif op == "air_workers":
                import os
                tag=b"PULSE_SERVER="+os.environ["PULSE_SERVER"].encode()
                result=[]
                for entry in Path("/proc").glob("[0-9]*"):
                    try:
                        if (entry/"comm").read_text().strip()!="python3":continue
                        argv=(entry/"cmdline").read_bytes().split(bytes([0]))
                        if b"--contact-air" in argv and tag in (entry/"environ").read_bytes().split(bytes([0])):
                            result.append(int(entry.name))
                    except OSError:
                        continue
            elif op == "has_capture":
                sources = subprocess.check_output(["pactl","list","short","sources"],text=True).splitlines()
                mic, = [row.split()[0] for row in sources if row.split()[1] == "mic.monitor"]
                outputs = subprocess.check_output(["pactl","list","short","source-outputs"],text=True).splitlines()
                result = any(row.split()[1] == mic for row in outputs)
            elif op == "air_test_result" and args.device_qa:
                # The device fixture has a private tmpfs, display and sound server.
                import base64
                assert root==Path("/tmp/user/profile") and Path.home()==Path("/tmp/home")
                assert cmd["name"] in ("received.raw","air.png")
                f=root/cmd["name"]
                assert f.is_file() and not f.is_symlink() and f.stat().st_size<4*1024**2
                result=base64.b64encode(f.read_bytes()).decode()
            elif op == "air_screen":
                media["screen"](ui.b,root/"air.png")
                result=True
            elif op == "screen":
                ui.b.panel("""const stage=win.document.querySelector('[data-contact-phase=connected] .air-stage');
                  if(!stage) throw Error('No active contact call'); stage.scrollIntoView({block:'center',behavior:'instant'});return true;""")
                media["screen"](ui.b,root/"contact.png")
                result=True
            elif op == "exit":
                print('{"ok":true}',flush=True)
                return
            else:
                result=ui.handle(op,cmd)
            print(json.dumps({"ok":result},ensure_ascii=True),flush=True)
        except Exception as exc:
            # Never dump an envelope, pairing material or form values on errors.
            safe=ui.b.panel("""return {
              route:win.location.hash.slice(0,48), state:win.document.querySelector('[data-identity-state]')?.dataset.identityState,
              errors:[...win.document.querySelectorAll('[role=alert],[data-contact-phase] [role=status]')].map(e=>e.textContent.slice(0,150)),
              forms:[...win.document.querySelectorAll('form [data-identity-action]')].map(el=>[el.dataset.identityAction,el.disabled]),
              available:[...win.document.querySelectorAll('[data-identity-open]')].map(el=>el.dataset.identityOpen)
            };""")
            debug=[]
            log=root/"firefox.log"
            if log.exists():
                for line in log.read_text(encoding="utf-8",errors="replace").splitlines():
                    match=re.search(r"ALTNET_QA_REP [a-z0-9_=, -]{1,200}",line)
                    if match:debug.append(match.group(0))
            print(json.dumps({"error":str(exc)[:400]+" "+str(safe)[:400]+" "+str(debug[-12:])},ensure_ascii=True),flush=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("name",choices=("node1","node2","node3"))
    p.add_argument("root",type=Path)
    p.add_argument("--browser",required=True)
    p.add_argument("--contact-air",action="store_true")
    p.add_argument("--device-qa",action="store_true")
    p.add_argument("--showcase-site",action="store_true")
    p.add_argument("--private-publisher",action="store_true")
    p.add_argument("--meeting-directory",action="store_true")
    p.add_argument("--meeting-network",action="store_true")
    args=p.parse_args()
    args.root.mkdir(mode=0o700,exist_ok=False)
    with ExitStack() as stack:
        if args.contact_air:
            expected={"meeting-network.json"} if args.meeting_network else {"meeting.json"} if args.meeting_directory else set()
            if args.private_publisher:
                assert args.device_qa and args.name=="node1" and not expected
                expected={"publisher.onion"}
            if args.showcase_site:
                assert args.device_qa and args.name=="node2" and not expected
                assert json.loads(Path("/etc/altnet-browser/mesh.json").read_bytes())["port"]==17938
                expected={"mesh.json"}
            assert {v.name for v in Path("/etc/altnet-browser").iterdir()} == expected
        if args.name != "node3" or args.contact_air:
            stack.enter_context(media["sound"](args.root))
        media["child"](stack, ["openbox"], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        serve(args,args.root,stack)

