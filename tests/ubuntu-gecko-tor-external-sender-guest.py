"""Disposable privileged Gecko sender. JSONL stdout contains public QA data only."""
import json, runpy, sys, tempfile
from pathlib import Path

root=Path(__file__).resolve().parent
workspace=runpy.run_path(str(root/'ubuntu-workspace.py'))
adapter=(root/'TorChildGeckoAdapter.experimental.mjs').read_text(encoding='utf-8')
bundle=(root/'gecko-tor-sender-external-driver.js').read_text(encoding='utf-8')
child=str((root/'external-tor-mtls-sender.experimental.py').resolve())

def get_message():
 line=sys.stdin.readline(65537)
 if not line or len(line)>65536:raise ValueError('bad input')
 value=json.loads(line)
 if not isinstance(value,dict):raise ValueError('bad input')
 return value

def emit(value):print(json.dumps(value,separators=(',',':'),ensure_ascii=True),flush=True)

initialize=r'''
const [source,bundle,path,card,device]=arguments;
return (async()=>{
 const w=Services.wm.getMostRecentWindow('navigator:browser');
 const {Subprocess}=ChromeUtils.importESModule('resource://gre/modules/Subprocess.sys.mjs');
 const timers=ChromeUtils.importESModule('resource://gre/modules/Timer.sys.mjs');
 const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
 s.Services=Services;s.Subprocess=Subprocess;s.setTimeout=timers.setTimeout;s.clearTimeout=timers.clearTimeout;
 s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);
 s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
 const code=source.replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';",'')
  .replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'')
  .replace('export const testGeckoTimers','const testGeckoTimers').replace('export async function spawnTestGeckoChild','async function spawnTestGeckoChild');
 const a=Cu.evalInSandbox(code+'\n({spawnTestGeckoChild,testGeckoTimers});',s,'1.8','resource://gre/modules/qa-child.js',1);
 const f=Cu.evalInSandbox(bundle+'\nAltTorSenderDriver;',s,'1.8','resource://gre/modules/qa-sender.js',1);
 const child=await a.spawnTestGeckoChild({script:path,verify:async p=>p===path});
 const driver=f.createSyntheticSenderDriver({child,recipientCard:card,recipientDevice:device,timers:a.testGeckoTimers});
 w.__altnetSyntheticSender={driver,child};return await driver.prepare();
})();
'''
step=r'''
const [action,input]=arguments;
return (async()=>{const v=Services.wm.getMostRecentWindow('navigator:browser').__altnetSyntheticSender;if(!v)throw Error('missing');
 if(action==='connect')return await v.driver.connect(input.onion,input.serverDER);
 if(action==='send')return await v.driver.send();
 if(action==='lock')return await v.driver.lock();throw Error('invalid');})();
'''
cleanup=r'''return (async()=>{const w=Services.wm.getMostRecentWindow('navigator:browser'),v=w.__altnetSyntheticSender;delete w.__altnetSyntheticSender;if(v){try{v.child.kill();await v.child.wait(10000);}catch{}}return true;})();'''
try:
 first=get_message()
 if set(first)!={'recipientCard','recipientDevice'}:raise ValueError('bad input')
 with tempfile.TemporaryDirectory(prefix='sender-gecko-',dir=sys.argv[1]) as tmp:
  with workspace['session'](Path(tmp),executable=sys.argv[2],headless=True,require_tor_status=False) as browser:
   browser.client.sock.settimeout(370);browser.client.call('WebDriver:SetTimeouts',{'script':360000})
   try:
    emit({'status':'prepared','peer':browser.script(initialize,adapter,bundle,child,first['recipientCard'],first['recipientDevice'])})
    for action in ('connect','send','lock'):
     request=get_message()
     if request.get('op')!=action:raise ValueError('bad order')
     if action=='connect':
      if set(request)!={'op','onion','serverDER'}:raise ValueError('bad endpoint')
      result=browser.script(step,action,{'onion':request['onion'],'serverDER':request['serverDER']})
     else:
      if set(request)!={'op'}:raise ValueError('bad action')
      result=browser.script(step,action,{})
     if result is not True:raise RuntimeError('unconfirmed')
     emit({'status':{'connect':'connected','send':'sent','lock':'closed'}[action]})
   finally:
    try:browser.script(cleanup)
    except Exception:pass
except Exception:
 emit({'status':'failed'})
 sys.exit(1)
