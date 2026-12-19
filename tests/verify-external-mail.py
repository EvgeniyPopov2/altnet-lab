"""Isolated Ubuntu lab only. Three pinned SSH guests with tun0 and AltNet fast ingress.
Uses transient, source-specific mesh rules and an isolated CA mount. No public mailbox.
"""
import base64
import contextlib
import io
import ipaddress
import json
from pathlib import Path
import re
import runpy
import secrets
import shlex
import sys

repo=Path(__file__).resolve().parents[1]
PinnedSSH=runpy.run_path(str(repo/'tests/verify-identity-mesh.py'))['PinnedSSH']


def ssh(n):
 config=configs['node'+str(n)]
 assert config['user']=='vagrant'
 return PinnedSSH({**config,'authTimeout':50})


def run(c,cmd):
 i,o,e=c.exec_command(cmd,timeout=60)
 i.close()
 data=o.read()
 error=e.read()
 if o.channel.recv_exit_status():
  raise RuntimeError(error.decode(errors="replace")[-220:])
 return data.decode().strip()


def py(c,script,root=False):
 return run(c,('sudo -n ' if root else '')+'python3 -IB -c '+shlex.quote(script))


worker='/opt/altnet-browser/Browser/altnet-linux/external_mail.py'
ca='/etc/ssl/certs/ca-certificates.crt'
addresses={}
names=['north@mail.test','south@mail.test']
passwords=[secrets.token_urlsafe(27) for i in names]
# Private mount namespace. Only the ephemeral test processes trust the fixture.
drop="""
import os,sys,pwd
acct=pwd.getpwnam('vagrant')
assert os.geteuid()==0
os.setgroups(os.getgrouplist(acct.pw_name,acct.pw_gid))
os.setgid(acct.pw_gid)
os.setuid(acct.pw_uid)
assert os.geteuid()>0
os.environ.update(USER=acct.pw_name,LOGNAME=acct.pw_name,HOME=acct.pw_dir)
os.umask(0o077)
"""
bind="""
import os,socket,sys,ipaddress
socks=[]
ip=sys.argv[1]
assert ipaddress.IPv6Address(ip) in ipaddress.IPv6Network('200::/8')
for port in (465,993,443,587):
 sock=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)
 sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,b'tun0\\0')
 sock.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
 sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
 sock.bind((ip,port))
 sock.set_inheritable(True)
 socks.append(sock)
"""+drop+"""
print([s.fileno() for s in socks],flush=True)
os.execv('/usr/bin/python3',['python3','-IBu',sys.argv[2]])
"""
mount="""
import subprocess,sys,os
from pathlib import Path
src=Path(sys.argv[1])
assert src.parent.parent==Path('/dev/shm') and src.parent.name.startswith('altnet-gecko-profile.') and src.name=='test.pem' and src.resolve(strict=True)==src and src.is_file() and src.stat().st_size<4096
subprocess.run(['/usr/bin/mount','--bind',str(src),'/etc/ssl/certs/ca-certificates.crt'],check=True)
"""+drop+"""
os.execvp(sys.argv[2],sys.argv[2:])
"""
@contextlib.contextmanager
def directory(c):
 base=run(c,"mktemp -d /dev/shm/altnet-gecko-profile.XXXXXXXX")
 assert re.fullmatch('/dev/shm/altnet-gecko-profile[.][a-zA-Z0-9]{8}',base)
 try:yield base
 finally:
  py(c,"from pathlib import Path\nimport shutil,os\np=Path("+repr(base)+")\nassert p.resolve(strict=True)==p and p.parent==Path('/dev/shm') and p.name.startswith('altnet-gecko-profile.') and p.stat().st_uid==os.getuid()\nshutil.rmtree(p)\nassert not p.exists()")
def pipe(c,cmd,options,timeout=140):
 i,o,e=c.exec_command(cmd,timeout=timeout)
 i.write((json.dumps(options)+'\n').encode());i.channel.shutdown_write()
 data=o.read().decode().strip()
 err=e.read().decode()
 rc=o.channel.recv_exit_status()
 if rc:raise ValueError((rc,data[-350:],err[-250:]))
 return json.loads(data.splitlines()[-1])
