"""QA only: real Windows Gecko frame/IPC with synthetic records in an isolated profile.

No installed application or existing profile is modified. With --owned-secret,
verify an isolated encrypted record and stop an offline Tor through real IPC.
All generated files and the disposable browser profile stay on H:.
"""
import json
import hashlib
import base64
import os
from pathlib import Path
import runpy
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile

REPO=Path(__file__).resolve().parents[1]
TMP=Path('H:/CodexData/Temp').resolve(strict=True)
BROWSER=Path('H:/CodexData/Projects/AltNet-Browser/bundle-unsigned-experimental-20261125/unpacked/Browser/firefox.exe')
REPORTS=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
assert BROWSER.is_file() and TMP.is_dir() and not TMP.is_symlink()
assert REPORTS.is_dir() and not REPORTS.is_symlink()
assert sys.argv[1:] in ([],['--owned-secret'],['--owned-secret','--dialog'])
dialog_test='--dialog' in sys.argv
owned=bool(sys.argv[1:])
if owned:
    sys.path.insert(0,str(REPO/'scripts'))
    rotation=runpy.run_path(str(REPO/'scripts/prepare-native-workspace-test.py'))['password_module']()
    tor=BROWSER.parent/'TorBrowser/Tor/tor.exe'
    signed=Path('H:/CodexData/Projects/AltNet-Browser/downloads/tor-browser-windows-x86_64-portable-16.0.3.exe')
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        r"Import-Module ($env:SystemRoot + '\System32\WindowsPowerShell\v1.0\Modules\Microsoft.PowerShell.Security') -ErrorAction Stop; "
        "$s=Get-AuthenticodeSignature -LiteralPath $env:ALTNET_QA_SIGNED; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'THE TOR PROJECT, INC.') {exit 1}"],
        env={**os.environ,'ALTNET_QA_SIGNED':str(signed)},capture_output=True,check=True,timeout=45)
    binary=subprocess.run(['C:/Program Files/7-Zip/7z.exe','e','-so',str(signed),r'Browser\TorBrowser\Tor\tor.exe'],
        capture_output=True,check=True,timeout=60).stdout
    if tor.read_bytes()!=binary:raise RuntimeError('Unexpected Tor binary')
    fixture=subprocess.run(['node','-e',"""
      const {buildSync}=require('esbuild');
      const r=buildSync({entryPoints:['../../tests/windows-owned-secret-fixture.mjs'],format:'iife',
        bundle:true,globalName:'OwnedSecret',target:'firefox128',platform:'browser',write:false,
        nodePaths:[process.cwd()+'/node_modules']});
      process.stdout.write(r.outputFiles[0].contents);
    """],cwd=REPO/'ui/altnet-ui',capture_output=True,check=True,timeout=60).stdout.decode('utf-8')
clientmod=runpy.run_path(str(REPO/'tests/tor-native-ui.py'))
Client,receive,wait=(clientmod[k] for k in ('Client','receive','wait_for'))
root=Path(tempfile.mkdtemp(prefix='altnet-policy-native-check-',dir=TMP))
assert root.resolve().parent==TMP and not root.is_symlink()
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def manifest(directory):
    result={}
    for path in sorted(directory.rglob('*')):
        if path.is_symlink():raise RuntimeError('Unexpected symbolic link in test files')
        if path.is_file():result[str(path.relative_to(directory))]=sha(path)
    return result
source_build_before=manifest(BROWSER.parent)
checks=None;created={};cleaned=False
profile=root/'profile';qa=root/'modules';page=profile/'page';appdata=root/'appdata';localdata=root/'localappdata'
for path in (profile,qa,page,appdata,localdata):path.mkdir()
# A private copy is necessary: this hardened Gecko refuses content from a
# resource mapped to a loose file outside its own application package.
browsercopy=root/'browser';shutil.copytree(BROWSER.parent,browsercopy)
native=REPO/'browser/tor-browser/native'
sources=[BROWSER,BROWSER.parent/'omni.ja',native/'WorkspaceRecords.sys.mjs',native/'AccountRecordsFrame.js']
hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
workspace=(native/'WorkspaceRecords.sys.mjs').read_text(encoding='utf-8')
workspace=workspace.replace('moz-src:///browser/components/abouttor/VoiceSession.sys.mjs','resource://altnet-qa/VoiceSession.sys.mjs')
if owned:
    (qa/'PasswordRotation.sys.mjs').write_bytes(rotation)
    workspace=workspace.replace('moz-src:///browser/components/abouttor/PasswordRotation.sys.mjs','resource://altnet-qa/PasswordRotation.sys.mjs')
