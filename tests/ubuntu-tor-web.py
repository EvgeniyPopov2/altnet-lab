"""Нативный клиент в изолированной сети. Единственный доступ наружу — локальный SOCKS Tor."""
import json, runpy, subprocess, sys, tempfile, time
from pathlib import Path
here=Path(__file__).parent
app=runpy.run_path(str(here/'ubuntu-workspace.py'))
click=runpy.run_path(str(here/'ubuntu-password-driver.py'))["click"]
window=app["WINDOW"]
wait=app["wait"]

def test(browser,relay):
    def chrome(js,*args):
        return browser.script(window+"const g=w.gBrowser,t=g.selectedBrowser,card=w.document.getElementById('altnet-tor-reader');"+js,*args)
    def state():
        return browser.panel("return (await win.altNetRecords.batch('tor-sites',Cu.cloneInto([{op:'read',key:'state'}],content)))[0];")
    def tap(sel):
        wait(lambda:browser.panel("const el=win.document.querySelector(args[0]);if(el){el.click();return true;}return false;",sel),sel,12)
    def web(address='https://example.org/?altnet=public'):
        assert browser.panel("""const input=win.document.querySelector('input[aria-label="Адрес сайта"]');
           Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(input,args[0]);
           input.dispatchEvent(new content.Event('input',Cu.cloneInto({bubbles:true},content)));return true;""",address)
        browser.panel("win.document.querySelector('form.browser-address').requestSubmit();return true;")
        wait(lambda:browser.panel("return !!win.document.querySelector('[data-tor-open]')"),"подтверждение",8)
        click(browser,"[data-tor-open]")
    def diagnostic():
        print('diagnostic',chrome("""return [g.tabs.length,t.contentTitle?.slice(0,40),t.browsingContext.currentWindowGlobal?.documentURI.spec.split(':')[0],card?.textContent?.slice(0,140),card?.style.display,
        Services.focus.activeWindow===w,ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs").PrivateBrowsingUtils.isWindowPrivate(w),
        Services.prefs.getBoolPref("network.proxy.failover_direct",false),Services.prefs.getStringPref("network.proxy.no_proxies_on","")];"""),
              browser.panel("return win.document.querySelector('.tw-settings [role=alert],.tw-visit [role=alert]')?.innerText;"),flush=True)
    tap("[data-platform-browser]")
    wait(lambda:browser.panel("return !!win.document.querySelector('.bd-grid')"),"начало",22)
    try:
        assert browser.panel("""try{await win.altNetRecords.batch('tor-sites',Cu.cloneInto([{op:'start',key:'https://example.org/'}],content));return false;}catch{return true;}""")
        def recoverable():
            return chrome("return ChromeUtils.importESModule('resource:///modules/sessionstore/SessionStore.sys.mjs').SessionStore.getClosedTabCountForWindow(w);")
        baseline=recoverable()
        first=state()
        assert not first["remember"] and first["language"]=="off" and not first["log"]
        tap('[aria-label="Меню браузера"]')
        tap('.browser-menu[open] .bd-tab-menu + button')
        wait(lambda:browser.panel("return !!win.document.querySelector('.tw-settings input[type=checkbox]')"),"настройки",12)
        click(browser,'.tw-settings input[type=checkbox]')
        wait(lambda:state()["remember"],"журнал",8)
        click(browser,'.tw-settings select')
        subprocess.run(["xdotool","key","Down","Return"],check=True,timeout=4)
        wait(lambda:state()["language"]=="ru","перевод",10)
        tap('[aria-label="Закрыть настройки"]')
        print('settings ok',flush=True)
        web()
        wait(lambda:state()["count"]==1,"вкладка",10)
        wait(lambda:chrome("return t.contentTitle==='Example Domain'"),"HTTPS через Tor",50)
        print('https ok',flush=True)
        wait(lambda:chrome('return /[а-яё]{4,}/i.test(card?.lastElementChild?.textContent||"")&&!/Переводим|доступ|Ошибка|недост|Не удалось|не найдено/.test(card?.lastElementChild?.textContent||"")'),"перевод текста",30)
        text=chrome("return card.lastElementChild.textContent;")
        assert "домен" in text.lower(),text[:100]
        assert chrome("""const mm=t.messageManager;
          return new Promise(resolve=>{
            mm.addMessageListener('altnet-test-isolation',function finish(m){
              mm.removeMessageListener('altnet-test-isolation',finish);resolve(m.data.good);
            });
            const check="sendAsyncMessage('altnet-test-isolation',{good:!content.wrappedJSObject.altNetRecords&&!content.wrappedJSObject.altNetSecurity&&!content.document.getElementById('altnet-tor-reader')&&content.document.body.innerText.includes('This domain')})";
            mm.loadFrameScript('data:application/javascript;charset=utf-8,'+encodeURIComponent(check),false);
          })""")
        row=state()["log"]
        assert len(row)==1 and set(row[0])=={"host","at"} and row[0]["host"]=="example.org"
        assert chrome("return !t.browsingContext.currentWindowGlobal.documentPrincipal.isSystemPrincipal&&!!card.getClientRects().length;")
        import base64
        def snapshot(name):
            (here/(name+".png")).write_bytes(base64.b64decode(browser.client.call("WebDriver:TakeScreenshot", {})["value"]))
        def press(name):
            xy=chrome("""const el=[...card.querySelectorAll("button")].find(x=>x.textContent===arguments[0]);
              if(!el)return null;
              el.scrollIntoView({block:'nearest'});
              const r=el.getBoundingClientRect();
              return [Math.round((w.mozInnerScreenX+r.x+r.width/2)*w.devicePixelRatio),Math.round((w.mozInnerScreenY+r.y+r.height/2)*w.devicePixelRatio)];""",name)
            assert xy and 0<xy[0]<1440 and 0<xy[1]<1000, name
            subprocess.run(["xdotool","mousemove",*map(str,xy),"click","1"],check=True,timeout=4)
            time.sleep(.25)
        snapshot("reader")
        press('Права')
        snapshot("permissions")
        assert chrome("return card.textContent.includes('Камера')&&card.textContent.includes('Геопозиция')")
        def effective():
            return chrome("return ['camera','microphone','geo','desktop-notification'].map(k=>Services.perms.testPermissionFromPrincipal(t.contentPrincipal,k))")
        old=effective()
        count=chrome("return [...card.querySelectorAll('button')].filter(e=>e.textContent==='Запретить').length")
        print('permissions',old,count,flush=True)
        assert count==4
        for _ in range(count):
            press("Запретить")
        blocked=effective()
        assert blocked.count(2)>=old.count(2)+count,blocked
        for _ in range(count):
            press("Снять запрет AltNet")
        assert effective()==old
        press("Не переводить автоматически")
        assert state()["rules"]==[["example.org","skip"]]
        press("Разрешить автоперевод")
        assert not state()["rules"]
        press("Оригинал")
        assert chrome("return !card.lastElementChild.textContent&&t.contentTitle==='Example Domain'")
        print("original ok",flush=True)
        chrome("w.document.getElementById('altnet-workspace-toggle').doCommand();")
        tap('[aria-label="Меню браузера"]')
        tap('.browser-menu[open] .bd-tab-menu + button')
        wait(lambda:browser.panel("return !!win.document.querySelector('[aria-label=\"Удалить example.org\"]')"),"история",12)
        click(browser,'[aria-label="Удалить example.org"]')
        wait(lambda:not state()["log"],"очистка",8)
        assert browser.panel("""const d=win.document,input=d.querySelector('.tw-settings form input');
           Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,'value').set.call(input,'example.org');
           input.dispatchEvent(new content.Event('input',Cu.cloneInto({bubbles:true},content)));
           const select=d.querySelector('.tw-settings form select');
           select.value='block';select.dispatchEvent(new content.Event('change',Cu.cloneInto({bubbles:true},content)));return true;""")
        click(browser,'.tw-settings form button')
        wait(lambda:state()["rules"]==[["example.org","block"]],"домен",12)
        tap('[aria-label="Закрыть настройки"]')
        web()
        wait(lambda:browser.panel("return !!win.document.querySelector('.tw-visit [role=alert]')"),"отказ заблокированному домену",8)
        assert state()["count"]==1
        relay.terminate()
        relay.wait(timeout=4)
        print("offline",flush=True)
        web("https://www.iana.org/")
        wait(lambda:state()["count"]==2,"повторное открытие",15)
        wait(lambda:chrome("return t.browsingContext.currentWindowGlobal.documentURI.spec.startsWith('about:neterror')"),"закрытый маршрут",45)
        assert not state()["log"]
        chrome("g.removeTab(g.selectedTab,{animate:false});")
        wait(lambda:state()["count"]==1,"закрытие вручную",10)
        time.sleep(.5)
        assert baseline==recoverable(),"Адрес остался в списке недавно закрытых"
        assert browser.panel("await win.altNetSecurity.lock();return true;")
        wait(lambda:chrome("return !card&&g.tabs.length===1;"),"блокировка",12)
        time.sleep(.5)
        assert baseline==recoverable(),"Вкладка восстанавливается после блокировки"
        assert not state()["remember"] and not state()["log"] and not state()["rules"] and state()["language"]=="off"
        return {"isolated":True,"https":True,"tor":True,"translated":True,"domainOnly":True,"noGestureDenied":True,
                "permissions":count,"domainBlocked":True,"noRestore":True,"original":True,"rules":True,"clearHistory":True,"noFallback":True,"lock":True}
    except Exception:
        diagnostic()
        raise

assert len(Path('/proc/net/route').read_text().splitlines())==1
assert not any(row.split()[-1]!='lo' for row in Path('/proc/net/ipv6_route').read_text().splitlines())
with tempfile.TemporaryDirectory() as home:
    relay=subprocess.Popen([sys.executable,'-IB',str(here/'only-tor.py'),'inside'])
    try:
        with app['session'](Path(home),headless=False,require_tor_status=False) as browser:
            result=test(browser,relay)
    finally:
        relay.terminate()
        relay.wait(timeout=4)
    print("BROWSER_PASS",json.dumps(result))
