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

    def choose(selector,key):
        assert browser.panel("const el=win.document.querySelector(args[0]);el.focus();return win.document.activeElement===el;",selector)
        subprocess.run(["xdotool","key","--clearmodifiers",key],check=True,capture_output=True,timeout=6)
        time.sleep(.5)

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
        if index==0:
            prompt("AltNet · Вход OAuth","id.mail.test")
            prompt("AltNet · Код устройства","TEST-CODE")
        else:prompt("AltNet · Внешняя почта",names[index],config["passwords"][index])
        click(browser,f'[data-mail-connect="{index}"]')
        time.sleep(5 if not index else 1.8)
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
        click(browser,'[data-local-box="0"]')
        see(".em-mail aside .pm-item")
        click(browser,".em-mail aside .pm-item")
        see("[data-mail-text]")
        checks["draftRestored"]=browser.panel("return win.document.querySelector('[data-mail-text]').value==='Recovery'")
        click(browser,"[data-mail-save-draft]")
        see('[data-mail-sent]:not(:disabled)')
        click(browser,"[data-mail-sent]")
        click(browser,".em-mail aside .pm-item")
        see("[data-local-body]")
        checks["sentRestored"]=browser.panel("return win.document.querySelector('[data-local-body]').textContent===args[0]","From client <img src=x>")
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
    see("[data-mail-field=email]")
    # Use a real gesture in the installed panel and dismiss the native link prompt.
    # No public provider connection or personal account is involved.
    assert browser.panel("""
      const button=win.document.createElement('button');
      button.id='qa-google';button.innerText='QA';
      const box=args[0];
      button.addEventListener('click',async ()=>{
        try{
          const [result]=await win.altNetRecords.batch('external-mail',
              Cu.cloneInto([{op:'external',key:'open',value:{box}}],content));
          button.dataset.result=Object.keys(result).length===1?result.error:'unsafe';
        }catch{button.dataset.result='failed';}
      });
      win.document.querySelector('.em-mail header').appendChild(button);
      return true;
    """,dict(email=names[0],imap="imap.gmail.com",smtp="smtp.gmail.com",gateway=config["gateway"],
             auth="gmail",clientId="123-lab.apps.googleusercontent.com"))
    prompt("AltNet · Вход OAuth","accounts.google.com")
    prompt("AltNet · Регистрация приложения","oauth2.googleapis.com","fixture-only")
    assert browser.script(driver["window"]+r"""
      w.__googlePrompt=false;
      const observer=dialog=>{
        if(dialog.Dialog?.args?.title!=="AltNet · Вход в Gmail")return;
        Services.obs.removeObserver(observer,"common-dialog-loaded");
        dialog.setTimeout(()=>{
          const text=dialog.document.getElementById("loginTextbox")?.value||dialog.Dialog.args.value||"";
          w.__googlePrompt=text.startsWith("https://accounts.google.com/o/oauth2/v2/auth?")&&
            text.includes("code_challenge_method=S256")&&!text.includes("fixture-only");
          dialog.document.getElementById("commonDialog").cancelDialog();
        },400);
      };
      Services.obs.addObserver(observer,"common-dialog-loaded");
      return true;
    """)
    click(browser,"#qa-google")
    # Marionette cannot query the panel during nested modal dialogs.
    time.sleep(4)
    see("#qa-google[data-result]")
    checks["googleCancel"]=browser.script(driver["window"]+"return w.__googlePrompt;") and browser.panel("""
      const button=win.document.querySelector('#qa-google');
      const safe=button.dataset.result==='cancelled';
      button.remove();
      return safe;
    """)
    assert checks["googleCancel"]
    for i,addr in enumerate(names):
        if i:click(browser,"[data-mail-add]")
        see("[data-mail-field=email]")
        for k,v in dict(email=addr,imap="imap.mail.test",smtp="smtp.mail.test",gateway=config["gateway"]).items():
            fill("[data-mail-field="+k+"]",v)
        if not i:
            assert browser.panel("""
              const el=win.document.querySelector('[data-mail-auth]');
              el.value="domain";
              el.dispatchEvent(new win.Event("change",Cu.cloneInto({bubbles:true},content)));
              return true;
            """)
            see("[data-mail-client]")
            fill("[data-mail-client]","test-altnet")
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
    click(browser,'[data-local-box="0"]')
    click(browser,"[data-mail-new]")
    see("[data-mail-to]")
    for k,v in [("to",names[1]),("subject","AltNet QA"),("text","From client <img src=x>")]:
        fill("[data-mail-"+k+"]",v)
    click(browser,"[data-mail-save-draft]")
    see(".em-mail aside .pm-item")
    click(browser,"[data-mail-logout]")
    opened(0)
    checks["oauthWindow"]=True
    click(browser,"[data-mail-drafts]")
    click(browser,".em-mail aside .pm-item")
    see("[data-mail-text]")
    checks["draftToSend"]=browser.panel("return win.document.querySelector('[data-mail-text]').value===args[0]","From client <img src=x>")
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
    choose("[data-sent-folder]","Down")
    assert browser.panel("return win.document.querySelector('[data-sent-folder]').value==='Sent'")
    prompt("Отправить через внешнюю почту?",names[1])
    click(browser,"[data-mail-send]")
    time.sleep(1.8);wait(lambda:browser.script(driver["window"]+"return w.__externalAccepted;"),"send-confirm",12)
    wait(lambda:"SMTP-сервер принял" in browser.panel("return win.document.querySelector('.em-mail [role=status]')?.innerText||''"),"submitted",245)
    checks["smtpFromUI"]=browser.panel("return !win.document.querySelector('.em-mail [role=status]').textContent.includes('не подтверждена')")
    see(".em-mail aside .pm-item")
    click(browser,".em-mail aside .pm-item")
    see("[data-local-body]")
    checks["sentLocal"]=browser.panel("return win.document.querySelector('[data-local-body]').textContent===args[0]","From client <img src=x>")
    click(browser,"[data-mail-new]")
    fill("[data-mail-subject]","After restart")
    fill("[data-mail-text]","Recovery")
    wait(lambda:"Текст сохранён" in browser.panel("return win.document.querySelector('.em-mail article small')?.textContent||''"),"autosave",15)
    click(browser,"[data-mail-save-draft]")
    see(".em-mail aside .pm-item")
    click(browser,"[data-mail-logout]")
    see('[data-mail-connect="1"]')
    opened(1)
    fill("[data-mail-search]","AltNet QA")
    click(browser,"[data-mail-find]")
    wait(lambda:browser.panel("return win.document.querySelectorAll('.em-mail aside .pm-item').length===1 && !!win.document.querySelector('[data-mail-find]:not(:disabled)')"),"search",30)
    checks["searchUI"]=True
    see(".em-mail aside .pm-item")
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
    click(browser,"[data-mail-classify]")
    wait(lambda:browser.panel("return !win.document.querySelector('.em-mail aside .pm-item')"),"spam",20)
    click(browser,"[data-mail-spam]")
    click(browser,".em-mail aside .pm-item")
    see("[data-mail-classify]")
    checks["spamLocal"]=browser.panel("return win.document.querySelector('[data-mail-classify]').textContent.includes('Не спам')")
    click(browser,"[data-mail-classify]")
    wait(lambda:browser.panel("return !win.document.querySelector('.em-mail aside .pm-item')"),"allow",20)
    click(browser,".em-mail .em-controls summary")
    fill("[data-folder-name]","Testing")
    prompt("AltNet · Папки IMAP","Testing")
    click(browser,"[data-folder-create]")
    time.sleep(2)
    see('[data-mail-folders] option[value="Testing"]')
    click(browser,".em-mail .em-controls summary")
    click(browser,".em-mail .em-views button[aria-pressed=false]:has(+ [data-mail-spam])")
    see(".em-mail aside .pm-item")
    click(browser,".em-mail aside .pm-item")
    see("[data-mail-destination]")
    choose("[data-mail-destination]","End")
    prompt("AltNet · Папки IMAP","Testing")
    click(browser,"[data-mail-move]")
    time.sleep(2)
    wait(lambda:browser.panel("return !win.document.querySelector('.em-mail aside .pm-item')"),"move",20)
    choose("[data-mail-folders]","End")
    see(".em-mail aside .pm-item")
    checks["folderUI"]=browser.panel("""return win.document.querySelector('[data-mail-folders]').value==='Testing'&&
      win.document.querySelector('.em-mail aside .pm-item').textContent.includes('AltNet QA')""")
    page("profile")
    see("[data-identity-action=lock]")
    click(browser,"[data-identity-action=lock]")
    see("[data-identity-action=unlock]")
    page("mail")
    wait(lambda:"разблокируйте профиль AltNet" in browser.panel("return win.document.body.innerText"),"locked",25)
    checks["locked"]=True
