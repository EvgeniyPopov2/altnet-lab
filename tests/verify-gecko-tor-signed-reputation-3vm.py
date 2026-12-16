"""Synthetic three-VM Gecko + Tor/mTLS + native CAS QA. Not product integration.
Sender tokens, signing keys and TLS keys remain on their respective sender VMs.
The coordinator transfers an encrypted intro containing synthetic client-auth
material for the receiver, plus public fixture metadata, over pinned SSH.
"""
import base64,hashlib,json,re,runpy,shlex,sys,time
from pathlib import Path
REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa')
WORK=QA.parent
TRANSPORT=runpy.run_path(str(REPO/'tests/verify-external-tor-transport-3vm.py'))
Stage=TRANSPORT['Stage'];command=TRANSPORT['command'];sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
OVERLAY=QA/'overlay-gecko-child-live-1'
PANEL=QA/'overlay-policy-v16'
BUNDLES={'gecko-tor-sender-external-driver.js':QA/'gecko-tor-sender-external-driver-v16.js',
         'gecko-tor-receiver-external.js':QA/'gecko-tor-receiver-external-v16.js'}
MANIFESTS=[QA/'gecko-tor-driver-source-manifest-v16.json',QA/'gecko-tor-receiver-source-manifest-v16.json']
PATHS={name:REPO/'tests'/name for name in ('external-tor-mtls-sender.experimental.py','external-tor-mtls-receiver.experimental.py',
 'prepare-offline-recipient-onion.py','ubuntu-gecko-tor-external-sender-guest.py','ubuntu-gecko-tor-external-receiver-guest.py',
 'ubuntu-workspace.py','ubuntu-password-driver.py','tor-native-ui.py')}
PATHS.update({name:REPO/'browser/tor-browser/linux'/name for name in ('anonymous_tor_session.py','anonymous_tor_credentials.py',
 'anonymous_personal_onion.py','anonymous_reputation_transport.py','contact_sync.py')})
PATHS.update({name:REPO/'scripts'/name for name in ('bridge_tor.py','site_onion.py','bridge_route.py')})
PATHS.update({name:PANEL/name for name in ('omni.ja','contact_air.py','contact_sync.py')})
PATHS['TorChildGeckoAdapter.experimental.mjs']=REPO/'browser/tor-browser/native/TorChildGeckoAdapter.experimental.mjs'
PATHS.update(BUNDLES)
EXPECTED_FIXED={
 'ubuntu-password-driver.py':'fd23a6525d0e6d7df05d5877d90ddbc0e7fe8a6dd2f62fd8901d2f37082be3d2',
 'omni.ja':'68a1ed51aaa93d38063efcbe57a47d0f8d3a4c5ac12bc9e2583f41a47f0df73d',
 'gecko-tor-sender-external-driver.js':'ac44819dbc3602c838e245c9fc0b81d8d067f25b159540247df328797926bdc0',
 'gecko-tor-receiver-external.js':'f6bdb1d873a34b54e58dd6de2aa04eb50cfd751606345563a5ae1d28f6abdd47',
 'ubuntu-gecko-tor-external-sender-guest.py':'9babcfef825811387dadffe6b8c1f52fb3ed491b5c5a7a0f04c5135eae32796c',
 'ubuntu-gecko-tor-external-receiver-guest.py':'ffddb8b5ba12acf2646eb8bb2e2c3abe3ef406a9e1e101aa2eaae62a631a9d9a',
 'TorChildGeckoAdapter.experimental.mjs':'1c6fc74e90686196d150756f3b416eada71d2d8d235dc3b3a5262f845250ce98',
 'external-tor-mtls-sender.experimental.py':'282e45b6fef51a2f43a1dbc47e1ff80cb979bfc5897112875ebe40b2e4099118',
 'external-tor-mtls-receiver.experimental.py':'f2325b822cd2e3dc3ecb24a8acdfaddf11a15af2f7d94edee6988df724fa9057',
 'prepare-offline-recipient-onion.py':'a6bc11c7394a2daeed9405de08d4da43f1b9c19e3da657cf19ba4d8270288c70',
}