frame_source=(native/'AccountRecordsFrame.js').read_bytes()
frame_url='data:application/javascript;base64,'+base64.b64encode(frame_source).decode('ascii')
workspace=workspace.replace('moz-src:///browser/components/abouttor/AccountRecordsFrame.js',frame_url)
(qa/'WorkspaceRecords.sys.mjs').write_text(workspace,encoding='utf-8')
for name in ('AccountRecordsFrame.js','VoiceSession.sys.mjs'):
    shutil.copyfile(native/name,qa/name)
(page/'index.html').write_text('<!doctype html><meta charset="utf-8"><title>AltNet isolated IPC QA</title>',encoding='utf-8')
archive=browsercopy/'omni.ja'
with zipfile.ZipFile(archive,'a') as z:z.write(page/'index.html','altnet-qa/index.html')
with socket.socket() as reserve:
    reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
(profile/'user.js').write_text('\n'.join([
    f'user_pref("marionette.port",{port});','user_pref("network.proxy.type",1);',
    'user_pref("network.proxy.socks","127.0.0.1");','user_pref("network.proxy.socks_port",1);',
    'user_pref("network.proxy.socks_remote_dns",true);','user_pref("network.proxy.no_proxies_on","127.0.0.1,localhost");',
    'user_pref("media.peerconnection.enabled",false);','user_pref("browser.startup.homepage_override.mstone","ignore");',
])+'\n',encoding='utf-8')
env={**os.environ,'TEMP':str(root),'TMP':str(root),'APPDATA':str(appdata),'LOCALAPPDATA':str(localdata),
     'PYTHONDONTWRITEBYTECODE':'1','MOZ_DISABLE_NONLOCAL_CONNECTIONS':'1','MOZ_HEADLESS':'1',
     'TOR_SKIP_LAUNCH':'1','TOR_SKIP_CONTROLPORTTEST':'1'}
with sqlite3.connect(profile/'altnet-workspace.sqlite') as db:
    db.execute("CREATE TABLE account_v1 (slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)")
    if not owned:db.execute("INSERT INTO account_v1 VALUES(1,1,'a.b.c.d.e','f.g.h.i.j',NULL)")
db.close()
if owned:
    config=root/'offline.torrc'
    config.write_text('# synthetic profile only\n',encoding='ascii')
    tor_data=root/'tor-state'
    tor_data.mkdir()
