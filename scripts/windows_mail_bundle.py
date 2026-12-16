"""Автономный обработчик репутации Windows. Добавляется только при проверке поставки."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'browser/tor-browser'
TOR_RELEASE = '824eecb64bea43d9f312f375d8601563958493909ffd6c3f2372bcc13da5284a'


def sha(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file,'sha256').hexdigest()


def bundle(target, signed, seed, *, client=None):
    if sys.platform!='win32' or sys.version_info[:2]!=(3,14):
        raise ValueError('Нужна среда сборки Windows x64 CPython 3.14')
    import cryptography,win32api,pywintypes,_win32sysloader,_cffi_backend
    if sha(signed)!=TOR_RELEASE:
        raise ValueError('Версия исходной поставки Tor отличается')
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
        "Import-Module ($env:SystemRoot + '\\System32\\WindowsPowerShell\\v1.0\\Modules\\Microsoft.PowerShell.Security');"
        "$s=Get-AuthenticodeSignature -LiteralPath $env:ALTNET_SIGNED; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'THE TOR PROJECT, INC.') {exit 1}"],
        check=True,timeout=60,env={**os.environ,'ALTNET_SIGNED':str(signed)})
    signed_catalog = runpy.run_path(str(ROOT/'scripts/tor-bridge-catalog.py'))['load_catalog']
    gpgv = Path(os.environ['ProgramFiles'])/'Git/usr/bin/gpgv.exe'
    catalog = signed_catalog(seed,Path(str(seed)+'.asc'),BASE/'assets/tor-browser-developers.gpg',str(gpgv))
    folder = target/'altnet-mail'
    folder.mkdir()
    seven=Path(os.environ['ProgramFiles'])/'7-Zip/7z.exe'
    for name in ('tor.exe','PluggableTransports/lyrebird.exe'):
        path = target/'TorBrowser/Tor'/name
        verified = subprocess.check_output([str(seven),'e','-so',str(signed),
            'Browser\\TorBrowser\\Tor\\'+name.replace('/','\\')],timeout=60)
        if not verified or hashlib.sha256(verified).hexdigest()!=sha(path):
            raise ValueError('Компонент Tor отличается от проверенного архива')
        (folder/path.name).write_bytes(verified)
    (folder/'catalog.json').write_text(json.dumps({**catalog,'client':client}),encoding='ascii')
    home=Path(sys.base_prefix)
    for name in ('python.exe','python314.dll','python3.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt'):
        shutil.copyfile(home/name,folder/name)
    for path in (home/'DLLs').iterdir():
        if path.suffix.lower() in ('.pyd','.dll') and not path.name.startswith(('_test','tcl','tk','_tk','xx')):
            shutil.copyfile(path,folder/path.name)
    win = Path(win32api.__file__).parent
    for name in ('win32api','win32crypt','win32file','win32security','win32process','win32event','win32job','win32pipe'):
        shutil.copyfile(win/(name+'.pyd'),folder/(name+'.pyd'))
    for src in (Path(pywintypes.__file__),Path(_win32sysloader.__file__),win/'lib/pywintypes.py',Path(_cffi_backend.__file__)):
        shutil.copyfile(src,folder/src.name)
    crypto=Path(cryptography.__file__).parent
    for src in crypto.rglob('*'):
        if src.is_file() and src.suffix in ('.pyd','.py'):
            dst=folder/src.relative_to(crypto.parent)
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(src,dst)
    with zipfile.ZipFile(folder/'python314.zip','x',zipfile.ZIP_DEFLATED) as z:
        for path in sorted((home/'Lib').rglob('*.py')):
            rel=path.relative_to(home/'Lib')
            if rel.parts[0] in ('site-packages','test','idlelib','venv','ensurepip','tkinter','turtledemo','unittest','lib2to3'):
                continue
            z.write(path,rel.as_posix())
    (folder/'python314._pth').write_text('python314.zip\n.\n',encoding='ascii')
    for origin,names in ((BASE/'windows',('anonymous_tor_session','mailbox_bridge','windows_mail','mail_directory','windows_replicas')),
            (BASE/'linux',('reputation_mailbox','replica_car','anonymous_personal_onion','anonymous_tor_credentials',
                           'anonymous_reputation_transport','contact_sync')),
            (BASE/'native',('attach_windows',)),(ROOT/'scripts',('bridge_tor','site_onion','bridge_route'))):
        for name in names:
            shutil.copyfile(origin/(name+'.py'),folder/(name+'.py'))
    subprocess.run([str(folder/'python.exe'),'-ISB','-c','import reputation_mailbox,windows_mail,mailbox_bridge,windows_replicas'],
                   cwd=folder,check=True,timeout=20)
    return {p.relative_to(folder).as_posix():sha(p) for p in sorted(folder.rglob('*')) if p.is_file()}
