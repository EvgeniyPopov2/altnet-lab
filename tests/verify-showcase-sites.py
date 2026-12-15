"""Verify the synthetic showcase via both private routes on the three Ubuntu lab VMs.

Use only pinned lab machines. No persistent user publication is touched. Requires
the installed bundle manifest, system Tor and a pre-paired node1/node2 site route.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys

repo=Path(__file__).resolve().parents[1]
lab=runpy.run_path(str(repo/'tests/device-sync-stage.py'))
qa_tests=lab['qa']
def connect(n):
 return lab['mesh']['PinnedSSH']({**configs['node'+str(n)],'bannerTimeout':55,'authTimeout':70})

publisher=r'''
import os,sys,io,pwd,tempfile,json,time,socket,re,threading,select
from pathlib import Path
sys.path.insert(0,"/opt/altnet-browser/Browser/altnet-linux")
from bridge_tor import command
s=socket.socket(socket.AF_UNIX)
s.settimeout(10)
s.connect('/run/tor/control')
control=s.makefile('rwb',buffering=0)
command(control,b"AUTHENTICATE "+Path("/run/tor/control.authcookie").read_bytes().hex().encode())
p=pwd.getpwnam('vagrant')
os.setgroups([]);os.setgid(p.pw_gid);os.setuid(p.pw_uid)
with tempfile.TemporaryDirectory(dir='/dev/shm',prefix="altnet-qa-pub-") as root:
 os.environ['HOME']=root
 import site_transport as st
 route=st.MeshRoute.from_file(st.CONFIG/'mesh.json')
 st.CONFIG=Path(root)
 assert st.SHARE.is_relative_to(Path(root))
 with st.Publisher(('127.0.0.1',0),host='') as tor, st.Publisher((route.source,17938),host='',peer=route.peer,interface=route.interface) as mesh:
  mesh.host=f'[{route.source}]:{mesh.server_port}'
  reply=command(control,f'ADD_ONION NEW:ED25519-V3 Flags=DiscardPK Port=80,127.0.0.1:{tor.server_port}'.encode())
  name=re.search(rb'ServiceID=([a-z2-7]{56})',reply).group(1).decode()
  tor.host=name+'.onion'
  (st.CONFIG/'publisher.onion').write_text(tor.host)
  old=sys.stdin
  try:
   sys.stdin=io.TextIOWrapper(io.BytesIO(car))
   assert st.publish('start',cid,'both')['active']
  finally:sys.stdin=old
  for x in (mesh,tor):threading.Thread(daemon=True,target=x.serve_forever).start()
  try:
   print(json.dumps([mesh.server_port,tor.host]),flush=True)
   if select.select([sys.stdin],[],[],920)[0]:sys.stdin.readline()
  finally:
   for x in (mesh,tor):x.shutdown()
   assert not st.publish('stop',cid,'both')['active']
   command(control,b'DEL_ONION '+name.encode())
   control.close();s.close()
print('stopped',flush=True)
'''
fetch=r'''
import sys,os,hashlib,time
sys.path.insert(0,'/opt/altnet-browser/Browser/altnet-linux')
import site_transport as st
start=time.monotonic()
for n in range(13):
 try:
  result=st.receive(mode,cid,onion)
  assert hashlib.sha256(result).hexdigest()==sha
  print("VERIFIED",len(result),round(time.monotonic()-start,1),flush=True)
  break
 except (TimeoutError,OSError,ValueError,RuntimeError) as e:
  print(type(e).__name__,flush=True)
  if mode=='fast' or time.monotonic()-start>145:raise
  time.sleep(6)
else:raise RuntimeError('No site')
'''
# Private mount only. Do not edit the installed mesh route or users' home directories.
def check(c,n,port,onion):
 qa_tests['verify_installation'](c,manifest)
 files={name:(repo/'tests'/name).read_bytes() for name in ('ubuntu-workspace.py','tor-native-ui.py','ubuntu-password-driver.py')}
 stage=qa_tests['Stage'](f'node{n}',c,files)
 try:
  mode='fast' if n==2 else 'anon'
  cid=atlas['cid']
  address='ipfs://'+cid if n==2 else 'alt://onion/'+onion+'/'+cid
  setup=['mount -t tmpfs -o mode=1777,size=580m tmpfs /tmp','install -d -o vagrant -g vagrant -m 0700 /tmp/home /tmp/user']
  if n==2:setup.append("python3 -IB -c "+shlex.quote("from pathlib import Path;import json;p=Path('/etc/altnet-browser/mesh.json');Path('/tmp/qa-mesh').write_text(json.dumps({**json.loads(p.read_bytes()),'port':"+str(port)+"}))"))
  setup+=['mount -t tmpfs -o mode=0755,size=64k tmpfs /etc/altnet-browser']
  if n==2:setup+=['install -m 0644 /tmp/qa-mesh /etc/altnet-browser/mesh.json']
  setup+=['exec runuser -u vagrant -- env HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/user TMPDIR=/tmp "$@"']
  pre=['sudo','-n','unshare','--mount','--propagation','private','sh','-ec','; '.join(setup),'site-qa']
  cfg='cid,mode,onion,sha='+repr((cid,mode,'' if n==2 else onion,atlas['sha']))+'\n'
  block=cfg+fetch+'''
import runpy,base64,tempfile
from pathlib import Path
app=runpy.run_path(sys.argv[1])
root=Path(tempfile.mkdtemp())
app["read_site"](root,sys.argv[2],"Северная обсерватория",mode)
print("IMAGE",base64.b64encode((root/"render.png").read_bytes()).decode(),flush=True)
'''
  cmd=shlex.join(pre+['timeout','415','dbus-run-session','--','xvfb-run','-a','-s','-screen 0 1440x1000x24 -nolisten tcp','python3','-IBu','-c',block,stage.directory+'/ubuntu-workspace.py',address])
  i,o,e=c.exec_command(cmd,timeout=450)
  i.close()
  digest=False;render=False
  for line in o:
   if line.startswith("VERIFIED "):
    fields=line.strip().split()
    digest=int(fields[1])==atlas['bytes'];elapsed=float(fields[2])
    print(n,mode,'received matching CAR',elapsed,flush=True)
   elif line.startswith("IMAGE "):
    png=base64.b64decode(line.split()[1],validate=True)
    assert png.startswith(b'\x89PNG')
    (out/f'site-node{n}.png').write_bytes(png)
    render=True
  error=e.read().decode(errors="replace")
  rc=o.channel.recv_exit_status()
  if rc:
   print(n,'guest rc',rc,re.sub(r'[a-z2-7]{56}\.onion','[hidden]',error)[-520:],flush=True)
  return dict(route=mode,verified=digest,seconds=elapsed if digest else None,rendered=render and rc==0)
 finally:
  qa_tests['assert_no_stage_processes'](c,[stage.directory])
  stage.cleanup()
def receiver(n):
 c=connect(n)
 try:return check(c,n,port,onion)
 finally:c.close()

if __name__!='__main__':raise SystemExit("Run as a command")
parser=argparse.ArgumentParser(description=__doc__)
for name in ('connections','manifest','out'):parser.add_argument(name,type=Path)
parser.add_argument('--mesh',action='store_true',help='Also verify a new card and signed reviews through Yggdrasil')
args=parser.parse_args()
if not __debug__:raise SystemExit("Assertions required")
configs=json.loads(args.connections.read_text(encoding="utf-8-sig"))
manifest=json.loads(args.manifest.read_text())
out=args.out.resolve()
out.mkdir(exist_ok=False)
report=out/'sites.json'
subprocess.run(['node','tests/showcase-publication.mjs',str(out)],cwd=repo/'ui/altnet-ui',check=True)
atlas=json.loads((out/'atlas.json').read_text())
car=(out/'atlas.car').read_bytes()
assert atlas["sha"]==hashlib.sha256(car).hexdigest()
c=connect(1)
result={'accepted':False,'cleanup':False,'site':atlas,'installed':manifest['package']}
try:
 qa_tests['verify_installation'](c,manifest)
 setup='car,cid='+repr((car,atlas['cid']))+'\n'
 stream,o,e=c.exec_command(shlex.join(['sudo','-n','python3','-IBu','-c',setup+publisher]),timeout=95)
 raw=o.readline()
 if not raw:raise RuntimeError(e.read().decode(errors='replace')[-460:])
 port,onion=json.loads(raw)
 try:
  assert type(port)==int and 1024<=port<=65535 and re.fullmatch(r'[a-z2-7]{56}\.onion',onion)
  print('node1 temporary isolated publisher ready',flush=True)
  if args.mesh:
   subprocess.run([sys.executable,'-Bu','-X','utf8',str(repo/'tests/verify-showcase-mesh.py'),str(args.connections),
       str(args.manifest),str(out/'mesh.json'),'--cid',atlas['cid'],'--open-site'],check=True,timeout=430)
   result['mesh']=json.loads((out/'mesh.json').read_text())['accepted']
   assert result['mesh']
  with ThreadPoolExecutor(2) as pool:
   result['receivers']=list(pool.map(receiver,(2,3)))
 finally:
  stream.channel.shutdown_write()
  assert o.readline().strip()=='stopped' and o.channel.recv_exit_status()==0
  result['cleanup']=True
 result['accepted']=all(r['verified'] and r['rendered'] for r in result['receivers'])
finally:
 c.close()
 report.write_text(json.dumps(result,indent=2))
assert result['accepted']