process=None
try:
    for restart in (False,True):
        with (root/'firefox.log').open('ab') as log:
            process=subprocess.Popen([str(browsercopy/'firefox.exe'),'-no-remote','-profile',str(profile),'-headless',
                '-marionette','--remote-allow-system-access','about:blank'],env=env,stdout=log,stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            def connect():
                if process.poll() is not None:raise RuntimeError('Isolated Gecko stopped')
                try:return socket.create_connection(('127.0.0.1',port),1)
                except OSError:return None
            with wait(connect,'isolated Windows Gecko',timeout=90) as sock:
                sock.settimeout(45);assert receive(sock)['applicationType']=='gecko'
                c=Client(sock);c.call('WebDriver:NewSession',{'capabilities':{}})
                c.call('Marionette:SetContext',{'value':'chrome'})
                def script(code,*args):return c.call('WebDriver:ExecuteScript',{'script':code,'args':list(args)})['value']
                setup=r'''
                  const handler=Services.io.getProtocolHandler('resource').QueryInterface(Ci.nsISubstitutingProtocolHandler);
                  for (const [name,path] of [['altnet-qa',arguments[0]],['altnet-workspace',arguments[1]]]) {
                    if(handler.hasSubstitution(name))throw Error('resource already in use');
                    const file=Cc['@mozilla.org/file/local;1'].createInstance(Ci.nsIFile);file.initWithPath(path);
                    const uri=Services.io.newFileURI(file);
                    handler.setSubstitutionWithFlags(name,name==='altnet-workspace'?Services.io.newURI('jar:'+uri.spec+'!/altnet-qa/'):uri,Ci.nsIResProtocolHandler.ALLOW_CONTENT_ACCESS);
                  }
                  const w=Services.wm.getMostRecentWindow('navigator:browser');
                  const tab=w.gBrowser.addTab('about:blank',{triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()});
                  w.gBrowser.selectedTab=tab;
                  const panel=tab.linkedBrowser,mod=ChromeUtils.importESModule('resource://altnet-qa/WorkspaceRecords.sys.mjs');
                  w.__qaPanel=panel;w.__qaMod=mod;
                  return true;
                '''
                assert script(setup,str(qa)+os.sep,str(archive))
                script("const p=Services.wm.getMostRecentWindow('navigator:browser').__qaPanel; p.loadURI(Services.io.newURI('resource://altnet-workspace/index.html'),{triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()});")
                try:
                    assert wait(lambda:script("const p=Services.wm.getMostRecentWindow('navigator:browser').__qaPanel; return p.currentURI?.spec==='resource://altnet-workspace/index.html' && !!p.browsingContext?.currentWindowGlobal;"),'test panel load')
                except AssertionError:
                    details=script("const p=Services.wm.getMostRecentWindow('navigator:browser').__qaPanel; return {uri:p.currentURI?.spec,document:p.browsingContext?.currentWindowGlobal?.documentURI?.spec};")
                    raise RuntimeError('Test panel did not load: '+repr(details))
                script("const w=Services.wm.getMostRecentWindow('navigator:browser'); w.__qaRelease=w.__qaMod.bindWindowsAccount(w.__qaPanel);")
                time.sleep(1)
                script("Services.wm.getMostRecentWindow('navigator:browser').__qaPanel.reload();")
                time.sleep(1)
                frame=r'''
                  addMessageListener('Qa:Run',async msg=>{
                    let result;
                    try {
                      const p=content.wrappedJSObject,a=p.altNetAccount;
                      if(!a)throw Error('account API absent; uri='+content.document.documentURI+
                        '; principal='+content.document.nodePrincipal.originNoSuffix+
                        '; system='+content.document.nodePrincipal.isSystemPrincipal+'; top='+(content===content.top)+
                        '; frameLoaded='+(typeof altNetAccountFrameLoaded));
                      if(msg.data.owned){
                        const policy=await p.altNetSecurity.read();
                        if(msg.data.dialog){
                          const {edit,login,restart}=msg.data;
                          const act=()=>login?p.altNetSecurity.openProfile(1):edit?p.altNetSecurity.editAccount(1,1,JSON.stringify({profile:"anon",op:"rename",name:"QA Windows",callsign:"QA-Edit"})):
                            p.altNetSecurity.changePassword(1,2);
                          const form=content.document.createElement('form'),input=content.document.createElement('input');
                          const button=content.document.createElement('button');
                          if(login){
                            input.type='password';
                            input.value=restart?'synthetic-windows-replacement-82':'synthetic-windows-qa-only-81';
                            input.setAttribute('data-identity-field','password');
                            button.setAttribute('data-identity-action','unlock');
                            form.appendChild(input);
                          }
                          button.type="button";
                          form.appendChild(button);
                          content.document.body.appendChild(form);
                          let refused=false;
                          try{refused=(await act())==="denied";}catch{refused=!login;}
                          if(!refused)throw Error("unexpected activation");
                          button.id="qa-password";
                          button.textContent="Изменить пароль";
                          button.style.cssText="position:fixed;left:0;top:0;width:220px;height:80px;";
                          button.addEventListener("click",async()=>{
                            let answer="rejected";
                            try {
                              answer=await act();
                              if(login){
                                const unlocked=!(await p.altNetSecurity.read()).sessionLocked;
                                const closed=!restart || (await p.altNetSecurity.lock() && (await p.altNetSecurity.read()).sessionLocked);
                                answer=unlocked && closed && input.value==="" && answer===(restart?3:1)?"changed":"invalid";
                              }else if((await p.altNetSecurity.read()).sessionLocked===edit)answer="invalid";
                            }catch{}
                            form.remove();
                            sendAsyncMessage("Qa:Result",{answer,refused});
                          },{once:true});
                          sendAsyncMessage("Qa:Result",{ready:true});
                          return;
                        }
                        let blocked=false;
                        if(msg.data.close){
                          if(policy.sessionLocked)throw Error("missing authority");
                          if(!await p.altNetSecurity.lock())throw Error("lock failed");
                          const old=await a.read();
                          const revision=msg.data.restart?(msg.data.edited?3:2):1;
                          try{await a.write(revision,{...old,revision:revision+1});}catch{blocked=true;}
                          if(old.revision!==revision || (await a.read()).revision!==revision)throw Error("unexpected write");
                        }
                        sendAsyncMessage('Qa:Result',{policy:await p.altNetSecurity.read(),blocked});
                        return;
                      }
                      if(msg.data.restart){
                        const policy=await p.altNetSecurity.read(),saved=await a.read();
                        sendAsyncMessage('Qa:Result',{policy,revision:saved?.revision});
                        return;
                      }
                      const before=await a.read(),row={revision:1,vault:'a.b.c.d.e',book:'f.g.h.i.j'};
                      p.localStorage.setItem('altnet.profile.v1','fast');p.localStorage.setItem('altnet.panic.v1','1');
                      let earlyBlocked=false;
                      try{await a.write(1,{...row,revision:2});}catch{earlyBlocked=true;}
                      const policy=await p.altNetSecurity.read();
                      let panicBlocked=false,noGestureBlocked=false;
                      try{await a.write(1,{...row,revision:2});}catch{panicBlocked=true;}
                      try{await p.altNetSecurity.change('anon',false,policy.revision);}catch{noGestureBlocked=true;}
                      const locked=await p.altNetSecurity.lock();
                      result={earlyBlocked,unchanged:JSON.stringify(before)===JSON.stringify(await a.read()),policy,locked,panicBlocked,noGestureBlocked,
                        stable:(await p.altNetSecurity.read()).revision===policy.revision,domProfile:p.localStorage.getItem('altnet.profile.v1'),domPanic:p.localStorage.getItem('altnet.panic.v1')};
                    } catch(e) {result={error:String(e)};}
                    sendAsyncMessage('Qa:Result',result);
                  });
                  sendAsyncMessage('Qa:Ready',true);
                '''
                script(r'''const w=Services.wm.getMostRecentWindow('navigator:browser'),mm=w.__qaPanel.messageManager;
                  mm.addMessageListener('Qa:Ready',()=>{w.__qaReady=true;});
                  mm.addMessageListener('Qa:Result',m=>{w.__qaResult=m.data;});
                  mm.loadFrameScript('data:application/javascript,'+encodeURIComponent(arguments[0]),false);''',frame)
                assert wait(lambda:script("return !!Services.wm.getMostRecentWindow('navigator:browser').__qaReady;"),'test frame setup')
                script("Services.wm.getMostRecentWindow('navigator:browser').__qaPanel.messageManager.sendAsyncMessage('Qa:Run',{restart:arguments[0],owned:arguments[1]});",restart,owned)
                result=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'actual account IPC')
                if 'error' in result:
                    log.flush()
                    tail=(root/'firefox.log').read_text(encoding='utf-8',errors='replace')[-6000:]
                    raise RuntimeError('Frame setup failed: '+repr(result)+'; isolated Gecko log: '+tail)
                native_profile=script("return Services.wm.getMostRecentWindow('navigator:browser').__qaMod.selectedProfile();")
                if owned:
                    expected=dict(profile='anon',panic=False,revision=1,sessionLocked=True)
                    assert native_profile=='anon' and result==dict(policy=expected,blocked=False)
                    launch=r'''
                      const [bundle,tor,data,config,restart,dialogTest]=arguments;
                      const w=Services.wm.getMostRecentWindow('navigator:browser');
                      const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
                      const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
                      return (async()=>{
                        const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
                        s.setTimeout=timers.setTimeout;s.clearTimeout=timers.clearTimeout;
                        s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);
                        s.console=Object.freeze({log(){},warn(){},error(){},debug(){},info(){}});
                        const fixture=Cu.evalInSandbox(bundle+'\nOwnedSecret;',s,'1.8','resource://gre/modules/qa-vault.js',1);
                        const file=Services.dirsvc.get("ProfD",Ci.nsIFile).clone();
                        file.append("altnet-workspace.sqlite");
                        const panel=w.__qaPanel,inner=panel.browsingContext.currentWindowGlobal.innerWindowId;
                        const storage=Services.storage.openDatabase(file);
                        let proc,done,ended=false;
                        const stopNetwork=async()=>{
                          if(!proc)return;
                          await proc.kill(0);await done;
                          if(!ended)throw Error("Tor exit not confirmed");
                        };
                        const check=await fixture.begin({storage,panel,inner,restart,stopNetwork,edited:dialogTest,
                          attach:stop=>w.__qaMod.attachPrivateSession(panel,inner,1,stop)});
                        proc=await Subprocess.call({command:tor,arguments:['-f',config,'--defaults-torrc',config,
                          '--DataDirectory',data,'--DisableNetwork','1','--SocksPort','0','--ControlPort','0',
                          '--__OwningControllerProcess',String(Services.appinfo.processID),'--Log','err stdout'],stderr:'pipe'});
                        const drain=async stream=>{while(await stream.readString()){}};
                        done=Promise.all([proc.wait(),drain(proc.stdout),drain(proc.stderr)]).then(()=>{ended=true;});
                        w.__qaVerify=async()=>{
                          const before=ended;
                          try{
                            if(!before || !await check())return false;
                            if(restart||dialogTest)return true;
                            const {rotateStoredPassword}=ChromeUtils.importESModule("resource://altnet-qa/PasswordRotation.sys.mjs");
                            const guard=()=>{
                              if(!ended || !panel.isConnected || panel.browsingContext.currentWindowGlobal.innerWindowId!==inner)
                                throw Error("owner lost");
                            };
                            const ask=stage=>stage==="current"?"synthetic-windows-qa-only-81":"synthetic-windows-replacement-82";
                            return await rotateStoredPassword({db:storage,expected:1,guard,ask,failedRollback:()=>{throw Error("rollback failed");}})==="changed";
                          }finally{storage.close();}
                        };
                        await new Promise(resolve=>timers.setTimeout(resolve,1250));
                        if(ended)throw Error("Tor startup failed");
                        w.__qaResult=null;panel.messageManager.sendAsyncMessage("Qa:Run",{owned:true,close:true,restart,edited:dialogTest});
                        return true;
                      })();
                    '''
                    assert script(launch,fixture,str(tor),str(tor_data),str(config),restart,dialog_test)
                    after=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'lock IPC')
                    assert after==dict(policy=expected,blocked=True)
                    assert script("return Services.wm.getMostRecentWindow('navigator:browser').__qaVerify();")
                    for op in ((['login'] if restart else ['login','edit','password']) if dialog_test else []):
                        edit=op=='edit'
                        login=op=='login'
                        assert script(r'''
                          const w=Services.wm.getMostRecentWindow("navigator:browser");
                          const [edit,login,restart]=arguments,answers=["synthetic-windows-qa-only-81"];
                          if(!edit)answers.push("synthetic-windows-replacement-82","synthetic-windows-replacement-82");
                          w.__passwordCount=0;w.__qaResult=null;
                          const observer=dialog=>{
                            if(dialog.document.documentURI!=="chrome://global/content/commonDialog.xhtml")return;
                            const input=dialog.document.getElementById("password1Textbox");
                            if(!input || dialog.Dialog?.args?.title!==(edit?"AltNet · Подтверждение изменений":"AltNet · Изменение пароля"))return;
                            const answer=answers.shift();
                            dialog.setTimeout(()=>{
                              if(!answer)return;
                              input.value=answer;
                              w.__passwordCount++;
                              dialog.document.getElementById("commonDialog").acceptDialog();
                            },200);
                            if(!answers.length)Services.obs.removeObserver(observer,"common-dialog-loaded");
                          };
                          if(!login)Services.obs.addObserver(observer,"common-dialog-loaded");
                          w.__qaPanel.messageManager.sendAsyncMessage('Qa:Run',{owned:true,dialog:true,edit,login,restart});
                          return true;
                        ''',edit,login,restart)
                        ready=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'test button')
                        if ready!={'ready':True}:raise RuntimeError('Test button unavailable: '+str(ready.get('error',''))[:100])
                        script("Services.wm.getMostRecentWindow('navigator:browser').__qaResult=null;")
                        c.call("Marionette:SetContext",{"value":"content"})
                        for handle in c.call("WebDriver:GetWindowHandles"):
                            c.call("WebDriver:SwitchToWindow",{"handle":handle})
                            if c.call("WebDriver:GetCurrentURL")["value"]=="resource://altnet-workspace/index.html":break
                        else:raise RuntimeError("QA panel not found")
                        button=c.call("WebDriver:FindElement",{"using":"css selector","value":"#qa-password"})["value"][clientmod["ELEMENT"]]
                        c.call("WebDriver:ElementClick",{"id":button})
                        time.sleep(5)
                        c.call("Marionette:SetContext",{"value":"chrome"})
                        response=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'password dialog')
                        count=script("return Services.wm.getMostRecentWindow('navigator:browser').__passwordCount;")
                        if response!={'answer':'changed','refused':True} or count!=(0 if login else 1 if edit else 3):
                            kind=response.get('answer')
                            if kind not in ('changed','rejected','cancelled','invalid','mismatch','unavailable'):kind='driver'
                            raise RuntimeError(f"Native {op} {kind}, activation check {response.get('refused') is True}, prompts {count}")
                    checks=dict(isolatedProfile=True,ownedOfflineTorExitedBeforeReply=True,oldClaimRevoked=True,
                        wrongPasswordRejected=True,realAccountIPC=True,savedSecretVerified=True,legacyWriteBlocked=True,
                        syntheticAccount=True,internet=False,realPasswordDialogTested=dialog_test,productModified=False,
                        reopenedInNewProcess=restart,fixtureSha256=hashlib.sha256(fixture.encode()).hexdigest(),
                        newPasswordOpenedSameSecret=restart,previousPasswordRefused=restart,
                        protectedRenamePersisted=restart and dialog_test,
                        automaticVaultOnBothLogins=restart and dialog_test,
                        rotationModuleSha256=hashlib.sha256(rotation).hexdigest())
                elif restart:
                    assert result=={'policy':dict(profile='fast',panic=True,revision=1,sessionLocked=True),'revision':1}
                    assert native_profile=='fast'
                    checks['reopenedInNewProcess']=True
                else:
                    assert result['earlyBlocked'] is True and result['unchanged'] is True
                    assert result['domProfile']=='fast' and result['domPanic']=='1' and native_profile=='fast'
                    assert result['policy']==dict(profile='fast',panic=True,revision=1,sessionLocked=True)
                    assert all(result[name] is True for name in ('locked','panicBlocked','noGestureBlocked','stable'))
                    checks={'windowsGecko':True,'realAccountRecordsFrame':True,'realAccountIPC':True,
                        'isolatedProfile':True,'syntheticRecords':True,'nativeProfileMatches':True,'preservesLegacy':True,
                        'earlyWriteBlocked':True,'panicBlockedWrite':True,'noGestureBlocked':True,'sessionLocked':True,
                        'torTested':False,'realTorSecretGateTested':False,'realPasswordDialogTested':False,
                        'productModified':False}
                try:c.call('Marionette:Quit',{'flags':['eAttemptQuit']})
                except (OSError,RuntimeError):pass
            assert process.wait(timeout=45)==0
            if owned:
                raw=(profile/'altnet-workspace.sqlite').read_bytes()
                assert all(value not in raw for value in (b'synthetic-locked-windows-check-81',b'synthetic-windows-qa-only-81',b'synthetic-windows-replacement-82'))
                checks['noTestSecretInMainDb']=True
