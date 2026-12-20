"""Только под Xvfb в изолированном профиле. Проверка черновика после перезапуска Gecko."""
import json, os, runpy, sys, tempfile, time, subprocess, secrets
from pathlib import Path

workspace=runpy.run_path(str(Path(__file__).with_name("ubuntu-workspace.py")))
wait=workspace["wait"]
driver=runpy.run_path(str(Path(__file__).with_name("ubuntu-password-driver.py")))
click=driver["click"]
external=sys.argv[3:]==["--external"]
snapshots=sys.argv[3:]==["--network","--snapshots"]
growth=snapshots or sys.argv[3:]==["--network","--growth"]
network=growth or sys.argv[3:]==["--network"]
target="aurora@mail.alt" if network else "evgeniy@mail.alt"
if external:
    exercise=runpy.run_path(str(Path(__file__).with_name("ubuntu-external-mail-guest.py")))["exercise"]
    driver["external_config"]=json.loads(sys.stdin.readline())
phase="startup"
checks={}
try:
    base=Path(sys.argv[1]).resolve(strict=True)
    assert __debug__ and base.stat().st_uid==os.getuid() and not base.stat().st_mode&0o077
    assert Path(os.environ["HOME"]).resolve()==base and Path.cwd()==base
    assert base.parent==Path("/dev/shm") and base.name.startswith("altnet-gecko-profile.")
    with tempfile.TemporaryDirectory(dir=base) as folder:
        os.environ['HOME']=folder
        for restart in (False,True):
            with workspace["session"](Path(folder),executable=sys.argv[2],headless=False,require_tor_status=False) as browser:
                phase="ready" if not restart else "reopen"
                wait(lambda:browser.panel("return !!win.document.querySelector('.altnet-header-actions')"),phase,25)

                marker="Northstar"
                def page(name):
                    browser.panel("win.location.hash='#section/'+args[0];return true;",name)
                def see(selector):
                    wait(lambda:browser.panel("return !!win.document.querySelector(args[0]);",selector),phase,40)
                if restart and external:
                    phase="external-restart"
                    exercise(driver,browser,page,see,wait,password,restart,checks)
                    continue
                if restart:
                    phase="lock-after-restart"
                    page("mail")
                    wait(lambda:"разблокируйте профиль AltNet" in browser.panel("return win.document.body.innerText"),phase,25)
                    checks["locked"]=True
                    page("profile")
                    phase="unlock"
                    see("[data-identity-action=unlock]")
                    browser.panel("""
                        const el=win.document.querySelector('[data-identity-field=password]');
                        win.Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype,'value').set.call(el,args[0]);
                        el.dispatchEvent(new win.Event('input',{bubbles:true}));return true;
                    """,password)
                    click(browser,"[data-identity-action=unlock]")
                    see("[data-identity-action=lock]")
                    page("mail")
                    phase="read-saved-draft"
                    see(".pm-mail [data-folder=drafts]")
                    if browser.panel("return !!win.document.querySelector('.pm-mail .im-menu').clientWidth"):
                        click(browser,".pm-mail .im-menu")
                    checks["aliasRestored"]=browser.panel("""return win.document.querySelector('.pm-mail .im-address').title===args[0] """,target)
                    checks["boxRestored"]=browser.panel("""return [...win.document.querySelectorAll('.pm-mail [aria-label="Ящик"] option')].some(o=>o.value==="studio")""")
                    click(browser,".pm-mail [data-folder=drafts]")
                    see(".pm-mail aside .pm-item")
                    click(browser,".pm-mail aside .pm-item")
                    see(".pm-mail textarea")
                    assert browser.panel("return win.document.querySelector('.pm-mail textarea').value===args[0]",marker)
                    checks["draftRestored"]=True
                    continue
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

                if external:
                    phase="external-mailbox"
                    exercise(driver,browser,page,see,wait,password,restart,checks)
                    continue
                phase="mailbox"
                page("mail")
                see(".pm-mail header button.pm-primary:not(:disabled)")
                checks["native"]=browser.panel("return !!win.altNetRecords?.linuxSites && win.document.querySelector('.pm-mail header button[title]').title.endsWith('@mail.alt') && !win.document.querySelector('[data-external-mail]')")
                phase="settings"
                click(browser,'.pm-mail header [aria-label="Настройки почты"]')
                see(".im-prefs nav")
                if browser.panel("return !!win.document.querySelector('.im-sections').clientWidth"):
                    click(browser,'.im-sections')
                    time.sleep(.5)
                    subprocess.run(["xdotool","key","--clearmodifiers","--delay","160","Home","Down","Down","Return"],check=True,capture_output=True,timeout=10)
                else:
                    click(browser,'.im-prefs nav button:nth-child(3)')
                see('.im-prefs input[aria-label="Имя ящика"]')
                if network:
                    phase="network-discover"
                    selector="[data-network-names]"
                    see(selector)
                    automatic=browser.panel("return !!win.document.querySelector(args[0]+' [data-auto-admission]')",selector)
                    if automatic:
                        assert browser.panel("return win.document.querySelectorAll(args[0]+' details code').length===1",selector)
                        print(json.dumps({"automatic":True}),flush=True)
                        assert sys.stdin.readline().strip()=="automatic"
                    else:
                        key=browser.panel("return win.document.querySelector(args[0]+' details code:last-child').textContent",selector)
                        print(json.dumps({"grant":json.loads(key)}),flush=True)
                        assert sys.stdin.readline().strip()=="approved"
                    phase="network-lookup"
                    click(browser,'.im-claim input')
                    subprocess.run(["xdotool","type","--clearmodifiers","--delay","45","evgeniy"],check=True,capture_output=True,timeout=12)
                    click(browser,selector+" .im-bar button:not(.pm-primary)")
                    def status():
                        error=browser.panel("return win.document.querySelector(args[0]+' [role=alert]')?.textContent||''",selector)
                        if error:
                            labels=["Подписей пока недостаточно","Для регистрации нужен допуск","Не удалось проверить подписи","У профиля уже","Нужно основное","Проверьте имя","Сначала","Хранилище","Не удалось","Профиль","Некоррект"]
                            checks["errorKind"]=next((i for i,prefix in enumerate(labels) if error.startswith(prefix)),len(labels))
                            raise RuntimeError("Реестр отклонил запрос")
                        return browser.panel("return win.document.querySelector(args[0]+' [role=status] code')?.textContent||''",selector)
                    wait(status,phase,115)
                    if growth:
                        assert browser.panel("return !!win.document.querySelector('[data-verified-handover]')")
                        if snapshots:
                            assert browser.panel("return win.document.querySelector('[data-verified-checkpoints]')?.dataset.verifiedCheckpoints==='1' && win.document.querySelector('[data-verified-handover]').textContent.includes('13')")
                        from PIL import ImageGrab
                        browser.panel("win.document.querySelector('[data-verified-handover]').scrollIntoView({block:'center'});return true")
                        time.sleep(.5)
                        ImageGrab.grab().save(base/"handover.png")
                    print(json.dumps({"match":status()}),flush=True)
                    assert sys.stdin.readline().strip()=="match"
                    phase="network-claim"
                    click(browser,'.im-claim input')
                    subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","BackSpace"],check=True,capture_output=True,timeout=8)
                    subprocess.run(["xdotool","type","--clearmodifiers","--delay","45","aurora"],check=True,capture_output=True,timeout=8)
                    click(browser,selector+" button.pm-primary")
                    confirm=selector+" [data-confirm-name]"
                    see(confirm)
                    assert browser.panel("return win.document.querySelector(args[0]+' bdi').textContent===args[1]",confirm,target)
                    click(browser,confirm+" button.pm-primary")
                    wait(status,phase,115)
                    if automatic:
                        assert browser.panel("return win.document.querySelector(args[0]+' [role=status] b').textContent.includes('пятью')",selector)
                        print(json.dumps({"owner":status()}),flush=True)
                    else:
                        assert status()==json.loads(key)["owner"]
                    assert browser.panel("return !win.document.querySelector('.im-claim .pm-primary').disabled")
                    checks["ownerBound"]=True
                    phase="network-sign"
                else:
                    phase="sign-alias"
                    click(browser,'.im-claim input')
                    subprocess.run(["xdotool","type","--clearmodifiers","--delay","60","evgeniy"],check=True,capture_output=True,timeout=10)
                assert browser.script(workspace["WINDOW"]+"""
                  const value=arguments[0],address=arguments[1];
                  const observer=dialog=>{
                    if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml")return;
                    const input=dialog.document.getElementById("password1Textbox");
                    if(!input || dialog.Dialog?.args?.title!=="AltNet · Подтверждение изменений")return;
                    Services.obs.removeObserver(observer,"common-dialog-loaded");
                    dialog.setTimeout(()=>{
                      const prompt=String(dialog.Dialog.args.text??dialog.document.documentElement.textContent);
                      const form=dialog.document.getElementById("commonDialog");
                      if(!prompt.includes(address)){form.cancelDialog();return;}
                      input.value=value;
                      form.acceptDialog();
                    },200);
                  };
                  Services.obs.addObserver(observer,"common-dialog-loaded");
                  return true;
                """,password,target)
                click(browser,'.im-claim .pm-primary')
                wait(lambda:browser.panel("""return [...win.document.querySelectorAll('.im-options code')].some(c=>c.textContent===args[0])""",target),phase,45)
                phase="search-opt-in"
                opt=".im-prefs .im-options .im-toggle input"
                assert browser.panel("return [...win.document.querySelectorAll(args[0])].filter(o=>o.checked).length===0",opt)
                click(browser,opt)
                checks["searchOptIn"]=browser.panel("""const a=win.document.querySelectorAll(args[0]);
                  return a.length>=2&&a[0].checked&&!a[1].checked&&a[0].parentNode.textContent.includes("Принимать запросы")""",opt)
                chain=".im-prefs .im-options .im-toggle:nth-last-of-type(1) input"
                assert browser.panel("return !win.document.querySelector(args[0]).checked&&win.document.querySelector(args[0]).parentNode.textContent.includes('цепочки')",chain)
                click(browser,chain)
                checks["chainOptIn"]=browser.panel("const a=win.document.querySelectorAll(args[0]);return a[2].checked&&!a[1].checked",opt)
                routes=".im-routing .im-toggle input"
                click(browser,routes)
                checks["chainMail"]=browser.panel("const a=win.document.querySelectorAll(args[0]);return a.length===2&&a[0].checked&&!a[1].checked",routes)
                if network:
                    checks["registrySetup"]=browser.panel("return !!win.document.querySelector('[data-network-names]')")
                else:
                    phase="name-registry"
                    click(browser,"[data-name-registry] button")
                    checks["registrySetup"]=browser.panel("""const r=win.document.querySelector('[data-name-registry]');
                      return r.innerText.includes('Свернуть')&&[...r.querySelectorAll('button')].some(b=>b.disabled&&b.innerText.includes('Получить код группы'))""")
                    click(browser,"[data-name-registry] button")
                phase="add-subaddress"
                click(browser,'.im-prefs input[aria-label="Имя ящика"]')
                subprocess.run(["xdotool","type","--clearmodifiers","--delay","60","studio"],check=True,capture_output=True,timeout=10)
                wait(lambda:browser.panel("""return win.document.querySelector('.im-prefs input[aria-label="Имя ящика"]').value==="studio" """),"alias",5)
                click(browser,".im-options .im-bar input + button")
                phase="settings-add"
                wait(lambda:browser.panel("return [...win.document.querySelectorAll('.im-options code')].some(c=>c.textContent.startsWith('studio+'))"),phase,8)
                click(browser,".im-prefs footer button.pm-primary")
                see(".pm-mail header button.pm-primary")
                phase="expand"
                assert browser.script(workspace["WINDOW"]+"""
                  const expand=w.document.getElementById('altnet-workspace-expand');
                  if(!expand||expand.hidden)return false;
                  expand.doCommand();return true;
                """)
                wait(lambda:browser.panel("return win.document.querySelector('.pm-mail').clientWidth>940"),phase,12)
                checks["expanded"]=True
                click(browser,".pm-mail header button.pm-primary")
                see(".pm-mail textarea")
                phase="no-trusted-peers"
                click(browser,".pm-mail fieldset label input")
                subprocess.run(["xdotool","type","--clearmodifiers","--delay","55","unknown@mail.alt"],check=True,capture_output=True,timeout=10)
                if network:
                    wait(lambda:browser.panel("""const f=win.document.querySelector('.pm-mail fieldset');
                      return f.innerText.includes('Сначала проверьте имя в реестре')&&
                        [...f.querySelectorAll('button')].some(b=>b.innerText.includes('Проверить имя в реестре'))&&
                        !f.innerText.includes('Как искать')"""),phase,8)
                else:
                    wait(lambda:browser.panel("return win.document.querySelector('.pm-mail fieldset').innerText.includes('Для поиска нужен доверенный контакт')"),phase,8)
                checks["noPublicLookup"]=browser.panel("return win.document.querySelector('.pm-mail button[type=submit]').disabled")
                subprocess.run(["xdotool","key","--clearmodifiers","ctrl+a","BackSpace"],check=True,capture_output=True,timeout=10)
                phase="write"
                for selector,value in [(".pm-mail fieldset label input","test@example.org"),(".pm-mail fieldset input[aria-label]","Aurora"),(".pm-mail textarea",marker)]:
                    click(browser,selector)
                    subprocess.run(["xdotool","type","--clearmodifiers","--delay","45",value],check=True,capture_output=True,timeout=10)
                    time.sleep(.25)
                    assert browser.panel("return win.document.querySelector(args[0]).value===args[1]",selector,value)
                phase="external-message"
                value=browser.panel("return [...win.document.querySelectorAll('.pm-mail fieldset small')].map(e=>e.textContent.slice(0,100))")
                assert any("Обычная почта не подключена" in s for s in value)
                checks["externalBlocked"]=browser.panel("return win.document.querySelector('.pm-mail button[type=submit]').disabled")
                phase="save"
                click(browser,".pm-mail form fieldset .pm-line button:nth-child(2)")
                wait(lambda:"Черновик зашифрован и сохранён" in browser.panel("return win.document.querySelector('.pm-mail form [role=status]')?.textContent||''"),phase,16)
    assert len(checks)==(18 if external else 13 if network else 12) and all(checks.values())
    print(json.dumps(checks))
except BaseException as ex:
    print(json.dumps(dict(phase=phase,error=type(ex).__name__,kind=checks.get("errorKind"),frames=[t.lineno for t in __import__("traceback").extract_tb(ex.__traceback__)[-9:]])))
    sys.exit(1)