acl="""
import sys,ipaddress,subprocess,re,json,fcntl
lock=open('/run/lock/altnet-fast-ingress.lock','a')
fcntl.flock(lock,fcntl.LOCK_EX)
def nft(*args):
 return json.loads(subprocess.check_output(['nft','-j',*args]))['nftables']
def change(commands):
 subprocess.run(['nft','-f','-'],input=commands,text=True,check=True)
table='ip6 altnet_fast_ingress'
def snapshot():
 data=nft('list','table',*table.split())
 assert any(row.get('chain',{}).get('name')=='owned_by_altnet_v1' for row in data)
 return data
assert re.fullmatch('altnet_mail_qa_[0-9a-f]{12}',tag)
if action=='add':
 assert not any(tag in str(row) for row in snapshot())
 assert ports in ('17948','465, 993, 443, 587')
 for ip in (src,dst):assert ipaddress.IPv6Address(ip) in ipaddress.IPv6Network("200::/8")
 change(f'add set {table} {tag} {{ type ipv6_addr; flags timeout; timeout 10m; }}\\nadd element {table} {tag} {{ {src} }}\\ninsert rule {table} from_mesh iifname "tun0" ct state new ip6 saddr @{tag} ip6 daddr {dst} tcp dport {{ {ports} }} accept comment "{tag}"\\n')
else:
 rows=[r['rule'] for r in snapshot() if r.get('rule',{}).get('comment')==tag]
 assert len(rows)==1 and rows[0]['chain']=='from_mesh'
 change(f"delete rule {table} from_mesh handle {int(rows[0]['handle'])}\\ndelete set {table} {tag}\\n")
 assert not any(tag in str(row) for row in snapshot())
"""
@contextlib.contextmanager
def permit(clients,n,ports):
 token="altnet_mail_qa_"+secrets.token_hex(6)
 def change(action):
  py(clients[n],"action,tag,src,dst,ports="+repr((action,token,addresses[n-1],addresses[n],ports))+"\n"+acl,True)
 change("add")
 try:yield
 finally:change("del")
@contextlib.contextmanager
def services(clients):
 for n,c in clients.items():
  addr=run(c,"ip -6 -o addr show tun0 scope global | awk '{print $4}'|cut -d/ -f1")
  ip=ipaddress.IPv6Address(addr)
  assert ip in ipaddress.IPv6Network("200::/8")
  addresses[n]=str(ip)
 assert len(set(addresses.values()))==3
 with directory(clients[3]) as tmp3,directory(clients[2]) as tmp2:
  with clients[3].open_sftp() as sf:sf.put(str(repo/'tests/ubuntu-external-mail-provider.py'),tmp3+'/provider.py')
  with clients[2].open_sftp() as sf:sf.put(str(repo/'scripts/external-mail-gateway.py'),tmp2+'/gateway.py')
  a,b,d=clients[3].exec_command("sudo -n timeout 540 python3 -IBu -c "+shlex.quote(bind)+" "+addresses[3]+" "+tmp3+"/provider.py",timeout=550)
  try:
   fds=b.readline()
   if not fds:raise ValueError(d.read().decode()[-400:])
   a.write(json.dumps(dict(fds=json.loads(fds),passwords=passwords,gateway=addresses[2]))+'\n')
   a.flush()
   line=b.readline()
   if not line:raise ValueError(d.read().decode()[-400:])
   pem=base64.b64decode(json.loads(line)['pem'])
   args=[tmp2+'/gateway.py','--listen',addresses[2],'--interface','tun0','--client',addresses[1],'--smtp','smtp.mail.test','--imap','imap.mail.test','--imap','wrong.mail.test','--oauth','id.mail.test','--submission','smtp.mail.test']
   for h in ('smtp','imap','wrong','id'):args+=['--pin',h+'.mail.test='+addresses[3]]
   control="""import subprocess,sys
p=subprocess.Popen(['python3','-IBu']+sys.argv[1:],stdin=subprocess.DEVNULL)
try:sys.stdin.readline()
finally:
 p.terminate()
 p.wait(timeout=4)
"""
   i,o,e=clients[2].exec_command('timeout 530 python3 -IBu -c '+shlex.quote(control)+' '+shlex.join(args),timeout=535)
   try:
    if o.readline().strip()!='ready':
     i.channel.shutdown_write()
     raise ValueError(e.read().decode()[-400:])
    print('node2 gateway and node3 TLS provider ready',flush=True)
    with permit(clients,2,"17948"),permit(clients,3,"465, 993, 443, 587"):yield pem
   finally:
    i.channel.shutdown_write()
    assert o.channel.recv_exit_status()==0
  finally:
   a.channel.shutdown_write()
   result=b.read().decode().strip()
   if result:
    stats=json.loads(result)
    print("node3",stats,flush=True)
    assert stats['unsafe']==0
    (out/'server.json').write_text(json.dumps(stats))
   if b.channel.recv_exit_status():print('provider failed',d.read().decode()[-190:])
