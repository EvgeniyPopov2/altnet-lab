"""Isolated two-Gecko transfer QA on node1; never uses a real profile."""
import hashlib,json,runpy,sys
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
WORK=QA.parent
shared=runpy.run_path(str(REPO/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
Stage=shared['Stage'];GeckoGuest=shared['GeckoGuest'];assert_no_stage_processes=shared['assert_no_stage_processes'];sha=shared['sha']
OVERLAY=shared['OVERLAY']
PATHS={name:REPO/'tests'/name for name in ('ubuntu-gecko-native-transfer-guest.py','ubuntu-workspace.py','tor-native-ui.py')}
PATHS.update({name:OVERLAY/name for name in ('omni.ja','contact_air.py','contact_sync.py')})
PATHS.update({'gecko-native-transfer-fixture.js':QA/'gecko-native-transfer-fixture-v2.js'})
EXPECTED={
 'ubuntu-gecko-native-transfer-guest.py':'d02940b6fa9ced65e0917ef54d4b1fb179cf4312636076db24de3b341a562062',
 'gecko-native-transfer-fixture.js':'f41f474e68b6b85c49c59296c3f9f8e2d9add9d1072966facdb40c5214b41544',
}
MANIFEST=QA/'gecko-native-transfer-source-manifest-v2.json'
def same_inputs():
 if sha(MANIFEST)!='e161688b46c31bc20d4a2db9df5417bcb780ac57c46bc342ab964258d69aa711':return False
 value=json.loads(MANIFEST.read_text(encoding='utf-8'));ui=REPO/'ui/altnet-ui'
 return bool(value.get('testOnly') and sha(PATHS['gecko-native-transfer-fixture.js'])==value['bundle_sha256'] and all((ui/name).is_file() and sha(ui/name)==digest for name,digest in value['input_sha256'].items()))

def main():
 if len(sys.argv)!=2:raise ValueError('output path required')
 out=Path(sys.argv[1]);assert not out.exists() and out.parent.is_dir()
 if not same_inputs():raise RuntimeError('QA source manifest mismatch')
 overlay=json.loads((OVERLAY/'manifest.json').read_text(encoding='utf-8'))
 if not overlay.get('testOnly') or overlay.get('installed') or any(sha(OVERLAY/name)!=digest for name,digest in overlay['files'].items()):raise RuntimeError('invalid overlay')
 snapshots={name:p.read_bytes() for name,p in PATHS.items()};source_sha={name:hashlib.sha256(data).hexdigest() for name,data in snapshots.items()}
 if any(source_sha.get(name)!=digest for name,digest in EXPECTED.items()):raise RuntimeError('QA snapshot mismatch')
 result={'schema':'altnet-gecko-native-transfer-node1-qa-v1','accepted':False,'cleanup':False,'testOnly':True,'userProfile':False,'systemTorChanged':False,'crossDeviceEnrollmentTested':False,'sourceSha256':source_sha}
 helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 if sha(helper['MESH'])!=helper['MESH_SHA']:raise RuntimeError('SSH helper changed')
 configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'));sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
 client=None;stage=None;guest=None
 try:
  client=sshclass({**configs['node1'],'authTimeout':45,'bannerTimeout':60},None)
  stage=Stage.__new__(Stage);stage.__init__('node1',client,snapshots)
  guest=GeckoGuest.__new__(GeckoGuest);guest.__init__(stage,'ubuntu-gecko-native-transfer-guest.py')
  raw=guest.stdout.readline()
  if not raw or len(raw)>16384:raise RuntimeError('QA guest terminated')
  row=json.loads(raw)
  required=('testOnly','sameDeviceQaOnly','firstGeckoExited','secondGeckoExited','archiveEncrypted','sourceAndTargetSynthetic','tmpfsOnly','sourceFileHashUnchanged','wrongPasswordRejected','corruptionRejected','revocationRolledBack','sourceUnchanged','noOverwrite','atomicImport','sameIdentity','torSecretReadable')
  forbidden=('crossDeviceEnrollmentTested','sqliteFileFullyEncrypted','realUserProfile','productEnabled')
  if not isinstance(row,dict) or not all(row.get(k) is True for k in required) or not all(row.get(k) is False for k in forbidden):raise RuntimeError('QA transfer incomplete')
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
