"""Offline runner coordination test; no VM, browser, Tor or network."""
import importlib.util,json,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('external_qa_runner',ROOT/'tests/verify-gecko-tor-signed-reputation-3vm.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class FakeClient:
 def __init__(self,*args):pass
 def get_transport(self):return self
 def close(self):pass
class FakeChannel:
 def close(self):pass
class FakeGuest:
 created=[];fail_connect=False
 def __init__(self,stage,script):
  self.stage=stage;self.script=script;self.closed=False;self.profile='/dev/shm/altnet-gecko-profile.Abcd1234';self.stdin=types.SimpleNamespace(channel=FakeChannel());self.sent=[];FakeGuest.created.append(self)
 def send(self,value):
  assert 'token' not in value
  if 'peers' in value:assert all('token' not in peer for peer in value['peers']) and len(value['childPaths'])==2
  self.sent.append(value)
 def read(self,status,index=None):
  if status=='connected' and FakeGuest.fail_connect:raise RuntimeError('synthetic failure')
  if status=='prepared' and 'receiver' in self.script:return {'status':status,'recipient':{'recipientCard':'card','recipientDevice':'device'}}
  if status=='prepared':
   ident={'node1':'c','node2':'a','node3':'b'}[self.stage.node]
   return {'status':status,'peer':{'card':'card-'+ident,'intro':'intro-'+ident,'issuer':ident*64,'device':ident*63+'c','wireId':ident*63+'d','certificate':'certificate-'+ident,'authPublic':'auth-'+ident}}
  if status=='completed':return {'status':status,'result':{**dict.fromkeys(('nativePanelLockIPC','nativeRoutesAfterLogin','nativeRoutesAfterEdit','nativeRoutesAfterPassword','nativeRoutesClosedOnLock','protectedRename','protectedRenamePersisted','passwordChangedWithSameIdentity','previousPasswordRejected','rotatedPasswordAccepted','verifiedAfterPasswordRestart','bothReceiptsVisibleAfterLogin','accountButtonRelockedAfterRestart','realPanelAccountSlot','legacyWriteRejected','receiverRestarted','sameIdentity','twoSignedStatements','storedIntrosReadable','sameSyntheticPassword','wrongPasswordRejected','lockedClaimRejected','noPlaintextCardsOrIntrosInMainDb','twoSenders','oneReceiver','signedIntros','signedReputation','atomicCAS','ackSameLease','ownedChildrenClosed','introDistributionSynthetic','routeSynthetic','syntheticOwner'),True),**dict.fromkeys(('userData','productEnabled','realUILock'),False)}}
  return {'status':status,'index':index}
 def finish(self):self.closed=True
 def cleanup_profile(self):pass
class FakeStage:
 created=[];cleaned=[]
 def __init__(self,node,ssh,snapshots):
  self.node=node;self.ssh=ssh;self.directory='/dev/shm/altnet-gecko-child-qa.'+f'{len(FakeStage.created):08d}';FakeStage.created.append(self)
 def prepare_recipient(self,peer):return {'host':'a'*56+'.onion','serverDER':'certificate'}
 def cleanup(self):FakeStage.cleaned.append(self)

def isolated_inputs(tmp):
 # Fake guests never execute an overlay. Keep the runner's actual hash checks
 # and exercise them against a self-contained snapshot, not an old lab build.
 repo=Path(tmp)/'synthetic'
 panel=repo/'panel';panel.mkdir(parents=True)
 ui=repo/'ui/altnet-ui';ui.mkdir(parents=True)
 src=repo/'browser/tor-browser/linux';src.mkdir(parents=True)
 (src/'contact_sync.py').write_bytes(b'# fixture')
 (ui/'entry.ts').write_bytes(b'export {}')
 paths={name:panel/name for name in m.PATHS}
 for name,path in paths.items():path.write_bytes(b'# fixture')
 fixed={name:m.sha(paths[name]) for name in m.EXPECTED_FIXED}
 (panel/'manifest.json').write_text(json.dumps(dict(testOnly=True,installed=False,
  files={'contact_sync.py':m.sha(paths['contact_sync.py'])})),encoding='utf-8')
 bundles={name:paths[name] for name in m.BUNDLES}
 manifests=[]
 for name,file in bundles.items():
  manifest=repo/(name+'.json')
  manifest.write_text(json.dumps(dict(testOnly=True,input_sha256={'entry.ts':m.sha(ui/'entry.ts')},
    bundle_sha256=m.sha(file))),encoding='utf-8')
  manifests.append(manifest)
 return patch.multiple(m,REPO=repo,PANEL=panel,BUNDLES=bundles,MANIFESTS=manifests,PATHS=paths,EXPECTED_FIXED=fixed)

class RunnerTests(unittest.TestCase):
 def run_scenario(self,fail,target='node1'):
  FakeGuest.created=[];FakeStage.created=[];FakeStage.cleaned=[];FakeGuest.fail_connect=fail
  with tempfile.TemporaryDirectory(prefix='altnet-runner-test-',dir='H:/CodexData/Temp') as tmp:
   tmp=Path(tmp);mesh=tmp/'ssh-helper.py';mesh.write_text('# synthetic',encoding='utf-8');config=tmp/'connections.json'
   config.write_text(json.dumps({node:{} for node in ('node1','node2','node3')}),encoding='utf-8')
   output=tmp/'result.json';digest=m.sha(mesh)
   def mock_runpy(path):
    if str(path).endswith('install_release.py'):return {'MESH':mesh,'MESH_SHA':digest,'CONNECTIONS':config}
    if Path(path)==mesh:return {'PinnedSSH':FakeClient}
    raise AssertionError('unexpected helper')
   with isolated_inputs(tmp),patch.object(m,'Stage',FakeStage),patch.object(m,'GeckoGuest',FakeGuest),patch.object(m,'assert_no_stage_processes'),patch.object(m,'runpy',types.SimpleNamespace(run_path=mock_runpy)),patch.object(sys,'argv',['runner',str(output),target]):
    if fail:
     with self.assertRaisesRegex(RuntimeError,'QA guest did not confirm connected on node[12]'):m.main()
    else:m.main()
   data=json.loads(output.read_text(encoding='utf-8'))
   self.assertEqual(data['accepted'],not fail);self.assertEqual(data['cleanup'],not fail)
   self.assertEqual(len(FakeStage.cleaned),0 if fail else 5)
   self.assertEqual(data['receiverNode'],target)
   self.assertEqual(FakeGuest.created[0].stage.node,target)
   if fail:
    self.assertEqual(set(data['failedWait']),{'node','expected','elapsedMs'})
    self.assertEqual(data['failedWait']['node'],'node2' if target=='node1' else 'node1')
    self.assertEqual(data['failedWait']['expected'],'connected')
    self.assertGreaterEqual(data['failedWait']['elapsedMs'],0)
    for private in ('synthetic failure','intro-a','.onion','certificate-a'):
     self.assertNotIn(private,output.read_text(encoding='utf-8'))
   else:
    self.assertNotIn('failedWait',data)
    self.assertEqual(set(data['checks']),{'node1','node2','node3'}-{target})
    for stage in FakeStage.created[-2:]:
     self.assertIs(stage.ssh,FakeGuest.created[0].stage.ssh)
 def test_receiver_rotation(self):
  for target in ('node2','node3'):self.run_scenario(False,target)
 def test_success_and_public_only_coordination(self):self.run_scenario(False)
 def test_failure_retains_all_stages(self):self.run_scenario(True)
 def test_sender_failure_identifies_only_wait_and_node_after_role_switch(self):
  self.run_scenario(True,'node2')
 def test_changed_snapshot_refused_before_any_vm(self):
  FakeStage.created=[]
  with tempfile.TemporaryDirectory(prefix='altnet-runner-test-',dir='H:/CodexData/Temp') as tmp:
   with isolated_inputs(tmp),patch.object(m,'Stage',FakeStage),patch.object(sys,'argv',['runner',str(Path(tmp)/'result.json')]):
    m.PATHS['ubuntu-gecko-tor-external-sender-guest.py'].write_bytes(b'changed')
    with self.assertRaisesRegex(RuntimeError,'snapshot mismatch'):m.main()
    (m.REPO/'ui/altnet-ui/entry.ts').write_bytes(b'changed')
    with self.assertRaisesRegex(RuntimeError,'fixture input changed'):m.main()
   self.assertEqual(FakeStage.created,[])
if __name__=='__main__':unittest.main()