def test(c,base,pem,mode):
 original=run(c,"sha256sum "+ca)
 with c.open_sftp() as sf:sf.putfo(io.BytesIO(pem),base+"/test.pem",file_size=len(pem))
 pref='sudo -n unshare --mount --propagation private python3 -IBu -c '+shlex.quote(mount)+' '+base+'/test.pem '
 gateway=addresses[2]
 def call(user,op,expected=None,system=False,profile="fast",bad=False,over=None,secret=None,**args):
  box=dict(gateway=gateway,email=names[user],imap="imap.mail.test",smtp="smtp.mail.test")
  if over:box.update(over)
  task=dict(profile=profile,box=box,password=secrets.token_hex(14) if bad else (passwords[user] if secret is None else secret),request=dict(op=op,**args))
  res=pipe(c,('' if system else pref)+'python3 -IBu '+worker,task)
  assert res.get('error')==expected,(op,res.get('error','success'),expected)
  return res
 if 'wire' in mode:
  call(0,"open","invalid",profile="anon")
  call(0,"open","tls",system=True)
  call(1,"open","tls",over=dict(imap="wrong.mail.test"))
  call(1,"open","route",over=dict(imap="deny.mail.test"))
  call(0,"open","auth",bad=True)
  call(0,"send","invalid",to="profile@fast.alt",subject="Test",text="message")
  assert call(0,"open")['count']==0
  assert call(1,"open")['count']==0
  for sender in (0,1):
   receiver=1-sender
   blob=base64.b64encode(('Private document '+str(sender)).encode()).decode()
   subject='Тест '+str(sender)
   text='Встречная почта · проверка '+str(sender)
   assert call(sender,"send",to=names[receiver],subject=subject,text=text,file=dict(kind="txt",bytes=blob))['accepted']
   inbox=call(receiver,"list")
   assert inbox['count']==1 and len(inbox['items'])==1 and inbox['items'][0]['subject']==subject
   ref=dict(uid=inbox['items'][0]['uid'],validity=inbox['validity'])
   msg=call(receiver,'read',**ref)
   assert msg['text']==text and msg['sender']==names[sender] and msg['files'][0]['kind']=='txt'
   assert call(receiver,'part',**ref,part=0)['bytes']==blob
   call(receiver,'read','invalid',uid=ref['uid'],validity=ref['validity']+1)
  call(1,'send','refused',to='nobody@mail.test',subject='refusal',text='test')
  report=dict(anonymousDenied=True,certificateUntrustedDenied=True,hostnameMismatchDenied=True,unlistedHostDenied=True,badPasswordDenied=True,altRecipientDenied=True,twoDirections=True,textAndAttachments=True,validityChecked=True,smtpRejectedUnknown=True)
  oauth=dict(auth="domain",clientId="test-altnet")
  call(0,"authorize","invalid",secret="",over=oauth,profile="anon")
  call(0,"authorize","invalid",secret="",over={**oauth,"smtp":"other.mail.test"})
  ticket=call(0,"authorize",secret="",over=oauth)
  assert ticket["site"]=="https://id.mail.test/activate" and ticket["code"]=="TEST-CODE"
  def poll():
   __import__("time").sleep(ticket["interval"])
   return call(0,"poll",secret="",over=oauth,device=ticket["device"])
  assert poll()=={"wait":"authorization_pending"}
  token=poll()["token"]
  def authorized(op,**args):return call(0,op,over=oauth,secret=token,**args)
  call(1,"open","auth",over=oauth,secret=token)
  folders=authorized("open")["folders"]
  assert {x["kind"] for x in folders}=={"inbox","drafts","sent","junk"}
  result=authorized("send",to=names[1],subject="QA spam",text="Уникальная фраза",sentFolder="Sent")
  assert result["accepted"] and result["copied"]
  sent=authorized("list",folder="Sent",query="Уникальная фраза")
  assert sent["count"]==1 and sent["items"][0]["subject"]=="QA spam"
  assert authorized("list",folder="Sent",query="другое")["count"]==0
  suspect=call(1,"list",query="Уникальная фраза")
  assert suspect["items"][0]["hints"] and suspect["move"]
  created=call(1,"create",label="Мои заметки")
  key=next(f["key"] for f in created["folders"] if f["label"]=="Мои заметки")
  assert call(1,"move",dest=key,uid=suspect["items"][0]["uid"],validity=suspect["validity"])["moved"]
  assert call(1,"list",query="Уникальная фраза")["count"]==0
  moved=call(1,"list",folder=key)
  assert moved["count"]==1
  assert call(1,"read",folder=key,uid=moved["items"][0]["uid"],validity=moved["validity"])["text"]=="Уникальная фраза"
  report.update(oauthPending=True,oauthMailboxMismatchDenied=True,oauthViaGateway=True,oauthAnonymousDenied=True,
                starttls=True,providerBound=True,folders=True,utf8Search=True,sentAppend=True,spamFlag=True,createMove=True)
  print(report,flush=True)
  (out/'wire.json').write_text(json.dumps(report,indent=2))
 if 'ui' in mode:
  with c.open_sftp() as sf:
   for name in ['ubuntu-workspace.py','tor-native-ui.py','ubuntu-password-driver.py','ubuntu-profile-mail-guest.py','ubuntu-external-mail-guest.py']:
    sf.put(str(repo/'tests'/name),base+'/'+name)
  cmd=f"cd {base} && "+pref+f"env HOME={base} TMPDIR={base} XDG_CONFIG_HOME={base}/config XDG_CACHE_HOME={base}/cache timeout 460 xvfb-run -a -s '-screen 0 1440x1000x24' python3 -IBu ubuntu-profile-mail-guest.py {base} /opt/altnet-browser/altnet-browser --external"
  ui=pipe(c,cmd,dict(gateway=gateway,passwords=passwords,names=names),480)
  print(ui,flush=True)
  assert all(ui.values())
  (out/'live-ui.json').write_text(json.dumps(ui,indent=2))
 if "wire" in mode:
  path=base+"/oauth.py"
  with c.open_sftp() as sf:sf.put(str(repo/"tests/ubuntu-mail-oauth-fixture.py"),path)
  providers=pipe(c,pref+"python3 -IBu "+path,dict(gateway=gateway))
  assert providers==dict(gmail=True,yandex=True,outlook=True,office=True)
  print("OAuth fixtures",providers,flush=True)
  (out/"oauth.json").write_text(json.dumps(providers))
 assert run(c,"sha256sum "+ca)==original