finally:
    if process and process.poll() is None:
        process.terminate()
        try:process.wait(timeout=15)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=15)
    if root.exists():
        if root.is_symlink() or root.resolve().parent!=TMP:raise RuntimeError('Unsafe QA cleanup target')
        try:created=manifest(root)
        except PermissionError:created={'error':'some files still held by test process'}
        for attempt in range(30):
            try:shutil.rmtree(root);break
            except PermissionError:
                if attempt==29:print('Disposable QA files remain:',root,flush=True)
                else:time.sleep(.1)
    cleaned=not root.exists()
    for path,before in hashes.items():
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==before,'QA source unexpectedly changed'
    source_build_after=manifest(BROWSER.parent)
    assert source_build_after==source_build_before,'QA browser source unexpectedly changed'
    report={'schema':'altnet-windows-account-frame-qa-v1','checks':checks,'qaRoot':str(root),
        'createdFilesSha256':created,'cleanupComplete':cleaned,'sourceFilesSha256':hashes,
        'sourceBuildBeforeSha256':source_build_before,'sourceBuildAfterSha256':source_build_after}
    destination=REPORTS/(root.name+'.json')
    with destination.open('x',encoding='utf-8') as out:json.dump(report,out,ensure_ascii=False,indent=2)
    print(json.dumps({'report':str(destination),'checks':checks,'cleanupComplete':cleaned,
        'sourceBuildFiles':len(source_build_before),'createdFiles':len(created)},ensure_ascii=False),flush=True)
