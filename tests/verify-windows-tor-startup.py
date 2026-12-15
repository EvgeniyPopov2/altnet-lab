"""Замер Tor из тестового комплекта Windows. Никаких адресов, ключей и тел ответов в отчёте."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile


def run(exe,out,repeats,compare_empty=False):
    assert __debug__ and sys.platform=='win32' and not out.exists()
    assert exe.name=='firefox.exe' and exe.parents[1].name.startswith('altnet-bundled-workspace-')
    assert exe.drive.upper()==out.resolve().drive.upper()=='H:'
    folder=exe.parent/'altnet-mail'
    with zipfile.ZipFile(exe.parent/'omni.ja') as z:
        assert 'altnet-native/installed.json' not in z.namelist()
        manifest=json.loads(z.read('altnet-native/mail.json'))
    assert {p.relative_to(folder).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob('*') if p.is_file()}==manifest
    assert json.loads((folder/'catalog.json').read_text(encoding='ascii'))['client'] is None
    sys.path.insert(0,str(folder))
    from mailbox_bridge import BridgeLease
    from anonymous_tor_session import PrivateTorSession
    from bridge_tor import command

    def measure(index):
        with ExitStack() as stack:
            start=time.monotonic()
            lease=BridgeLease()
            stack.callback(lease.close)
            tor=PrivateTorSession(mode='bridge',current=lease.current,
                                  policy_current=lambda mode: mode=='bridge',bridge=lease)
            stack.callback(tor.terminate)
            cache=getattr(lease,'_cache',None)
            trial={'reused':bool(cache and cache.restored),'stages':[],'confirmed':None}
            last=None
            while time.monotonic()-start<152 and tor.ready():
                with tor.controller() as (_,ctrl):
                    value=command(ctrl,b'GETINFO status/bootstrap-phase')
                    progress=int(re.search(rb'\bPROGRESS=(\d+)',value)[1])
                    tag=re.search(rb'\bTAG=([a-z_]+)',value)[1].decode()
                    kind=lease.confirmed(ctrl)
                if last!=tag or kind:
                    seconds=round(time.monotonic()-start,2)
                    trial['stages'].append([seconds,progress,tag])
                    last=tag
                    if kind:
                        assert kind in ('obfs4','snowflake') and lease.current()
                        trial.update(transport=kind,confirmed=seconds)
                        break
                time.sleep(.35)
            print(index,trial['reused'],trial['confirmed'],flush=True)
            return trial

    report={'accepted':False,'manifest':manifest,'rounds':[],'emptyControls':[]}
    previous_temp=tempfile.tempdir
    previous_profile=os.environ.get('ALTNET_MAIL_CACHE_PROFILE')
    try:
        with tempfile.TemporaryDirectory(dir=out.resolve().parent,prefix='tor-qa-') as name:
            os.environ['ALTNET_MAIL_CACHE_PROFILE']=name
            tempfile.tempdir=name
            for index in range(repeats+1):
                if compare_empty and index:
                    # Один и тот же комплект, чередуем отдельный новый профиль
                    # с повторным запуском основного тестового профиля.
                    with tempfile.TemporaryDirectory(dir=name,prefix='empty-') as empty:
                        os.environ['ALTNET_MAIL_CACHE_PROFILE']=empty
                        report['emptyControls'].append(measure('empty-'+str(index)))
                        assert not list(Path(name).glob('altnet-mail-*'))
                    os.environ['ALTNET_MAIL_CACHE_PROFILE']=name
                report['rounds'].append(measure(index))
                assert not list(Path(name).glob('altnet-mail-*'))
        report['accepted']=(all(r['confirmed'] and r['reused']==bool(i)
            for i,r in enumerate(report['rounds'])) and not Path(name).exists()
            and all(r['confirmed'] and not r['reused'] for r in report['emptyControls']))
        assert report['accepted']
    finally:
        tempfile.tempdir=previous_temp
        if previous_profile is None:
            os.environ.pop('ALTNET_MAIL_CACHE_PROFILE',None)
        else:
            os.environ['ALTNET_MAIL_CACHE_PROFILE']=previous_profile
        with out.open('x',encoding='utf-8') as stream:
            json.dump(report,stream,indent=2)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('browser',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--restarts',type=int,choices=range(1,11),default=4)
    parser.add_argument('--compare-empty',action='store_true',
                        help='Перед каждым повтором измерить запуск с пустым каталогом')
    args=parser.parse_args()
    run(args.browser.resolve(strict=True),args.out,args.restarts,args.compare_empty)