def same_inputs():
 ui=REPO/'ui/altnet-ui'
 for manifest in MANIFESTS:
  value=json.loads(manifest.read_text(encoding='utf-8'))
  if not value.get('testOnly'):return False
  if any(not (ui/name).is_file() or sha(ui/name)!=digest for name,digest in value['input_sha256'].items()):return False
  bundle=BUNDLES['gecko-tor-sender-external-driver.js' if 'driver' in manifest.name else 'gecko-tor-receiver-external.js']
  if sha(bundle)!=value['bundle_sha256']:return False
 return True

def verify_installation(ssh,manifest,path='/opt/altnet-browser'):
 # Проверяем все файлы поставки, включая интерфейс, обработчики и транспорт.
 expected=manifest['entries']
 assert {'altnet-browser','Browser/omni.ja','Browser/altnet-linux/reputation_mailbox.py'}<=expected.keys()
 assert re.fullmatch('[a-f0-9]{64}',manifest['package'])
 assert path=='/opt/altnet-browser' or re.fullmatch(r'/dev/shm/altnet-candidate\.[a-zA-Z0-9]{8}/altnet-browser',path)
 program="""import hashlib,json,os,stat,sys
from pathlib import Path
root=Path(sys.argv[1])
assert root.resolve(strict=True)==root
assert root.lstat().st_uid==0 and not root.lstat().st_mode&0o022
assert root.parent.lstat().st_uid==0 and not root.parent.lstat().st_mode&0o022
files={}
for p in root.rglob('*'):
 s=p.lstat()
 assert not p.is_symlink() and s.st_uid==0 and not s.st_mode&0o022
 if p.is_dir():continue
 assert stat.S_ISREG(s.st_mode)
 h=hashlib.sha256()
 with p.open('rb') as f:
  for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
 files[p.relative_to(root).as_posix()]=h.hexdigest()
print(hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest())"""
 augmented={**expected,'BUILD-SHA256':hashlib.sha256((manifest['package']+'\n').encode()).hexdigest()}
 digest=hashlib.sha256(json.dumps(augmented,sort_keys=True).encode()).hexdigest()
 assert command(ssh,shlex.join(['python3','-IB','-c',program,path]),90).strip()==digest

