"""Подменяет файлы только в приватном пространстве монтирования тестового процесса."""
import hashlib,json,runpy,sys,zipfile,io,subprocess
from pathlib import Path

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'scripts'))
import bridge_native
qa=runpy.run_path(str(root/'tests/verify-gecko-tor-signed-reputation-3vm.py'))
base=qa['OVERLAY']
sha=qa['sha']

def build(dist):
    source=json.loads((base/'manifest.json').read_text(encoding='utf-8'))
    assert source['testOnly'] and not source['installed'] and all(sha(base/n)==v for n,v in source['files'].items())
    prefix='moz-src/browser/components/abouttor/'
    assets='altnet-workspace-client/'
    inputs={prefix+n:root/'browser/tor-browser/native'/n for n in ('WorkspaceRecords.sys.mjs','NativeWorkspaceShell.sys.mjs','AccountRecordsFrame.js','WorkspaceRecordsFrame.js','VoiceSession.sys.mjs')}
    generated=prefix+'PasswordRotation.sys.mjs'
    password=runpy.run_path(str(root/'scripts/prepare-native-workspace-test.py'))['password_module']()
    for path in sorted(dist.rglob('*')):
        if path.is_file():
            assert path.resolve().is_relative_to(dist) and not path.is_symlink()
            assert bridge_native._ASSET.fullmatch(path.relative_to(dist).as_posix()) and path.stat().st_size<=bridge_native.ASSET_LIMIT
            inputs[assets+path.relative_to(dist).as_posix()]=path
    assert assets+'index.html' in inputs
    blob=io.BytesIO()
    with zipfile.ZipFile(base/'omni.ja') as src,zipfile.ZipFile(blob,'w',zipfile.ZIP_DEFLATED,compresslevel=2) as dst:
        for info in src.infolist():
            if not info.filename.startswith(assets) and info.filename not in inputs and info.filename!=generated:
                dst.writestr(info,src.read(info))
        dst.writestr(zipfile.ZipInfo(generated),password,compress_type=zipfile.ZIP_DEFLATED,compresslevel=2)
        # Время запуска упаковщика не должно менять контрольную сумму образа.
        for name,path in inputs.items():
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
            dst.writestr(info,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=2)
    with zipfile.ZipFile(blob) as z:
        assert z.testzip() is None and z.read(generated)==password and all(z.read(n)==p.read_bytes() for n,p in inputs.items())
    files={'omni.ja':blob.getvalue()}
    for name in ('contact_air.py','contact_sync.py'):files[name]=(base/name).read_bytes()
    for name in ('ubuntu-policy-panel-guest.py','ubuntu-password-driver.py','ubuntu-workspace.py','tor-native-ui.py'):files[name]=(root/'tests'/name).read_bytes()
    return files

def edit_bundle():
    return subprocess.check_output(['node','-e',"""
      const bundle=require('esbuild').buildSync({entryPoints:['../../tests/protected-edit-fixture.mjs'],
        bundle:true,format:'iife',globalName:'EditFixture',platform:'browser',target:'firefox128',
        nodePaths:[process.cwd()+'/node_modules'],write:false});
      process.stdout.write(bundle.outputFiles[0].contents);
    """],cwd=root/'ui/altnet-ui')

def main():
    dist=Path(sys.argv[1]).resolve(strict=True)
    out=Path(sys.argv[2])
    assert dist.parent==qa['QA'].resolve() and out.parent.resolve()==dist.parent and not out.exists()
    files=build(dist)
    assert sys.argv[3:] in ([],['--edits'])
    edits=bool(sys.argv[3:])
    script='ubuntu-protected-edit-guest.py' if edits else 'ubuntu-policy-panel-guest.py'
    if edits:
        files[script]=(root/'tests'/script).read_bytes()
        files['protected-edit-fixture.js']=edit_bundle()
    result=dict(testOnly=True,userProfile=False,systemTorChanged=False,installed=False,accepted=False,cleanup=False,
                sha256={k:hashlib.sha256(v).hexdigest() for k,v in files.items()})
    helper=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert sha(helper['MESH'])==helper['MESH_SHA']
    config=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))['node2']
    ssh=runpy.run_path(str(helper['MESH']))['PinnedSSH']({**config,'authTimeout':45})
    try:
        stage=qa['Stage']('node2',ssh,files)
        guest=qa['GeckoGuest'](stage,script)
        row=json.loads(guest.stdout.readline())
        guest.finish()
        result['observation']=row
        qa['assert_no_stage_processes'](ssh,[stage.directory,guest.profile])
        stage.cleanup()
        guest.cleanup_profile()
        result['cleanup']=True
        required=(['trust','mark','approve','devicePrepare','deviceReceive','deviceSyncNoSyntheticEdit','revoke','remove','restart','secretAndTransfer',
                   'singleLogin','noSyntheticUnlock','fastDevicePrepare','fastDeviceReceive','fastStaysLocked','panicClosed','wrongPasswordDenied'] if edits else
            ['restart','realProfileClickAndOwnedTorExit','realPanicClick','legacyAndUngesturedWritesBlocked',
             'accountLockClickWaitsForStop','reopenedAccount','passwordChangedWithSameIdentity','ordinaryRename'])
        result['accepted']=row.get('ok') is True and all(row['checks'].get(k) is True for k in required)
    finally:
        ssh.close()
        with out.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
    print(result.get('observation'))
    assert result['accepted']

if __name__=='__main__':main()
