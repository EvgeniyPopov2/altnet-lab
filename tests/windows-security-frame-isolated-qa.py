"""QA-only Windows native security context through a real Gecko frame/IPC.

No installed application or existing profile is modified; no Tor or network
traffic is tested. The stop callback and account records are synthetic. All
generated files and the disposable browser profile stay on H:.
"""
import json
import hashlib
import base64
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import tempfile
import time
import zipfile

REPO=Path(__file__).resolve().parents[1]
TMP=Path('H:/CodexData/Temp').resolve(strict=True)
BROWSER=Path('H:/CodexData/Projects/AltNet-Browser/bundle-unsigned-experimental-20261125/unpacked/Browser/firefox.exe')
REPORTS=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
assert BROWSER.is_file() and TMP.is_dir() and not TMP.is_symlink()
assert REPORTS.is_dir() and not REPORTS.is_symlink()
clientmod=runpy.run_path(str(REPO/'tests/tor-native-ui.py'))
Client,receive,wait=(clientmod[k] for k in ('Client','receive','wait_for'))
root=Path(tempfile.mkdtemp(prefix='altnet-windows-context-qa-',dir=TMP))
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
sources=[BROWSER,BROWSER.parent/'omni.ja',native/'WorkspaceRecords.sys.mjs',native/'AccountRecordsFrame.js',native/'WindowsSecurityContext.experimental.mjs']
hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
workspace=(native/'WorkspaceRecords.sys.mjs').read_text(encoding='utf-8')
workspace=workspace.replace('moz-src:///browser/components/abouttor/VoiceSession.sys.mjs','resource://altnet-qa/VoiceSession.sys.mjs')
workspace=workspace.replace('const BUCKETS =',r'''import {createWindowsSecurityContext} from "resource://altnet-qa/WindowsSecurityContext.experimental.mjs";
let qaContext=null,qaStop=null;
export function installQaWindowsContext(panel,stopTor) {
  if(Services.appinfo.OS!=="WINNT" || qaContext || !panel?.isConnected || typeof stopTor!=="function")throw Error("QA unavailable");
  const db=localDatabase();
  db.executeSimpleSQL("CREATE TABLE qa_windows_security (slot INTEGER PRIMARY KEY CHECK(slot=1),revision INTEGER NOT NULL,profile TEXT NOT NULL,panic INTEGER NOT NULL,session_locked INTEGER NOT NULL)");
  db.executeSimpleSQL("INSERT INTO qa_windows_security VALUES(1,0,'anon',0,0)");
  const read=()=>{const s=db.createStatement("SELECT revision,profile,panic,session_locked FROM qa_windows_security WHERE slot=1");
    try {if(!s.executeStep())throw Error("missing context");return {revision:s.row.revision,profile:s.row.profile,panic:s.row.panic===1,sessionLocked:s.row.session_locked===1};}finally{s.finalize();}};
  const valid=(owner,inner)=>owner===panel && panel.isConnected && panel.browsingContext?.top===panel.browsingContext &&
    panel.browsingContext?.currentWindowGlobal?.innerWindowId===inner &&
    panel.browsingContext.currentWindowGlobal.documentPrincipal.originNoSuffix==='resource://altnet-workspace';
  const compareAndSet=(old,next,guard)=>{db.executeSimpleSQL("BEGIN IMMEDIATE");let active=true;
    try {const current=read();if(!guard() || current.revision!==old.revision || current.profile!==old.profile || current.panic!==old.panic || current.sessionLocked!==old.sessionLocked)throw Error("changed");
      const s=db.createStatement("UPDATE qa_windows_security SET revision=:revision,profile=:profile,panic=:panic,session_locked=:locked WHERE slot=1 AND revision=:old");
      try{s.params.revision=next.revision;s.params.profile=next.profile;s.params.panic=next.panic?1:0;s.params.locked=next.sessionLocked?1:0;s.params.old=old.revision;s.execute();}finally{s.finalize();}
      if(db.affectedRows!==1 || !guard())throw Error("changed");db.executeSimpleSQL("COMMIT");active=false;return true;
    }catch(error){if(active)try{db.executeSimpleSQL("ROLLBACK");}catch{}throw error;}};
  qaStop=stopTor;qaContext=createWindowsSecurityContext({read,compareAndSet,stopTor,isOwner:valid});return true;
}
const BUCKETS =''',1)
workspace=workspace.replace('  const receive = msg => {\n    const bc = panel.browsingContext',
                            '  const receive = async msg => {\n    const bc = panel.browsingContext',1)
workspace=workspace.replace('      const [value] = accountOperation([{op,key:"current",value:{expected,next}}]);\n      reply = {id,inner,ok:true,value};',r'''      let value;
      if(op==='qa-context-read') {if(!qaContext)throw Error('native state missing');value=qaContext.snapshot(panel,inner);}
      else if(op==='qa-context-change') {if(!qaContext)throw Error('native state missing');value=await qaContext.change(panel,inner,qaContext.snapshot(panel,inner).revision,next);}
      else if(op==='qa-context-lock') {if(!qaContext)throw Error('native state missing');qaContext.revoke();await qaStop();value=true;}
      else {if(op==='put'){if(!qaContext)throw Error('native state missing');qaContext.snapshot(panel,inner);}
        [value]=accountOperation([{op,key:'current',value:{expected,next}}]);}
      reply = {id,inner,ok:true,value};''',1)
