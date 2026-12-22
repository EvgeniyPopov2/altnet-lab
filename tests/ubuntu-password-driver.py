"""Только изолированный Xvfb с одноразовой учётной записью."""
import subprocess,time,runpy
from pathlib import Path
workspace=runpy.run_path(str(Path(__file__).with_name("ubuntu-workspace.py")))
wait=workspace["wait"]
window=workspace["WINDOW"]
def click(browser, selector):
    assert browser.panel("""
        const el=win.document.querySelector(args[0]);
        if(!el)return false;
        el.scrollIntoView(Cu.cloneInto({block:'center',behavior:'instant'},content));
        const dialog=el.closest('.story-sheet');
        if(dialog&&!el.closest('.story-sheet>header')){
          const box=dialog.getBoundingClientRect(),r=el.getBoundingClientRect();
          dialog.scrollTop+=r.y+r.height/2-box.y-box.height/2;
        }
        return true;
    """,selector)
    time.sleep(.5)
    x,y=browser.panel("""
        const el=win.document.querySelector(args[0]),r=el.getBoundingClientRect();
        const x=r.x+r.width/2,y=r.y+r.height/2;
        if(!r.width||!r.height||!el.contains(win.document.elementFromPoint(x,y)))return [-1,-1];
        return [x,y];""",selector)
    assert x>0 and y>0
    bx,by,scale=browser.script(window+"const r=b.getBoundingClientRect();return [w.mozInnerScreenX+r.x,w.mozInnerScreenY+r.y,w.devicePixelRatio];")
    point=(round((x+bx)*scale),round((y+by)*scale))
    assert 0<point[0]<1440 and 0<point[1]<1000
    subprocess.run(["xdotool","mousemove",str(point[0]),str(point[1]),"click","1"],check=True,timeout=4,capture_output=True)

def rename(browser,password,revision,checks,protected):
    fingerprint=browser.panel("return win.document.querySelector('[data-identity-value=fingerprint]').title;")
    if protected:
        assert browser.panel("""
            const action=JSON.stringify({op:'rename',name:'QA',callsign:'QA',profile:'anon'});
            try{await win.altNetSecurity.editAccount(1,args[0],action);return false;}catch{return true;}
        """,revision)
        assert browser.script(window+r"""
          const value=arguments[0];
          w.__renamePrompt=false;
          const observer=dialog=>{
            if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml")return;
            const input=dialog.document.getElementById("password1Textbox");
            if(!input || dialog.Dialog?.args?.title!=="AltNet · Подтверждение изменений")return;
            Services.obs.removeObserver(observer,"common-dialog-loaded");
            dialog.setTimeout(()=>{
              if(!String(dialog.Dialog.args.text??dialog.document.documentElement.textContent).includes("Маяк-17")){
                dialog.document.getElementById("commonDialog").cancelDialog();return;
              }
              w.__renamePrompt=true;
              input.value=value;
              dialog.document.getElementById("commonDialog").acceptDialog();
            },200);
          };
          Services.obs.addObserver(observer,"common-dialog-loaded");
          return true;
        """,password)
    click(browser,'.id-self .id-actions button[aria-expanded]')
    wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=rename]')"),"rename-form",15)
    assert browser.panel("""
      win.document.querySelector('.id-self [data-identity-field=name]').value="Профиль QA";
      win.document.querySelector('.id-self [data-identity-field=callsign]').value="Маяк-17";
      return true;
    """)
    click(browser,'[data-identity-action=rename]')
    if protected:time.sleep(5)
    wait(lambda:browser.panel("return win.document.querySelector('.id-card-heading p')?.textContent==='Маяк-17'"),"renamed",35)
    assert fingerprint and fingerprint==browser.panel("return win.document.querySelector('[data-identity-value=fingerprint]').title;")
    if protected:assert browser.script(window+"return w.__renamePrompt;")
    checks['protectedRename' if protected else 'ordinaryRename']=True

def rotate(browser,password,replacement,revision,checks):
    phase="password-no-activation"
    checks["passwordModule"]=browser.script(window+r"""
      try {
        const module=ChromeUtils.importESModule("moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs");
        return {loaded:typeof module.rotateStoredPassword==="function",clock:!!b.ownerDocument.defaultView.performance,
          prompt:typeof Services.prompt.promptPassword};
      } catch(e) {return {name:e.name,line:e.lineNumber,kind:String(e).slice(0,120)};}
    """)
    assert checks["passwordModule"].get("loaded")
    assert browser.panel("try{await win.altNetSecurity.changePassword(1,args[0]);return false;}catch{return true;}",revision)
    assert not browser.panel("return !!win.document.querySelector('[data-identity-field=currentPassword]')")
    phase="password-prompts"
    assert browser.script(window+r"""
      const answers=[arguments[0],arguments[1],arguments[1]];
      w.__passwordCount=0;
      const observer=dialog=>{
        if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml")return;
        const input=dialog.document.getElementById("password1Textbox");
        if(!input || dialog.Dialog?.args?.title!=="AltNet · Изменение пароля")return;
        const answer=answers.shift();
        dialog.setTimeout(()=>{
          if(!answer)return;
          input.value=answer;
          w.__passwordCount++;
          dialog.document.getElementById("commonDialog").acceptDialog();
        },200);
        if(!answers.length)Services.obs.removeObserver(observer,"common-dialog-loaded");
      };
      Services.obs.addObserver(observer,"common-dialog-loaded");
      return true;
    """,password,replacement)
    fingerprint=browser.panel("return win.document.querySelector('[data-identity-value=fingerprint]').title;")
    click(browser,'[data-identity-action=password-toggle]')
    phase="password-confirm"
    # Команды Marionette во время модального диалога Gecko могут
    # сами закрыть его с ошибкой unexpected alert open.
    time.sleep(5)
    wait(lambda:browser.panel("return !win.document.querySelector('[inert]') && !!win.document.querySelector('[data-identity-action=unlock],main[role=alert],.id-error')"),phase,30)
    checks['nativePrompts']=browser.script(window+"return w.__passwordCount;")
    checks['passwordAlert']=browser.panel("return !!win.document.querySelector('main[role=alert]');")
    assert checks['nativePrompts']==3
    assert browser.panel("return !!win.document.querySelector('[data-identity-action=unlock]')")
    phase="old-password"
    def login(value):
        assert browser.panel("""
          win.document.querySelector('[data-identity-field=password]').value=args[0];
          return true;
        """,value)
        click(browser,'[data-identity-action=unlock]')
        return True
    assert login(password)
    wait(lambda:browser.panel("return !!win.document.querySelector('.id-form .id-error')"),phase,25)
    assert browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")
    phase="new-password"
    assert login(replacement)
    wait(lambda:browser.panel("return !!win.document.querySelector('[data-identity-action=lock]')"),phase,30)
    assert fingerprint and fingerprint==browser.panel("return win.document.querySelector('[data-identity-value=fingerprint]').title;")
    checks['passwordChangedWithSameIdentity']=True
    assert browser.panel("return (await win.altNetSecurity.read()).sessionLocked;")== (not checks.get('protectedRename',False))
    if checks.get('protectedRename') or checks.get('ordinaryRename'):
        assert browser.panel("return win.document.querySelector('.id-card-heading p')?.textContent==='Маяк-17';")
