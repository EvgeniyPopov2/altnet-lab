"""Временный вход при заведомо разном основном адресе. Только синтетическая пара.

Проверяем штатные обработчики двух сборок, Tor и взаимный TLS. Родитель вместо
личного хранилища подтверждает одноразовые контрольные строки в оперативной памяти.
Проверку подписанных изменений в настоящих профилях выполняет verify-windows-mailbox.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import runpy
import secrets
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import zipfile


def run(args, result):
    test = runpy.run_path(str(Path(__file__).with_name('verify-windows-mailbox.py')))
    qa = test['qa']
    root = args.candidate_root
    assert re.fullmatch(r'/dev/shm/altnet-candidate\.[a-zA-Z0-9]{8}/altnet-browser', root)
    exe = args.browser.resolve(strict=True)
    base = qa['QA'].resolve(strict=True)
    assert sys.platform=='win32' and __debug__ and base.drive.upper()=='H:'
    assert exe.name=='firefox.exe' and exe.is_relative_to(base) and not test['owned'](exe)
    assert exe.parents[1].name.startswith('altnet-bundled-workspace-')
    mail = exe.parent/'altnet-mail'
    with zipfile.ZipFile(exe.parent/'omni.ja') as z:
        assert 'altnet-native/installed.json' not in z.namelist()
        manifest = json.loads(z.read('altnet-native/mail.json'))
    assert {p.relative_to(mail).as_posix():qa['sha'](p) for p in mail.rglob('*') if p.is_file()}==manifest
    assert json.loads((mail/'catalog.json').read_text(encoding='ascii'))['client'] is None
    meta = json.loads(args.manifest.read_text(encoding='utf-8'))
    assert manifest['reputation_mailbox.py']==meta['entries']['Browser/altnet-linux/reputation_mailbox.py']
    result.update(handler=manifest['reputation_mailbox.py'],ubuntu=meta['package'])
    helper = runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](helper['MESH'])==helper['MESH_SHA']
    settings = json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))['node2']
    with ExitStack() as stack:
        ssh = runpy.run_path(str(helper['MESH']))['PinnedSSH']({**settings,'bannerTimeout':65,'authTimeout':70},None)
        stack.callback(ssh.close)
        assert qa['command'](ssh,'hostname').strip()=='node2'
        qa['verify_installation'](ssh,meta,root)
        temp = stack.enter_context(tempfile.TemporaryDirectory(dir=args.out.parent,prefix='own-test-'))
        env = {**os.environ,'TEMP':temp,'TMP':temp,'TMPDIR':temp,'ALTNET_MAIL_CACHE_PROFILE':temp}
        command = [str(mail/'python.exe'),'-ISB','-u',str(mail/'reputation_mailbox.py')]
        def fresh():
            child = subprocess.run(command+['create'],env=env,cwd=mail,capture_output=True,timeout=45)
            assert child.returncode==0
            return json.loads(child.stdout)
        a,b,extra = fresh(),fresh(),fresh()
        assert len({p['host'] for p in (a,b,extra)})==3
        def endpoint(p):
            return dict(key=p['key'],auth=p['auth']['privateKey'])
        def start(listener):
            # К обычному адресу клиента никто не привязан. Он выведен
            # офлайн специально для этой проверки и нигде не публиковался.
            keys = endpoint(a if listener else b)
            keys.update(startup={**endpoint(extra), 'server':reverse_server, 'client':reverse_client},
                        listen=listener,server=a['tls'],client=b['tls'])
            return [dict(index=0,deviceSync=True,expires=int(time.time())+360,meet=keys,jobs=[])]
        reverse_server,reverse_client=extra['tls'],fresh()['tls']
        program = root+'/Browser/altnet-linux/reputation_mailbox.py'
        script = 'set -eu; d=$(mktemp -d /dev/shm/own-qa.XXXXXXXX); trap \'rmdir -- "$d"\' EXIT; HOME="$d" python3 -IB -u "$1" serve'
        dest_in,dest_out,_ = ssh.exec_command(shlex.join(['sh','-c',script,'_',program]),timeout=225)
        stack.callback(dest_in.channel.shutdown_write)
        proc = stack.enter_context(subprocess.Popen(command+['serve'],env=env,cwd=mail,
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL))
        events = queue.Queue()
        def pump(i,source):
            while line:=source.readline(131072):
                events.put((i,json.loads(line)))
            events.put((i,None))
        def send(i,value):
            target = (proc.stdin,dest_in)[i]
            target.write((json.dumps(value)+'\n').encode('ascii'))
            target.flush()
        for i,source in enumerate((proc.stdout,dest_out)):
            threading.Thread(target=pump,args=(i,source),daemon=True).start()
        begin = time.monotonic()
        def elapsed():return round(time.monotonic()-begin,2)
        tokens = ['alt-device-sync-v2.'+secrets.token_urlsafe(32) for _ in range(2)]
        got,ack,sent = set(),set(),set()
        server = 0 if args.windows_listens else 1
        result['windowsRole'] = 'listen' if server==0 else 'dial'
        try:
            send(server,start(True))
            send(1-server,start(False))
            while len(ack)<2:
                side,event = events.get(timeout=max(.01,165-elapsed()))
                assert event is not None
                if event['type']=='bridge':
                    continue
                if event['type']=='deviceProbe':
                    probes=result.setdefault('probes',[])
                    assert side==server and event['attempt']==len(probes)+1 and len(probes)<2
                    probes.append(elapsed())
                    print('probe',probes,flush=True)
                    continue
                if event['type']=='listening':
                    if side==0:
                        assert event['transport'] in ('obfs4','snowflake')
                        result['bridge']=event['transport']
                    result[('windowsReady','ubuntuReady')[side]]=elapsed()
                    print(('Windows','Ubuntu')[side],elapsed(),flush=True)
                    continue
                assert event['type']=='device' and event['index']==0
                assert event['startup'] is True
                result.setdefault('alternate',elapsed())
                if event['token'] is not None:
                    assert event['token']==tokens[1-side] and side not in got
                    got.add(side)
                if event['receipt'] is not None:
                    assert side in sent and event['receipt']==hashlib.sha256(tokens[side].encode('ascii')).hexdigest()
                    ack.add(side)
                send(side,dict(seq=event['seq'],ok=True,packet=None if side in sent else tokens[side]))
                sent.add(side)
            assert got==ack=={0,1} and 'alternate' in result and 'bridge' in result and result.get('probes')
            result.update(confirmed=elapsed(),twoReceipts=True)
        finally:
            proc.stdin.close()
            dest_in.channel.shutdown_write()
            assert proc.wait(timeout=30)==0
            assert dest_in.channel.recv_exit_status()==0
        assert not test['owned'](exe) and not list(Path(temp).glob('altnet-mail-*'))
    result['accepted']=not Path(temp).exists()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('browser',type=Path)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('candidate_root')
    parser.add_argument('out',type=Path)
    parser.add_argument('--windows-listens',action='store_true')
    args=parser.parse_args()
    if not __debug__ or args.out.resolve().drive.upper()!='H:' or args.out.exists():
        raise SystemExit(2)
    result={'testOnly':True,'accepted':False}
    try:
        run(args,result)
    except Exception as exc:
        # Не выводить адреса, тела пакетов, параметры запуска и приватные данные.
        import traceback
        result.update(error=type(exc).__name__,lines=[f.lineno for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__])
        raise SystemExit(1) from None
    finally:
        with args.out.open('x',encoding='utf-8') as stream:
            json.dump(result,stream,indent=2)
        print(result,flush=True)
