"""Isolated Linux frame/IPC with owned Tor QA on node2; never uses a real profile."""
import hashlib,json,runpy,sys
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
WORK=QA.parent
shared=runpy.run_path(str(REPO/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
Stage=shared['Stage'];GeckoGuest=shared['GeckoGuest'];assert_no_stage_processes=shared['assert_no_stage_processes'];sha=shared['sha']
OVERLAY=QA/'overlay-native-gate-linux-ui-3'
PATHS={name:REPO/'tests'/name for name in ('ubuntu-native-tor-gate-ui-guest.py','tor-live-ack-child.experimental.py','ubuntu-workspace.py','tor-native-ui.py')}
PATHS.update({name:OVERLAY/name for name in ('omni.ja','contact_air.py','contact_sync.py')})
PATHS.update({name:REPO/'browser/tor-browser/native'/name for name in ('TorChildControl.experimental.mjs','TorChildOwner.experimental.mjs','TorChildGeckoAdapter.experimental.mjs')})
PATHS.update({name:REPO/'browser/tor-browser/linux'/name for name in ('anonymous_tor_session.py','anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py')})
PATHS.update({name:REPO/'scripts'/name for name in ('bridge_tor.py','site_onion.py','bridge_route.py')})
PATHS['linux-security-ui-fixture.js']=QA/'linux-security-ui-fixture-v1.js'
PATHS['gecko-fixture-gate.js']=QA/'gate-source-qa-4/gecko-fixture-gate.js'
EXPECTED={
 'ubuntu-native-tor-gate-ui-guest.py':'85d88b91b788f4d8a69eb10695d746f6264ae0321e98388eb238ad94ee540a3d',
 'tor-live-ack-child.experimental.py':'9b024eb168ec6075782b69b7cda68940ce531d8fdd97a3f93202e337cde9f699',
 'TorChildControl.experimental.mjs':'252ac2de05e082518130b7ef1cc42491f3f1e92d74e5de690861a31b4352179b',
 'TorChildOwner.experimental.mjs':'282172817a7e66f01f17344e75f677edf998b919e4f42e6f14ea54aae9a43a58',
 'TorChildGeckoAdapter.experimental.mjs':'1c6fc74e90686196d150756f3b416eada71d2d8d235dc3b3a5262f845250ce98',
 'linux-security-ui-fixture.js':'fe159de4016a0c20a97c9757c6a6a3ecd3cb47e8ffc773be47ca991fc26ea395',
 'omni.ja':'123e585ebf7b838e0d7dddfcc50608544d51dc67e022cd629735baf9dca36ee9',
 'contact_air.py':'3587c620d7c61f6542e0abe137eacee273260cd69144ba8177056bbdb61a61e4',
 'contact_sync.py':'82d6c6e1b22392523e6d0394da554b5dd4104497920bce7b0813ee644877d708',
 'gecko-fixture-gate.js':'d19e53d5c65e74ea21978e3dcf16b6a3f302dc2b39ccc0a9b3567d2cf768e874',
}
PREVIOUS=QA/'gecko-python-private-tor-node2-1.json'
OLD_NAMES=('ubuntu-workspace.py','tor-native-ui.py','anonymous_tor_session.py','anonymous_tor_credentials.py','anonymous_personal_onion.py','anonymous_reputation_transport.py','bridge_tor.py','site_onion.py','bridge_route.py')
def same_inputs():
 data=json.loads(PREVIOUS.read_text(encoding='utf-8'))
 manifest=QA/'linux-security-ui-source-manifest-v1.json'
 if sha(manifest)!='290699d43eef1cefc4c17f5bba3b4d73592765f480a076baafc0cfcbc385cef5':return False
 m=json.loads(manifest.read_text(encoding='utf-8'));ui=REPO/'ui/altnet-ui'
 return bool(m.get('testOnly') and sha(PATHS['linux-security-ui-fixture.js'])==m['bundle_sha256'] and all((ui/k).is_file() and sha(ui/k)==v for k,v in m['input_sha256'].items()) and data.get('accepted') is True and all(sha(PATHS[n])==data['sourceSha256'][n] for n in OLD_NAMES))

def main():
 if len(sys.argv)!=2:raise ValueError('output path required')
 out=Path(sys.argv[1]);assert not out.exists() and out.parent.is_dir()
 if not same_inputs():raise RuntimeError('QA source manifest mismatch')
 overlay=json.loads((OVERLAY/'manifest.json').read_text(encoding='utf-8'))
 if not overlay.get('testOnly') or overlay.get('installed') or any(sha(OVERLAY/name)!=digest for name,digest in overlay['files'].items()):raise RuntimeError('invalid overlay')
 snapshots={name:p.read_bytes() for name,p in PATHS.items()};source_sha={name:hashlib.sha256(data).hexdigest() for name,data in snapshots.items()}
 if any(source_sha.get(name)!=digest for name,digest in EXPECTED.items()):raise RuntimeError('QA snapshot mismatch')
 result={'schema':'altnet-gecko-ui-owned-tor-gate-node2-qa-v1','accepted':False,'cleanup':False,'testOnly':True,'userProfile':False,'systemTorChanged':False,'syntheticVaultAndDialog':True,'sourceSha256':source_sha}
 helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 if sha(helper['MESH'])!=helper['MESH_SHA']:raise RuntimeError('SSH helper changed')
 configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'));sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
 client=None;stage=None;guest=None
 try:
  client=sshclass({**configs['node2'],'authTimeout':45,'bannerTimeout':60},None)
  stage=Stage.__new__(Stage);stage.__init__('node2',client,snapshots)
  guest=GeckoGuest.__new__(GeckoGuest);guest.__init__(stage,'ubuntu-native-tor-gate-ui-guest.py')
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
  if isinstance(row,dict) and row.get('status')=='failed' and row.get('phase') in ('fixture','fixture-create','merge'):result['diagnostic']={k:row.get(k) for k in ('phase','resultType','recordType','hasVault','vaultLength','errorName','marker')}
  required=('realGecko','realLinuxFrameAndIPC','syntheticVault','accountWriteBlockedWithSecret','asyncProfileBarrier','panicBarrier','realTor','ownedTorExitedBeforeProfileAck','uiAdapterUsesActualFrame','sessionLockedAfterChange')
  forbidden=('userDataTouched','realNativeDialog','productEnabled')
  if not isinstance(row,dict) or not all(row.get(k) is True for k in required) or not all(row.get(k) is False for k in forbidden):raise RuntimeError('QA owned Tor gate incomplete')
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
