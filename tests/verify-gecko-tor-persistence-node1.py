"""Isolated two-Gecko persistence QA on node1; never uses a real profile."""
import hashlib,json,runpy,sys
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
WORK=QA.parent
shared=runpy.run_path(str(REPO/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
Stage=shared['Stage'];GeckoGuest=shared['GeckoGuest'];assert_no_stage_processes=shared['assert_no_stage_processes'];sha=shared['sha']
OVERLAY=shared['OVERLAY']
PATHS={name:REPO/'tests'/name for name in ('ubuntu-gecko-tor-persistence-guest.py','ubuntu-workspace.py','tor-native-ui.py')}
PATHS.update({name:OVERLAY/name for name in ('omni.ja','contact_air.py','contact_sync.py')})
PATHS.update({'gecko-tor-persistence-fixture.js':QA/'gecko-tor-persistence-fixture-v1.js',
              'gecko-tor-sender-separate.js':QA/'gecko-tor-sender-separate-v2.js'})
EXPECTED={
 'ubuntu-gecko-tor-persistence-guest.py':'9ae485e75cf50226dce6208141715cc2fed97ac6760945a749e130a9b04ff2a9',
 'gecko-tor-persistence-fixture.js':'58a8bd5d09e6e7527dc80f990f18e8072c6eb417761185041eda0681b709c9b8',
 'gecko-tor-sender-separate.js':'9ec0291c9403c0fa7a24286df79d39fcacc0c62deabd8d45812d3ab22bb06b2e',
}
MANIFESTS=[(QA/'gecko-tor-persistence-source-manifest-v1.json','faf58c68a5021fbfe4b63d5a2f8419801f6020fc7cdf564bc4c5b1f106cff685','gecko-tor-persistence-fixture.js'),
 (QA/'gecko-tor-sender-source-manifest-v2.json','d532a4052a6e09cc26b1abab211d27157f9375b17573ef84da64f44d5a6aa09b','gecko-tor-sender-separate.js')]
def same_inputs():
 ui=REPO/'ui/altnet-ui'
 for manifest,expected,bundle in MANIFESTS:
  if sha(manifest)!=expected:return False
  value=json.loads(manifest.read_text(encoding='utf-8'))
  if not value.get('testOnly') or sha(PATHS[bundle])!=value['bundle_sha256']:return False
  if any(not (ui/name).is_file() or sha(ui/name)!=digest for name,digest in value['input_sha256'].items()):return False
 return True

def main():
 if len(sys.argv)!=2:raise ValueError('output path required')
 out=Path(sys.argv[1]);assert not out.exists() and out.parent.is_dir()
 if not same_inputs():raise RuntimeError('QA source manifest mismatch')
 overlay=json.loads((OVERLAY/'manifest.json').read_text(encoding='utf-8'))
 if not overlay.get('testOnly') or overlay.get('installed') or any(sha(OVERLAY/name)!=digest for name,digest in overlay['files'].items()):raise RuntimeError('invalid overlay')
 snapshots={name:p.read_bytes() for name,p in PATHS.items()};source_sha={name:hashlib.sha256(data).hexdigest() for name,data in snapshots.items()}
 if any(source_sha.get(name)!=digest for name,digest in EXPECTED.items()):raise RuntimeError('QA snapshot mismatch')
 result={'schema':'altnet-gecko-tor-persistence-node1-qa-v1','accepted':False,'cleanup':False,'testOnly':True,'userProfile':False,'systemTorChanged':False,'transportSimulated':True,'sourceSha256':source_sha}
 helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 if sha(helper['MESH'])!=helper['MESH_SHA']:raise RuntimeError('SSH helper changed')
 configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'));sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
 client=None;stage=None;guest=None
 try:
  client=sshclass({**configs['node1'],'authTimeout':45,'bannerTimeout':60},None)
  stage=Stage.__new__(Stage);stage.__init__('node1',client,snapshots)
  guest=GeckoGuest.__new__(GeckoGuest);guest.__init__(stage,'ubuntu-gecko-tor-persistence-guest.py')
  raw=guest.stdout.readline()
  if not raw or len(raw)>16384:raise RuntimeError('QA guest terminated')
  row=json.loads(raw)
  required=('testOnly','tmpfsOnly','syntheticIdentities','transportSimulated','firstGeckoExited','secondGeckoExited','sameIdentity','twoSignedStatements','storedIntrosReadable','sameSyntheticPassword','wrongPasswordRejected','sensitiveRecordsEncrypted')
  if not isinstance(row,dict) or not all(row.get(k) is True for k in required) or row.get('productEnabled') is not False or row.get('userProfile') is not False or row.get('sqliteFileFullyEncrypted') is not False:raise RuntimeError('QA persistence incomplete')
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