class GeckoGuest:
 def __init__(self,stage,script,*,installed=None,candidate=None,publication=None):
  self.stage=stage;self.closed=False;self.profile=None;self.stdin=None
  root='/opt/altnet-browser'
  if candidate is not None:
   assert installed is not None and re.fullmatch(r'/dev/shm/altnet-candidate\.[a-zA-Z0-9]{8}/altnet-browser',candidate)
   root=candidate
  if installed is not None:
   assert script=='ubuntu-mailbox-guest.py'
   fixtures=publication or {}
   assert set(fixtures)<={'atlas.car','atlas-meta.json'}
   assert 'atlas.car' not in fixtures or stage.node=='node1'
   assert all(stage.hashes.get(name)==digest for name,digest in fixtures.items())
   assert set(stage.hashes)-set(fixtures)<={'ubuntu-workspace.py','ubuntu-password-driver.py','tor-native-ui.py',
       'ubuntu-mailbox-guest.py','mailbox-tools.py','mailbox-fixture.js','device-fixture.js'}
   verify_installation(stage.ssh,installed,root)
  self.profile=command(stage.ssh,'umask 077; mktemp -d /dev/shm/altnet-gecko-profile.XXXXXXXX').strip()
  if not re.fullmatch(r'/dev/shm/altnet-gecko-profile\.[A-Za-z0-9]{8}',self.profile):raise RuntimeError('invalid QA profile')
  d=stage.directory
  mounts=[]
  for name,target in (('omni.ja','/opt/altnet-browser/Browser/omni.ja'),('contact_air.py','/opt/altnet-browser/Browser/altnet-linux/contact_air.py'),('contact_sync.py','/opt/altnet-browser/Browser/altnet-linux/contact_sync.py')):
   mounts.extend(['mount --bind '+shlex.quote(d+'/'+name)+' '+shlex.quote(target),'mount -o remount,bind,ro '+shlex.quote(target)])
  if script=='ubuntu-mailbox-guest.py':
   # В приватном пространстве, без создания файлов в /opt на гостевой ВМ.
   base='/opt/altnet-browser/Browser/altnet-linux'
   copy='/etc/altnet-browser/qa-linux'
   mounts=['mount -t tmpfs -o mode=0755,size=4m tmpfs /run/user',
    'install -d -o vagrant -g vagrant -m 0700 /run/user/$(id -u vagrant)',
    'mount -t tmpfs -o mode=0755,size=100m tmpfs /etc/altnet-browser']+([] if installed is not None else [
     'mkdir '+copy,'cp -a '+base+'/. '+copy+'/',
     *['cp '+shlex.quote(d+'/'+n)+' '+copy+'/' for n in stage.hashes if n.endswith('.py')],
     'mount --bind '+copy+' '+base,'mount -o remount,bind,ro '+base]+mounts[:2])
  else:mounts.append('mount -t tmpfs -o mode=0755,size=64k tmpfs /etc/altnet-browser')
  mounts.append('exec runuser -u vagrant -- "$@"')
  # Проверка ящика проходит через несколько холодных запусков Tor и
  # реальную очередь. Ограничение всего процесса должно оставлять
  # время на закрытие профиля после индивидуальных таймаутов этапов.
  lifetime=2100 if script=='ubuntu-mailbox-guest.py' else 850
  args=['sudo','-n','unshare','--mount','--propagation','private','sh','-ec','; '.join(mounts),'qa',
   'timeout',str(lifetime),'dbus-run-session','--','xvfb-run','-a','-s','-screen 0 1440x1000x24 -nolisten tcp',
   'python3','-B','-u',d+'/'+script,self.profile,root+'/altnet-browser']
  self.stdin,self.stdout,self.stderr=stage.ssh.exec_command(shlex.join(args),timeout=lifetime+30)
 def send(self,value):
  self.stdin.write((json.dumps(value,separators=(',',':'),ensure_ascii=True)+'\n').encode());self.stdin.flush()
 def read(self,expected,index=None):
  raw=self.stdout.readline()
  if not raw or len(raw)>524288:raise RuntimeError('QA guest terminated')
  data=json.loads(raw)
  if not isinstance(data,dict) or data.get('status')!=expected or (index is not None and data.get('index')!=index):raise RuntimeError('QA unexpected status')
  return data
 def finish(self):
  if self.closed:return
  self.stdin.channel.shutdown_write()
  if self.stdout.channel.recv_exit_status()!=0:raise RuntimeError('QA guest exit failed')
  if self.stdout.read().strip():raise RuntimeError('QA extra output')
  self.closed=True
 def cleanup_profile(self):
  if not self.profile:return
  code=r"""import os,re,sys
p=sys.argv[1]
assert re.fullmatch(r'/dev/shm/altnet-gecko-profile\.[A-Za-z0-9]{8}',p)
try:
 s=os.lstat(p)
 assert not os.path.islink(p) and s.st_uid==os.getuid() and os.path.isdir(p) and not os.listdir(p)
 os.rmdir(p)
except FileNotFoundError:
 pass
try:os.lstat(p)
except FileNotFoundError:sys.exit(0)
raise RuntimeError('test profile remains')
"""
  command(self.stage.ssh,'python3 -I -c '+shlex.quote(code)+' '+shlex.quote(self.profile),30)

def assert_no_stage_processes(ssh,paths):
 # No process may still reference test files, even after its SSH channel exits.
 # Paths are encoded so the checker does not match its own command line.
 payload=base64.b64encode(json.dumps(paths).encode()).decode()
 code=r'''import base64,json,os,sys
paths=json.loads(base64.b64decode(sys.argv[1]))
assert paths and all(p.startswith('/dev/shm/altnet-gecko-') for p in paths)
for pid in os.listdir('/proc'):
 if not pid.isdigit() or int(pid)==os.getpid():continue
 base='/proc/'+pid
 try:
  with open(base+'/cmdline','rb') as f:cmd=f.read().decode('utf-8','replace')
  with open(base+'/mountinfo',encoding='utf-8') as f:mounts=f.read()
  try:cwd=os.readlink(base+'/cwd')
  except (FileNotFoundError,ProcessLookupError):cwd=''
  refs=[cmd,mounts,cwd]
  try:
   for fd in os.listdir(base+'/fd'):
    try:refs.append(os.readlink(base+'/fd/'+fd))
    except (FileNotFoundError,ProcessLookupError):pass
  except (FileNotFoundError,ProcessLookupError):pass
  assert not any(path in ref for path in paths for ref in refs)
 except (FileNotFoundError,ProcessLookupError):pass
'''
 command(ssh,'sudo -n python3 -I -c '+shlex.quote(code)+' '+shlex.quote(payload),60)


