"""Isolated Gecko/mozStorage experiment; never touches real browser profiles.

Native password IPC is not tested, gate is not wired into the application,
and the nested COMMIT callback is injected by the test. No network is needed.
"""
import ast
import configparser
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import tempfile

REPO=Path(__file__).resolve().parents[1]
WORK=Path('H:/CodexData/Projects/Altnet 2.0')
TMP=Path('H:/CodexData/Temp')
BROWSER=Path('H:/CodexData/Projects/AltNet-Browser/bundle-unsigned-experimental-20261125/unpacked/Browser/firefox.exe')
OUT=WORK/'reputation-vm-qa/gate-vault-gecko-windows-3.json'
assert BROWSER.is_file() and TMP.is_dir() and not TMP.is_symlink() and not OUT.exists()
metadata=configparser.ConfigParser();metadata.read(BROWSER.parent/'platform.ini',encoding='utf-8')
assert metadata['Build']['Milestone']=='153.8.0' and metadata['Build']['BuildID']=='20261123093000'
assert metadata['Build']['SourceStamp']=='a78fdb0765d143721ca0a9587ae738c0f9694df2'

def literal(filename,name):
    tree=ast.parse((REPO/'tests'/filename).read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError('QA script not found')

native=runpy.run_path(str(REPO/'tests/tor-native-ui.py'))
Client,receive,wait=(native[k] for k in ('Client','receive','wait_for'))
root=Path(tempfile.mkdtemp(prefix='altnet-gate-win-qa-',dir=TMP))
assert root.resolve().parent==TMP.resolve() and root.name.startswith('altnet-gate-win-qa-')
profile=root/'profile';appdata=root/'appdata';localdata=root/'localappdata'
for path in (profile,appdata,localdata):path.mkdir()
with socket.socket() as reserve:
    reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
(profile/'user.js').write_text('\n'.join([
    f'user_pref("marionette.port",{port});',
    'user_pref("network.proxy.type",1);',
    'user_pref("network.proxy.socks","127.0.0.1");',
    'user_pref("network.proxy.socks_port",1);',
    'user_pref("network.proxy.socks_remote_dns",true);',
    'user_pref("network.proxy.no_proxies_on","127.0.0.1,localhost");',
    'user_pref("media.peerconnection.enabled",false);',
    'user_pref("browser.startup.homepage_override.mstone","ignore");',
])+'\n',encoding='utf-8')
env={**os.environ,'TEMP':str(root),'TMP':str(root),'APPDATA':str(appdata),'LOCALAPPDATA':str(localdata),
     'MOZ_DISABLE_NONLOCAL_CONNECTIONS':'1','MOZ_HEADLESS':'1','TOR_SKIP_LAUNCH':'1','TOR_SKIP_CONTROLPORTTEST':'1'}
process=None
try:
    with (root/'firefox.log').open('wb') as log:
        process=subprocess.Popen([str(BROWSER),'-no-remote','-profile',str(profile),'-headless',
            '-marionette','--remote-allow-system-access','about:blank'],env=env,stdout=log,stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def connect():
            if process.poll() is not None:raise RuntimeError('Test Gecko stopped before Marionette')
            try:return socket.create_connection(('127.0.0.1',port),1)
            except OSError:return None
        with wait(connect,'isolated Windows Gecko',timeout=90) as sock:
            sock.settimeout(150);assert receive(sock)['applicationType']=='gecko'
            client=Client(sock);client.call('WebDriver:NewSession',{'capabilities':{}})
            client.call('WebDriver:SetTimeouts',{'script':140000})
            client.call('Marionette:SetContext',{'value':'chrome'})
            gate=(REPO/'browser/tor-browser/native/AccountWriteGate.experimental.mjs').read_text(encoding='utf-8')
            gate_result=client.call('WebDriver:ExecuteScript',{'script':literal('ubuntu-native-gate-guest.py','code'),'args':[gate]})['value']
            folder=WORK/'security-work/native-account-full-qa'
            current=(folder/'gecko-fixture.js').read_text(encoding='utf-8')
            legacy=(folder/'legacy-gecko-fixture.js').read_text(encoding='utf-8')
            vault_result=client.call('WebDriver:ExecuteScript',{'script':literal('ubuntu-native-vault-guest.py','script'),'args':[current,legacy]})['value']
            assert all(gate_result.get(x) is True for x in ('realGecko','realMozStorage','twoIpcOwners',
                'writeBeforeLock','oldTicketsRejected','ownerBinding','syntheticNestedCommit','ackAfterCommit'))
            assert all(vault_result.get(x) is True for x in ('valid','wrongRejected','gcmAloneAcceptsMalformed',
                'fullRejectsMalformed','gcmAloneAcceptsWrongKey','fullRejectsWrongKey','legacyPrimary','legacySecondary','legacyRecovery'))
            # The shared Linux guest source labels its original platform false;
            # here the identical checks ran in the Windows portable process.
            gate_result['windowsTested']=True
            try:client.call('Marionette:Quit',{'flags':['eAttemptQuit']})
            except (OSError,RuntimeError):pass
        process.wait(timeout=45)
    result={'schema':'altnet-native-gate-gecko-windows-v1','accepted':True,'syntheticProfiles':True,
      'engine':metadata['Build']['Milestone'],'sourceStamp':metadata['Build']['SourceStamp'],
      'gate':gate_result,'vault':vault_result,
      'limits':['native password IPC mocked','nested COMMIT injected by test',
                'product gate disabled','actual Windows account bridge not exercised']}
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False),flush=True)
finally:
    if process and process.poll() is None:
        process.terminate()
        try:process.wait(timeout=15)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=15)
    if root.exists():
        # Exact mkdtemp path created above; never follow a replaced root.
        if root.is_symlink() or root.resolve().parent!=TMP.resolve():raise RuntimeError('Unsafe QA cleanup target')
        shutil.rmtree(root)
