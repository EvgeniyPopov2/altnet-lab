"""Живой тест выделенных Tor-процессов на node2 без установки приложения.

Только синтетическая явная политика обычного Tor; это не подтверждает политику
мостов пользователя, нативную блокировку, аккаунты или отправку оценок.
"""
import base64
import hashlib
import json
from pathlib import Path
import re
import runpy
import shlex
import sys

REPO=Path(__file__).resolve().parents[1]
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
FILES=['browser/tor-browser/linux/anonymous_tor_session.py',
       'browser/tor-browser/linux/anonymous_tor_credentials.py',
       'browser/tor-browser/linux/anonymous_personal_onion.py',
       'browser/tor-browser/linux/anonymous_reputation_transport.py',
       'browser/tor-browser/linux/contact_sync.py',
       'scripts/bridge_tor.py','scripts/site_onion.py','scripts/bridge_route.py',
       'tests/verify-personal-onion-real.py','tests/verify-private-tor-session-real.py']
DIRS=['browser','browser/tor-browser','browser/tor-browser/linux','scripts','tests']


def command(ssh,text,timeout=60):
    _,out,err=ssh.exec_command(text,timeout=timeout)
    data=out.read();err.read()
    if out.channel.recv_exit_status()!=0:raise RuntimeError('Не выполнена тестовая операция')
    return data.decode()


def main():
    if len(sys.argv)!=2:raise ValueError('Нужен путь к отчёту')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    helper=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
    assert hashlib.sha256(helper['MESH'].read_bytes()).hexdigest()==helper['MESH_SHA']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    ssh=runpy.run_path(str(helper['MESH']))['PinnedSSH']({**configs['node2'],'authTimeout':45})
    hashes={name:hashlib.sha256((REPO/name).read_bytes()).hexdigest() for name in FILES}
    root=None;owned=False
    result={'schema':'altnet-private-tor-live-v1','accepted':False,'node':'node2',
            'disposableDirectTorPolicy':True,'userProfilesUsed':False,'systemTorChanged':False,
            'productIntegrationTested':False,'bridgePolicyTested':False,'cleanup':False}
    observed=[]
    try:
        root=command(ssh,'mktemp -d /dev/shm/altnet-private-stage.XXXXXXXX').strip()
        assert re.fullmatch(r'/dev/shm/altnet-private-stage\.[A-Za-z0-9]{8}',root)
        with ssh.open_sftp() as sftp:
            for name in DIRS:sftp.mkdir(root+'/'+name,mode=0o755)
            for name in FILES:
                sftp.put(str(REPO/name),root+'/'+name);sftp.chmod(root+'/'+name,0o644)
        paths=[root]+[root+'/'+d for d in DIRS]+[root+'/'+name for name in FILES]
        command(ssh,'sudo -n chown root:root '+' '.join(shlex.quote(p) for p in paths))
        owned=True
        command(ssh,'sudo -n chmod 0755 '+shlex.quote(root))
        checks=' '.join(shlex.quote(root+'/'+name) for name in FILES)
        rows=command(ssh,'sha256sum '+checks,timeout=45).splitlines()
        assert len(rows)==len(FILES) and all(row.split()[0]==hashes[name] for row,name in zip(rows,FILES))
        print('Изолированные Tor-процессы запущены на node2',flush=True)
        _,out,err=ssh.exec_command('python3 -B -u '+shlex.quote(root+'/tests/verify-private-tor-session-real.py')+' --stream-only',timeout=900)
        for line in out:
            line=(line.decode('utf-8','replace') if isinstance(line,bytes) else line).strip()
            if line in ('Two isolated Tor processes bootstrapped','Client authorization and real Tor connection verified',
                        'Same onion restored; lock stopped the service','Authorised client exchanged data over Tor',
                        'PRIVATE_OWNER_CLOSED_ACTIVE_STREAM','UNSUPPORTED_BRIDGE_POLICY_REJECTED',
                        'PERSONAL_DESCRIPTOR_UPLOADED') or \
               re.fullmatch(r'(?:RETRY_ERROR:(?:[1-9]|1[0-2]):[A-Za-z0-9_]+|SERVICE_AFTER_(?:DENIAL|AUTH):(?:open|closed)|CLIENT_AUTH_RESULT:25[012]|UNAUTHORISED_SOCKS:[0-9A-F]{2}|UNAUTHORISED_ERROR:[A-Za-z0-9_]+|TEST_ERROR:[A-Za-z0-9_]+:[A-Za-z0-9_.-]+:[0-9]+)',line):
                observed.append(line);print(line,flush=True)
        status=out.channel.recv_exit_status();err.read()
        result['accepted']=status==0
        result['checkpoints']=observed
        result['sourceSha256']=hashes
    finally:
        if root and owned:
            payload=base64.b64encode(json.dumps({'root':root,'hashes':hashes,'dirs':DIRS}).encode()).decode()
            script=r'''import base64,hashlib,json,os,re,stat,sys
x=json.loads(base64.b64decode(sys.argv[1]));d=x['root'];assert re.fullmatch(r'/dev/shm/altnet-private-stage\.[A-Za-z0-9]{8}',d)
for n,h in x['hashes'].items():
 p=os.path.join(d,n);s=os.lstat(p);assert stat.S_ISREG(s.st_mode) and s.st_uid==0 and not os.path.islink(p)
 with open(p,'rb') as f:assert hashlib.sha256(f.read()).hexdigest()==h
for n in x['hashes']:os.unlink(os.path.join(d,n))
for n in reversed(x['dirs']):os.rmdir(os.path.join(d,n))
os.rmdir(d)
'''
            try:command(ssh,'sudo -n python3 -c '+shlex.quote(script)+' '+shlex.quote(payload));result['cleanup']=True
            except Exception:result['cleanup']=False
        ssh.close();output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if not result['accepted'] or not result['cleanup']:raise RuntimeError('Проверка отдельного Tor не пройдена')


if __name__=='__main__':main()
