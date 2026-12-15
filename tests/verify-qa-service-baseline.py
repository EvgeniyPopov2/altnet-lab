"""Read-only comparison of VM system services against a saved QA baseline."""
import json,runpy,shlex,sys
from pathlib import Path
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
CHECK=r'''import hashlib,json,subprocess
v={}
for unit in ('tor.service','yggdrasil.service'):
 r=subprocess.run(['systemctl','show',unit,'-p','ActiveState','-p','SubState','-p','MainPID','-p','ActiveEnterTimestampMonotonic'],capture_output=True,text=True,check=True)
 v[unit]=dict(line.split('=',1) for line in r.stdout.splitlines() if '=' in line)
for name,path in (('torConfigSha256','/etc/tor/torrc'),('yggConfigSha256','/etc/yggdrasil.conf')):
 try:
  with open(path,'rb') as f:v[name]=hashlib.sha256(f.read()).hexdigest()
 except FileNotFoundError:v[name]=None
print(json.dumps(v,separators=(',',':')))'''

def main():
 if len(sys.argv)!=3:raise ValueError('baseline and output required')
 baseline=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'));out=Path(sys.argv[2]);assert not out.exists() and out.parent.is_dir()
 h=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
 import hashlib
 assert hashlib.sha256(h['MESH'].read_bytes()).hexdigest()==h['MESH_SHA']
 cfg=json.loads(h['CONNECTIONS'].read_text(encoding='utf-8-sig'));cls=runpy.run_path(str(h['MESH']))['PinnedSSH'];clients=[];current={}
 try:
  for n in ('node1','node2','node3'):
   via=clients[0].get_transport() if n=='node3' and cfg[n].get('privateHost') else None
   s=cls({**cfg[n],'authTimeout':45,'bannerTimeout':60},via);clients.append(s)
   _,o,e=s.exec_command('sudo -n python3 -I -c '+shlex.quote(CHECK),timeout=15);body=o.read();e.read()
   if o.channel.recv_exit_status()!=0:raise RuntimeError('service read failed')
   current[n]=json.loads(body)
 finally:
  for s in reversed(clients):s.close()
 result={'testOnly':True,'readOnly':True,'identicalToBaseline':current==baseline,'nodes':{}}
 for n in current:
  result['nodes'][n]={'unchanged':current[n]==baseline.get(n),'torActive':current[n]['tor.service']['ActiveState']=='active','yggActive':current[n]['yggdrasil.service']['ActiveState']=='active'}
 out.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');print(json.dumps(result,separators=(',',':')))
 if not result['identicalToBaseline']:raise RuntimeError('service state changed')
if __name__=='__main__':main()
