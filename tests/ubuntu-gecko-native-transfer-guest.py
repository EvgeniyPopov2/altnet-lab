"""Synthetic same-device transfer, two Gecko processes, no real profiles.
The archive is encrypted; SQLite metadata is not fully encrypted. No network.
"""
import hashlib,json,os,runpy,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parent
workspace=runpy.run_path(str(root/'ubuntu-workspace.py'))
bundle=(root/'gecko-native-transfer-fixture.js').read_text(encoding='utf-8')
common=r'''
const w=Services.wm.getMostRecentWindow('navigator:browser');
const s=Cu.Sandbox(Services.scriptSecurityManager.getSystemPrincipal(),{wantGlobalProperties:['crypto','TextEncoder','TextDecoder']});
s.Services=Services;s.setTimeout=w.setTimeout.bind(w);s.clearTimeout=w.clearTimeout.bind(w);s.AbortController=w.AbortController;s.AbortSignal=w.AbortSignal;
s.atob=w.atob.bind(w);s.btoa=w.btoa.bind(w);s.console=Object.freeze({log(){},info(){},warn(){},error(){},debug(){}});
const fixture=Cu.evalInSandbox(arguments[0]+'\nAltNativeTransferFixture;',s,'1.8','resource://gre/modules/qa-native-transfer.js',1);
const file=path=>{const f=Components.classes['@mozilla.org/file/local;1'].createInstance(Components.interfaces.nsIFile);f.initWithPath(path);return f;};
'''
first="return (async()=>{"+common+r'''
const source=Services.storage.openDatabase(file(arguments[1]));
try{return {...await fixture.makeTransfer(source),pid:Services.appinfo.processID};}finally{source.close();}
})();'''
second="return (async()=>{"+common+r'''
const source=Services.storage.openDatabase(file(arguments[1])),target=Services.storage.openDatabase(file(arguments[2]));let result;
try{result=await fixture.importTransfer(source,target,arguments[3],arguments[4],arguments[5]);}finally{source.close();target.close();}
const reopened=Services.storage.openDatabase(file(arguments[2]));
try{return {...result,...await fixture.verifyReopen(reopened,arguments[5]),pid:Services.appinfo.processID};}finally{reopened.close();}
})();'''
phase='setup'
try:
 base=Path(sys.argv[1]).resolve();assert str(base).startswith('/dev/shm/altnet-gecko-') and base.is_dir()
 with tempfile.TemporaryDirectory(prefix='native-transfer-',dir=base) as tmp:
  tmp=Path(tmp);source=tmp/'source.sqlite';target=tmp/'target.sqlite';archive=tmp/'transfer.jwe';p1=tmp/'profile1';p1.mkdir(mode=0o700)
  phase='first-gecko'
  with workspace['session'](p1,executable=sys.argv[2],headless=True,require_tor_status=False) as first_browser:
   first_browser.client.sock.settimeout(180);first_browser.client.call('WebDriver:SetTimeouts',{'script':170000})
   saved=first_browser.script(first,bundle,str(source))
  try:os.kill(saved['pid'],0)
  except ProcessLookupError:pass
  else:raise RuntimeError('first process remains')
  archive.write_text(saved['envelope'],encoding='ascii');os.chmod(archive,0o600)
  if b'private synthetic tor intro' in archive.read_bytes() or b'private synthetic tor intro' in source.read_bytes():raise RuntimeError('plaintext found')
  source_hash=hashlib.sha256(source.read_bytes()).digest()
  p2=tmp/'profile2';p2.mkdir(mode=0o700);phase='second-gecko'
  with workspace['session'](p2,executable=sys.argv[2],headless=True,require_tor_status=False) as second_browser:
   second_browser.client.sock.settimeout(180);second_browser.client.call('WebDriver:SetTimeouts',{'script':170000})
   result=second_browser.script(second,bundle,str(source),str(target),archive.read_text(encoding='ascii'),saved['key'],saved['identity'])
  required=('wrongPasswordRejected','corruptionRejected','revocationRolledBack','sourceUnchanged','noOverwrite','atomicImport','sameIdentity','torSecretReadable')
  if result.get('pid')==saved['pid'] or hashlib.sha256(source.read_bytes()).digest()!=source_hash or not all(result.get(k) is True for k in required):raise RuntimeError('verification failed')
  print(json.dumps({'testOnly':True,'sameDeviceQaOnly':True,'crossDeviceEnrollmentTested':False,'firstGeckoExited':True,'secondGeckoExited':True,
   'archiveEncrypted':True,'sqliteFileFullyEncrypted':False,'sourceAndTargetSynthetic':True,'tmpfsOnly':True,'realUserProfile':False,
   'productEnabled':False,'sourceFileHashUnchanged':True,**{k:True for k in required}},separators=(',',':')),flush=True)
except Exception:
 print(json.dumps({'status':'failed','testOnly':True,'phase':phase},separators=(',',':')),flush=True);sys.exit(1)
