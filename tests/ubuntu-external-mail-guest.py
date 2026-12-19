"""Запуск через ubuntu-profile-mail-guest.py --external под Xvfb с одноразовыми ящиками."""
import ipaddress
import subprocess
import time


def exercise(driver,browser,page,see,wait,password,restart,checks):
    click=driver["click"]
    config=driver["external_config"]
    names=config["names"]
    assert names==["north@mail.test","south@mail.test"]
    assert ipaddress.IPv6Address(config["gateway"]) in ipaddress.IPv6Network("200::/8")
    def fill(selector,value):
        click(browser,selector)
        subprocess.run(["xdotool","type","--clearmodifiers","--delay","28",value],check=True,capture_output=True,timeout=12)
        time.sleep(.2)
        assert browser.panel("return win.document.querySelector(args[0]).value===args[1]",selector,value)

    def prompt(title,expected,secret=""):
        assert browser.script(driver["window"]+r"""
          const [title,expected,secret]=arguments;
          w.__externalAccepted=false;
          const observer=dialog=>{
            if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml"||
               dialog.Dialog?.args?.title!==title)return;
            Services.obs.removeObserver(observer,"common-dialog-loaded");
            dialog.setTimeout(()=>{
              const el=dialog.document.getElementById("commonDialog");
              if(!String(dialog.Dialog.args.text??dialog.document.documentElement.textContent).includes(expected)){
                el.cancelDialog();return;
              }
              if(secret)dialog.document.getElementById("password1Textbox").value=secret;
              w.__externalAccepted=true;
              el.acceptDialog();
            },400);
          };
          Services.obs.addObserver(observer,"common-dialog-loaded");
          return true;
        """,title,expected,secret)

    def opened(index):
        prompt("AltNet · Внешняя почта",names[index],config["passwords"][index])
        click(browser,f'[data-mail-connect="{index}"]')
        time.sleep(1.8)
        wait(lambda:browser.script(driver["window"]+"return w.__externalAccepted;"),"prompt",12)
        see("[data-mail-new]:not(:disabled)")
        assert browser.panel("return win.document.querySelector('.em-mail aside small').innerText===args[0]",names[index])

    def unlock():
        page("profile")
        wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=lock],[data-identity-action=unlock]')"),"state",20)
        if browser.panel("return !!win.document.querySelector('[data-identity-action=unlock]')"):
            browser.panel("""
              const el=win.document.querySelector('[data-identity-field=password]');
              win.Object.getOwnPropertyDescriptor(win.HTMLInputElement.prototype,'value').set.call(el,args[0]);
              el.dispatchEvent(new win.Event('input',{bubbles:true}));return true;
            """,password)
            click(browser,"[data-identity-action=unlock]")
            see("[data-identity-action=lock]")

    def external():
        page("mail")
        see("[data-external-mail]:not(:disabled)")
        click(browser,"[data-external-mail]")
        see(".em-mail")

    if restart:
        unlock()
        external()
        see('[data-mail-connect="1"]')
        checks["twoBoxesRestoredNoAutoLogin"]=browser.panel("return win.document.querySelectorAll('[data-mail-connect]').length===2&&!win.document.querySelector('[data-mail-logout]')")
        return
    page("mail")
    see(".pm-mail header button.pm-primary:not(:disabled)")
    checks["anonymousHidden"]=browser.panel("return !win.document.querySelector('[data-external-mail]') && win.document.querySelector('.pm-mail header button[title]').title.endsWith('@anon.alt')")
    # Exercise the privileged guard even if the hidden button were reintroduced.
    assert browser.panel("""
      const button=win.document.createElement('button');
      button.id='qa-anon-list';
      button.innerText='QA';
      button.addEventListener('click',async ()=>{
        try{
          await win.altNetRecords.batch('external-mail',Cu.cloneInto([{op:'external',key:'list',value:{session:'expired'}}],content));
          button.dataset.guard='allowed';
        }catch{button.dataset.guard='denied';}
      });
      win.document.querySelector('.pm-mail header').appendChild(button);
      return true;
    """)
    click(browser,"#qa-anon-list")
    see("#qa-anon-list[data-guard]")
    checks["anonymousNativeGuard"]=browser.panel("return win.document.querySelector('#qa-anon-list').dataset.guard==='denied'")
    page("profile")
    see(".an-profile-options button:last-child")
    click(browser,".an-profile-options button:last-child")
    see(".an-profile-options button:last-child[aria-pressed=true]")
    unlock()
    external()
    for i,addr in enumerate(names):
        if i:click(browser,"[data-mail-add]")
        see("[data-mail-field=email]")
        for k,v in dict(email=addr,imap="imap.mail.test",smtp="smtp.mail.test",gateway=config["gateway"]).items():
            fill("[data-mail-field="+k+"]",v)
        click(browser,"[data-mail-save]")
        see(f'[data-mail-connect="{i}"]:not(:disabled)')
    checks["encryptedSettings"]=browser.panel("""
      const store=win.localStorage;
      for(let i=0;i<store.length;i++){
        const key=store.key(i);
        if(key.startsWith('altnet.external-mail.v1.')){
          const val=store.getItem(key);
          return val.length>150&&!val.includes('mail.test')&&!val.includes(args[0]);
        }
      }
      return false;
    """,config["gateway"])
    checks["noGestureDenied"]=browser.panel("""
      try{await win.altNetRecords.batch('external-mail',[{op:'external',key:'open',value:{box:args[0]}}]);return false;}
      catch{return true;}
    """,dict(email=names[0],imap="imap.mail.test",smtp="smtp.mail.test",gateway=config["gateway"]))
    opened(0)
    click(browser,"[data-mail-new]")
    see("[data-mail-to]")
    for k,v in [("to",names[1]),("subject","AltNet QA"),("text","From client <img src=x>")]:
        fill("[data-mail-"+k+"]",v)
    assert browser.panel("""
      const el=win.document.querySelector('.em-mail input[type=file]');
      const dt=new win.DataTransfer(),parts=new win.Array();
      parts.push("Attachment from AltNet");
      dt.items.add(new win.File(parts,"private.txt",Cu.cloneInto({type:"text/plain"},content)));
      el.files=dt.files;
      el.dispatchEvent(new win.Event("change",Cu.cloneInto({bubbles:true},content)));
      return true;
    """)
    wait(lambda:browser.panel("return !!win.document.querySelector('.em-mail [data-mail-send]:not(:disabled)')&&!win.document.querySelector('.em-mail input[type=file]')"),"file",12)
    prompt("Отправить через внешнюю почту?",names[1])
    click(browser,"[data-mail-send]")
    time.sleep(1.8);wait(lambda:browser.script(driver["window"]+"return w.__externalAccepted;"),"send-confirm",12)
    wait(lambda:"SMTP-сервер принял" in browser.panel("return win.document.querySelector('.em-mail [role=status]')?.innerText||''"),"submitted",245)
    checks["smtpFromUI"]=True
    click(browser,"[data-mail-logout]")
    see('[data-mail-connect="1"]')
    opened(1)
    see("aside .pm-item")
    click(browser,".em-mail aside .pm-item")
    see("[data-mail-body]")
    checks["imapFromUI"]=browser.panel("""
      return win.document.querySelector("[data-mail-body]").textContent===args[0]&&
        !win.document.querySelector(".em-mail img")&&win.document.querySelector(".em-mail article small").textContent.includes(args[1]);
    ""","From client <img src=x>",names[0])
    click(browser,".em-mail .pm-body>button")
    wait(lambda:browser.panel("return !!win.document.querySelector('.em-mail a[download]')"),"incoming scan",245)
    checks["cleanAttachment"]=browser.panel("""
      const a=win.document.querySelector('.em-mail a[download]');
      return a.download==="attachment-1.txt"&&a.href.startsWith("blob:")&&
        (await (await win.fetch(a.href)).text()).trim()==="Attachment from AltNet";
    """)
    page("profile")
    see("[data-identity-action=lock]")
    click(browser,"[data-identity-action=lock]")
    see("[data-identity-action=unlock]")
    page("mail")
    wait(lambda:"разблокируйте профиль AltNet" in browser.panel("return win.document.body.innerText"),"locked",25)
    checks["locked"]=True