frame_text=(native/'AccountRecordsFrame.js').read_text(encoding='utf-8')
frame_text=frame_text.replace('    Object.defineProperty(page, "altNetAccount",',r'''    Cu.exportFunction((op,next) => {
      if(!['read','change','lock'].includes(op))throw new Error('Unsupported QA operation');
      return call('qa-context-'+op,undefined,next);
    }, api, {defineAs:'qaSecurity'});
    Object.defineProperty(page, "altNetAccount",''',1)
assert 'installQaWindowsContext' in workspace and "op==='qa-context-read'" in workspace and "defineAs:'qaSecurity'" in frame_text
frame_source=frame_text.encode('utf-8')
frame_url='data:application/javascript;base64,'+base64.b64encode(frame_source).decode('ascii')
workspace=workspace.replace('moz-src:///browser/components/abouttor/AccountRecordsFrame.js',frame_url)
(qa/'WorkspaceRecords.sys.mjs').write_text(workspace,encoding='utf-8')
for name in ('AccountRecordsFrame.js','VoiceSession.sys.mjs','WindowsSecurityContext.experimental.mjs'):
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
process=None
try:
    with (root/'firefox.log').open('wb') as log:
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
                  const row={revision:1,vault:'a.b.c.d.e',book:'f.g.h.i.j'};
                  if(msg.data.phase==='missing') {
                    p.localStorage.setItem('altnet.profile.v1','fast');p.localStorage.setItem('altnet.panic.v1','1');
                    let readRejected=false,writeRejected=false;
                    try{await a.qaSecurity('read');}catch{readRejected=true;}
                    try{await a.write(0,row);}catch{writeRejected=true;}
                    result={readRejected,writeRejected};
                  } else {
                    const initial=await a.qaSecurity('read');
                    const inserted=await a.write(0,row);
                    const fast=await a.qaSecurity('change',{profile:'fast',panic:false});
                    const panic=await a.qaSecurity('change',{profile:'anon',panic:true});
                    const observed=await a.qaSecurity('read');
                    const locked=await a.qaSecurity('lock');
                    let readRejected=false,writeRejected=false,changeRejected=false;
                    try{await a.qaSecurity('read');}catch{readRejected=true;}
                    try{await a.write(1,{...row,revision:2});}catch{writeRejected=true;}
                    try{await a.qaSecurity('change',{profile:'fast',panic:false});}catch{changeRejected=true;}
                    result={initial,inserted,fast,panic,observed,locked,readRejected,writeRejected,changeRejected};
                  }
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
            script("Services.wm.getMostRecentWindow('navigator:browser').__qaPanel.messageManager.sendAsyncMessage('Qa:Run',{phase:'missing'});")
            missing=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'missing native context')
            assert missing=={'readRejected':True,'writeRejected':True},missing
            script("const w=Services.wm.getMostRecentWindow('navigator:browser'); w.__qaResult=null; w.__qaMod.installQaWindowsContext(w.__qaPanel,async()=>{}); w.__qaPanel.messageManager.sendAsyncMessage('Qa:Run',{phase:'ready'});")
            result=wait(lambda:script("return Services.wm.getMostRecentWindow('navigator:browser').__qaResult || null;"),'actual account context IPC')
            if 'error' in result:
                log.flush()
                tail=(root/'firefox.log').read_text(encoding='utf-8',errors='replace')[-6000:]
                raise RuntimeError('Frame setup failed: '+repr(result)+'; isolated Gecko log: '+tail)
            assert result['initial']=={'revision':0,'profile':'anon','panic':False,'sessionLocked':False} and result['inserted'] is True
            assert result['fast']=={'revision':1,'profile':'fast','panic':False,'sessionLocked':True}
            assert result['panic']=={'revision':2,'profile':'anon','panic':True,'sessionLocked':True} and result['observed']==result['panic']
            assert all(result[key] is True for key in ('locked','readRejected','writeRejected','changeRejected'))
            checks={'windowsGecko':True,'realAccountRecordsFrameWithTestOnlyMethods':True,'realAccountIPC':True,
                'isolatedProfile':True,'syntheticRecords':True,'missingNativeFailClosed':True,
                'nativeContextSwitch':True,'nativePanicSwitch':True,'lockedContextRejectsWrites':True,
                'torTested':False,'realTorSecretGateTested':False,'realPasswordDialogTested':False,
                'productModified':False}
            try:c.call('Marionette:Quit',{'flags':['eAttemptQuit']})
            except (OSError,RuntimeError):pass
        process.wait(timeout=45)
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
    report={'schema':'altnet-windows-security-frame-qa-v1','checks':checks,'qaRoot':str(root),
        'createdFilesSha256':created,'cleanupComplete':cleaned,'sourceFilesSha256':hashes,
        'sourceBuildBeforeSha256':source_build_before,'sourceBuildAfterSha256':source_build_after}
    destination=REPORTS/(root.name+'.json')
    with destination.open('x',encoding='utf-8') as out:json.dump(report,out,ensure_ascii=False,indent=2)
    print(json.dumps({'report':str(destination),'checks':checks,'cleanupComplete':cleaned,
        'sourceBuildFiles':len(source_build_before),'createdFiles':len(created)},ensure_ascii=False),flush=True)