if __name__=="__main__":
 if not __debug__ or len(sys.argv)!=4 or sys.argv[1]!="--isolated-lab":
  sys.exit('Usage: python verify-external-mail.py --isolated-lab connections.json results-dir')
 configs=json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig"))
 out=Path(sys.argv[3]).resolve()
 out.mkdir(mode=0o700,parents=True,exist_ok=True)
 with contextlib.ExitStack() as stack:
  clients={n:stack.enter_context(contextlib.closing(ssh(n))) for n in (1,2,3)}
  assert all(run(c,"hostname")=="node"+str(n) for n,c in clients.items())
  assert len({run(c,"cat /opt/altnet-browser/BUILD-SHA256") for c in clients.values()})==1
  assert all(not run(c,"who") for c in clients.values())
  for n,port in ((2,17948),(3,465),(3,993),(3,443),(3,587)):
   assert not run(clients[n],"ss -H -ltn 'sport = :"+str(port)+"'")
  with services(clients) as pem,directory(clients[1]) as folder:
   test(clients[1],folder,pem,["wire","ui"])
  for n,port in ((2,17948),(3,465),(3,993),(3,443),(3,587)):
   assert not run(clients[n],"ss -H -ltn 'sport = :"+str(port)+"'")
  for n in (2,3):
   assert 'altnet_mail_qa_' not in run(clients[n],"sudo -n nft list chain ip6 altnet_fast_ingress from_mesh")
  print("test endpoints closed and temporary rules removed")
