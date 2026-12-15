"""Run the disposable personal-onion test on node2; no installed files changed."""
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
FILES=['browser/tor-browser/linux/anonymous_personal_onion.py',
       'browser/tor-browser/linux/anonymous_reputation_transport.py',
       'browser/tor-browser/linux/contact_sync.py',
       'scripts/bridge_tor.py','scripts/site_onion.py','scripts/bridge_route.py',
       'tests/verify-personal-onion-real.py']


def command(ssh,text,timeout=60):
    _,out,err=ssh.exec_command(text,timeout=timeout)
    value=out.read();err.read();status=out.channel.recv_exit_status()
    if status:raise RuntimeError('remote test command failed')
    return value.decode()


def main():
    if len(sys.argv)!=2:raise ValueError('output required')
    output=Path(sys.argv[1]);assert not output.exists() and output.parent.is_dir()
    meta=runpy.run_path(str(WORK/'air-reserve-history/install_release.py'))
    assert hashlib.sha256(meta['MESH'].read_bytes()).hexdigest()==meta['MESH_SHA']
    configs=json.loads(meta['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    ssh=runpy.run_path(str(meta['MESH']))['PinnedSSH']({**configs['node2'],'authTimeout':45})
    hashes={name:hashlib.sha256((REPO/name).read_bytes()).hexdigest() for name in FILES}
    root=None;root_owned=False;result={'schema':'personal-onion-isolated-node-v1','accepted':False,
        'privateTorProcesses':3,'systemTorUnchanged':True,'userProfilesUsed':False,'cleanup':False}
    try:
        root=command(ssh,'umask 077; mktemp -d /dev/shm/altnet-personal-stage.XXXXXXXX').strip()
        assert re.fullmatch(r'/dev/shm/altnet-personal-stage\.[A-Za-z0-9]{8}',root)
        dirs=['browser','browser/tor-browser','browser/tor-browser/linux','scripts','tests']
        with ssh.open_sftp() as sftp:
            for d in dirs:sftp.mkdir(root+'/'+d,mode=0o755)
            for name in FILES:
                sftp.put(str(REPO/name),root+'/'+name);sftp.chmod(root+'/'+name,0o644)
        paths=[root]+[root+'/'+d for d in dirs]+[root+'/'+name for name in FILES]
        command(ssh,'sudo -n chown root:root '+' '.join(shlex.quote(p) for p in paths))
        root_owned=True
        command(ssh,'sudo -n chmod 0755 '+shlex.quote(root))
        checks=' '.join(shlex.quote(root+'/'+name) for name in FILES)
        lines=command(ssh,'sha256sum '+checks,timeout=45).splitlines()
        assert len(lines)==len(FILES) and all(line.split()[0]==hashes[name] for line,name in zip(lines,FILES))
        print('Disposable personal onion test started on node2',flush=True)
        _,out,err=ssh.exec_command('python3 -B -u '+shlex.quote(root+'/tests/verify-personal-onion-real.py'),timeout=900)
        for line in out:
            line=(line.decode('utf-8','replace') if isinstance(line,bytes) else line).strip()
            if line in ('Two isolated Tor processes bootstrapped','Client authorization and real Tor connection verified',
                        'Same onion restored; lock stopped the service',
                        'Authorised client exchanged data over Tor'):print(line,flush=True)
            if re.fullmatch(r'(?:RETRY_ERROR:[1-3]:[A-Za-z0-9_]+|SERVICE_AFTER_(?:DENIAL|AUTH):(?:open|closed)|CLIENT_AUTH_RESULT:25[012]|UNAUTHORISED_SOCKS:[0-9A-F]{2}|UNAUTHORISED_ERROR:[A-Za-z0-9_]+)',line):print(line,flush=True)
            if re.fullmatch(r'TEST_ERROR:[A-Za-z0-9_]+:[A-Za-z0-9_.-]+:[0-9]+',line):
                result['failureCode']=line;print(line,flush=True)
        status=out.channel.recv_exit_status()
        # Test exceptions carry no key material but are intentionally not logged.
        err.read()
        result['accepted']=status==0
    finally:
        if root and root_owned:
            payload=base64.b64encode(json.dumps({'root':root,'hashes':hashes,'dirs':dirs}).encode()).decode()
            script='''import base64,hashlib,json,os,re,stat,sys
x=json.loads(base64.b64decode(sys.argv[1]));d=x['root'];assert re.fullmatch(r'/dev/shm/altnet-personal-stage\\.[A-Za-z0-9]{8}',d)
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
    if not result['accepted'] or not result['cleanup']:raise RuntimeError('isolated Tor test did not pass')


if __name__=='__main__':main()

