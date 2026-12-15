"""Isolated Linux frame/IPC with owned Tor QA on node2; never uses a real profile."""
import hashlib,json,runpy,sys
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
WORK=QA.parent
shared=runpy.run_path(str(REPO/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
Stage=shared['Stage'];GeckoGuest=shared['GeckoGuest'];assert_no_stage_processes=shared['assert_no_stage_processes'];sha=shared['sha']
OVERLAY=QA/'overlay-gecko-child-live-1'
PATHS={name:REPO/'tests'/name for name in ('ubuntu-gecko-unified-owner-diagnostic-guest.py','tor-live-ack-child.experimental.py','ubuntu-workspace.py','tor-native-ui.py')}
PATHS.update({name:OVERLAY/name for name in ('omni.ja','contact_air.py','contact_sync.py')})
PATHS.update({name:REPO/'browser/tor-browser/native'/name for name in ('TorChildControl.experimental.mjs','TorChildOwner.experimental.mjs','TorChildGeckoAdapter.experimental.mjs','LinuxUnifiedSecurityOwner.experimental.mjs')})
PATHS.update({name:REPO/'browser/tor-browser/linux'/name for name in ('anonymous_tor_session.py','anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py')})
PATHS.update({name:REPO/'scripts'/name for name in ('bridge_tor.py','site_onion.py','bridge_route.py')})
EXPECTED={
 'ubuntu-gecko-unified-owner-diagnostic-guest.py':'516f3de4c0e9b4c82af56f48dd9d94c8c17491fa8b393d4e4bf1e6e27f7ee56f',
 'tor-live-ack-child.experimental.py':'9b024eb168ec6075782b69b7cda68940ce531d8fdd97a3f93202e337cde9f699',
 'TorChildControl.experimental.mjs':'252ac2de05e082518130b7ef1cc42491f3f1e92d74e5de690861a31b4352179b',
 'TorChildOwner.experimental.mjs':'282172817a7e66f01f17344e75f677edf998b919e4f42e6f14ea54aae9a43a58',
 'TorChildGeckoAdapter.experimental.mjs':'1c6fc74e90686196d150756f3b416eada71d2d8d235dc3b3a5262f845250ce98',
 'omni.ja':'8266e52ad84f262ccc23d4cc249c11471488cd36f6c7049eec0c605af204d26c',
 'contact_air.py':'3587c620d7c61f6542e0abe137eacee273260cd69144ba8177056bbdb61a61e4',
 'contact_sync.py':'82d6c6e1b22392523e6d0394da554b5dd4104497920bce7b0813ee644877d708',
 'LinuxUnifiedSecurityOwner.experimental.mjs':'dc03a8154925b7fb6a7169192677d2e3c530f791c17f9287fd691097053227a7',
}
PREVIOUS=QA/'gecko-python-private-tor-node2-1.json'
OLD_NAMES=('ubuntu-workspace.py','tor-native-ui.py','anonymous_tor_session.py','anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py','bridge_tor.py','site_onion.py','bridge_route.py')
def same_inputs():
 data=json.loads(PREVIOUS.read_text(encoding='utf-8'))
 return data.get('accepted') is True and all(sha(PATHS[n])==data['sourceSha256'][n] for n in OLD_NAMES)

def main():
 if len(sys.argv)!=2:raise ValueError('output path required')
 out=Path(sys.argv[1]);assert not out.exists() and out.parent.is_dir()
 if not same_inputs():raise RuntimeError('QA source manifest mismatch')
 overlay=json.loads((OVERLAY/'manifest.json').read_text(encoding='utf-8'))
 if not overlay.get('testOnly') or overlay.get('installed') or any(sha(OVERLAY/name)!=digest for name,digest in overlay['files'].items()):raise RuntimeError('invalid overlay')
 snapshots={name:p.read_bytes() for name,p in PATHS.items()};source_sha={name:hashlib.sha256(data).hexdigest() for name,data in snapshots.items()}
 if any(source_sha.get(name)!=digest for name,digest in EXPECTED.items()):raise RuntimeError('QA snapshot mismatch')
 result={'schema':'altnet-gecko-unified-owner-node2-qa-v1','accepted':False,'cleanup':False,'testOnly':True,'userProfile':False,'systemTorChanged':False,'syntheticAccountState':True,'sourceSha256':source_sha}
 helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 if sha(helper['MESH'])!=helper['MESH_SHA']:raise RuntimeError('SSH helper changed')
 configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'));sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
 client=None;stage=None;guest=None
 try:
  client=sshclass({**configs['node2'],'authTimeout':45,'bannerTimeout':60},None)
  stage=Stage.__new__(Stage);stage.__init__('node2',client,snapshots)
  guest=GeckoGuest.__new__(GeckoGuest);guest.__init__(stage,'ubuntu-gecko-unified-owner-diagnostic-guest.py')
  raw=guest.stdout.readline()
  if not raw or len(raw)>16384:raise RuntimeError('QA guest terminated')
  try:row=json.loads(raw)
  except (ValueError,TypeError):
   line=raw.decode('utf-8','replace') if isinstance(raw,bytes) else raw
   markers=('Traceback','Warning','Error','PASS','dbus','xvfb','/dev/shm/','Gecko','SyntaxError','Permission denied')
   result['diagnostic']={'stdoutBytes':len(raw),'stdoutSha256':hashlib.sha256(raw if isinstance(raw,bytes) else raw.encode()).hexdigest(),'recognizedMarkers':[m for m in markers if m in line],'exitReady':guest.stdout.channel.exit_status_ready()}
   try:
    import re
    guest.stdout.channel.settimeout(20)
    tail=guest.stdout.read(8192);tail=tail.decode('utf-8','replace') if isinstance(tail,bytes) else tail
    frames=re.findall(r'File "([^"]+)", line ([0-9]+)',tail)
    result['diagnostic']['frames']=[{'file':Path(f).name,'line':int(n)} for f,n in frames]
    result['diagnostic']['exceptionTypes']=re.findall(r'(?m)^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Failure|Timeout))(?::|$)',tail)
   except Exception:result['diagnostic']['tailUnavailable']=True
   raise RuntimeError('QA non-JSON output')
  if isinstance(row,dict) and row.get('status')=='failed' and row.get('phase') in ('setup','sandbox','storage','contexts','tor','native-owner','foreign','first-close','last-close'):result['diagnostic']={k:row.get(k) for k in ('phase','resultType','recordType','hasVault','vaultLength','errorName','marker')}
  required=('realGecko','realOwnedTor','twoBrowserContexts','foreignOwnerIgnored','firstClosePreservedTor','lastCloseAwaitedTor','lockedRevisionCommitted','syntheticAccountState')
  forbidden=('twoTopLevelWindows','productEnabled','userProfile')
  if not isinstance(row,dict) or not all(row.get(k) is True for k in required) or not all(row.get(k) is False for k in forbidden):raise RuntimeError('QA unified owner incomplete')
  guest.finish();result['checks']=row
  result['inputsUnchanged']=same_inputs() and all(path.read_bytes()==snapshots[name] for name,path in PATHS.items())
  result['accepted']=result['inputsUnchanged']
 finally:
  clean=bool(guest and guest.closed)
  if guest and not guest.closed:
   try:
    if guest.stdin:guest.stdin.channel.close()
   except Exception:pass
  if clean:
   try:assert_no_stage_processes(client,[stage.directory,guest.profile])
   except Exception:clean=False
  if clean:
   try:guest.cleanup_profile();stage.cleanup()
   except Exception:clean=False
  if client:client.close()
  result['cleanup']=clean;result['accepted']=bool(result['accepted'] and clean)
  out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 if not result['accepted']:raise RuntimeError('QA incomplete')
if __name__=='__main__':main()