def main():
 nodes=('node1','node2','node3')
 if len(sys.argv) not in (2,3):raise ValueError('output path and optional receiver required')
 target=sys.argv[2] if len(sys.argv)==3 else 'node1'
 if target not in nodes:raise ValueError('unknown lab receiver')
 roles=(target,)+tuple(n for n in nodes if n!=target)
 output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
 if not same_inputs():raise RuntimeError('fixture input changed')
 overlay=json.loads((PANEL/'manifest.json').read_text(encoding='utf-8'))
 if not overlay.get('testOnly') or overlay.get('installed') or any(sha(PANEL/name)!=digest for name,digest in overlay['files'].items()):raise RuntimeError('invalid overlay')
 if sha(PANEL/'contact_sync.py')!=sha(REPO/'browser/tor-browser/linux/contact_sync.py'):raise RuntimeError('overlay transport mismatch')
 snapshots={name:p.read_bytes() for name,p in PATHS.items()}
 source_sha={name:hashlib.sha256(data).hexdigest() for name,data in snapshots.items()}
 if any(source_sha.get(name)!=digest for name,digest in EXPECTED_FIXED.items()):raise RuntimeError('QA snapshot mismatch')
 result={'schema':'altnet-gecko-tor-signed-reputation-3vm-qa-v4','accepted':False,'testOnly':True,'userProfile':False,
  'systemTorChanged':False,'senderTlsAndSigningPrivateKeysShared':False,'syntheticIntroContainsEncryptedClientAuth':True,
  'tokenSharedWithCoordinator':False,'sqliteInMemory':False,'sqliteFileFullyEncrypted':False,'tmpfsOnly':True,
  'syntheticOwnerAndIntro':True,'syntheticReturnRoute':True,'realUserUILock':False,'productEnabled':False,
  'receiverNode':target,'sourceSha256':source_sha,'checks':{},'cleanup':False}
 helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 if sha(helper['MESH'])!=helper['MESH_SHA']:raise RuntimeError('SSH helper changed')
 configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'));sshclass=runpy.run_path(str(helper['MESH']))['PinnedSSH']
 clients=[];stages=[];guests=[]
 # В протокол попадают только известные этапы, имя ВМ и время ожидания.
 # Ответ удалённой стороны может содержать карточку или адрес.
 def wait_for(guest,event,index=None):
  started=time.monotonic()
  try:
   return guest.read(event,index)
  except Exception:
   result['failedWait']={'node':guest.stage.node,'expected':event,
                         'elapsedMs':round((time.monotonic()-started)*1000)}
   raise RuntimeError('QA guest did not confirm '+event+' on '+guest.stage.node) from None
 try:
  for node in nodes:
   via=clients[0].get_transport() if node=='node3' and configs[node].get('privateHost') else None
   clients.append(sshclass({**configs[node],'authTimeout':45,'bannerTimeout':60},via))
  # Three separate Gecko processes and two narrowly scoped Tor recipient stages.
  gecko=[]
  by_node=dict(zip(nodes,clients))
  for node in roles:
   s=Stage.__new__(Stage);stages.append(s);s.__init__(node,by_node[node],snapshots);gecko.append(s)
  receiver=GeckoGuest.__new__(GeckoGuest);guests.append(receiver);receiver.__init__(gecko[0],'ubuntu-gecko-tor-external-receiver-guest.py')
  recipient=wait_for(receiver,'prepared')['recipient']
  if set(recipient)!={'recipientCard','recipientDevice'}:raise RuntimeError('invalid recipient')
  senders=[];peerdata=[];receiver_stages=[];public=[]
  for i in (1,2):
   sender=GeckoGuest.__new__(GeckoGuest);guests.append(sender);sender.__init__(gecko[i],'ubuntu-gecko-tor-external-sender-guest.py');sender.send(recipient)
   peer=wait_for(sender,'prepared')['peer']
   if set(peer)!={'card','intro','issuer','device','wireId','certificate','authPublic'}:raise RuntimeError('invalid sender')
   senders.append(sender);peerdata.append({name:peer[name] for name in ('card','intro','issuer','device','wireId')})
   child_snapshot={name:data for name,data in snapshots.items() if name in TRANSPORT['FILES']}
   recipient_stage=Stage.__new__(Stage);stages.append(recipient_stage);recipient_stage.__init__(target,by_node[target],child_snapshot);receiver_stages.append(recipient_stage)
   public.append(recipient_stage.prepare_recipient(peer))
  if peerdata[0]['issuer']==peerdata[1]['issuer'] or peerdata[0]['device']==peerdata[1]['device']:raise RuntimeError('identities not distinct')
  receiver.send({'peers':peerdata,'childPaths':[stage.directory+'/external-tor-mtls-receiver.experimental.py' for stage in receiver_stages]})
  for i,sender in enumerate(senders):
   wait_for(receiver,'opening',i)
   sender.send({'op':'connect','onion':public[i]['host'],'serverDER':public[i]['serverDER']});wait_for(sender,'connected')
   wait_for(receiver,'bound',i);sender.send({'op':'send'});wait_for(sender,'sent')
   result['checks'][roles[i+1]]={'independentGeckoSender':True,'ownTorTlsAck':True,'tokenNotSharedWithCoordinator':True}
   sender.send({'op':'lock'});wait_for(sender,'closed');sender.finish()
  completed=wait_for(receiver,'completed')['result'];receiver.finish()
  if not all(completed.get(k) is True for k in ('nativePanelLockIPC','nativeRoutesAfterLogin','nativeRoutesAfterEdit','nativeRoutesAfterPassword','nativeRoutesClosedOnLock','protectedRename','protectedRenamePersisted','passwordChangedWithSameIdentity','previousPasswordRejected','rotatedPasswordAccepted','verifiedAfterPasswordRestart','bothReceiptsVisibleAfterLogin','accountButtonRelockedAfterRestart','realPanelAccountSlot','legacyWriteRejected','receiverRestarted','sameIdentity','twoSignedStatements','storedIntrosReadable','sameSyntheticPassword','wrongPasswordRejected','lockedClaimRejected','noPlaintextCardsOrIntrosInMainDb','twoSenders','oneReceiver','signedIntros','signedReputation','atomicCAS','ackSameLease','ownedChildrenClosed')):raise RuntimeError('QA CAS incomplete')
  if any(completed.get(k) is not False for k in ('userData','productEnabled','realUILock')) or any(completed.get(k) is not True for k in ('introDistributionSynthetic','routeSynthetic','syntheticOwner')):raise RuntimeError('invalid QA scope')
  result['receiver']=completed;result['inputsUnchanged']=same_inputs() and all(path.read_bytes()==snapshots[name] for name,path in PATHS.items())
  result['accepted']=result['inputsUnchanged'] and len(result['checks'])==2
 finally:
  clean=all(guest.closed for guest in guests)
  for guest in reversed(guests):
   if not guest.closed:
    try:
     if guest.stdin:guest.stdin.channel.close()
    except Exception:pass
  if clean:
   for client in clients:
    paths=[s.directory for s in stages if s.ssh is client and s.directory]+[g.profile for g in guests if g.stage.ssh is client and g.profile]
    if not paths:continue
    try:assert_no_stage_processes(client,paths)
    except Exception as error:
     result['cleanupFailure']='process check '+type(error).__name__
     clean=False;break
  # Never remove any files when process termination was not confirmed.
  if clean:
   for guest in reversed(guests):
    try:guest.cleanup_profile()
    except Exception as error:
     result['cleanupFailure']='profile '+guest.stage.node+' '+type(error).__name__
     clean=False
   if clean:
    for stage in reversed(stages):
     try:stage.cleanup()
     except Exception as error:
      result['cleanupFailure']='stage '+stage.node+' '+type(error).__name__
      if re.fullmatch(r'QA command failed, status -?\d+, script line \d+',str(error)):
       result['cleanupFailure']+=' '+str(error)
      clean=False;break
  for client in reversed(clients):client.close()
  result['cleanup']=clean
  result['accepted']=bool(result['accepted'] and clean)
  output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 if not result['accepted'] or not result['cleanup']:raise RuntimeError('QA incomplete')
if __name__=='__main__':main()
