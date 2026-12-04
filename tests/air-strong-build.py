"""Exercise the normal browser assembler and offline optional installer on Ubuntu22.

This is build/install and owned-worker wiring evidence, not acoustic acceptance.
Only fixed public inputs are downloaded, before the offline build/install steps.
"""
import argparse,asyncio,hashlib,io,json,os,runpy,stat,subprocess,sys,tarfile,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE='dd544aaa06ba4bd7361e62bb8d1073ba9627e3d6'
UPSTREAM='19bcdf86a90d8b7aa1f1c4c279ff88dd7ad18b4115c4d358075d45b9818f733e'
STAGE=Path('/usr/lib/altnet-strong-build-proof')
TOR=dict(url='https://archive.torproject.org/tor-package-archive/torbrowser/16.0.3/tor-browser-linux-x86_64-16.0.3.tar.xz',bytes=150304096,sha256='b039d69954c941c3e36fb8139418acad9bc19c11018a9eb6cfcabb5a62fddabe')
sha=lambda b:hashlib.sha256(b).hexdigest()

def need(condition,message):
    if not condition:raise ValueError(message)

def save(path,data):
    with path.open('x',encoding='utf-8') as stream:json.dump(data,stream,indent=2,allow_nan=False)

def download(row,path):
    need(type(row['bytes']) is int and 0<row['bytes']<=160*1024*1024,'input quota')
    url=row['url'];need(url.startswith(('https://archive.torproject.org/','https://files.pythonhosted.org/','https://huggingface.co/')),'input URL')
    digest=hashlib.sha256();count=0
    with urllib.request.urlopen(url,timeout=60) as response,path.open('xb') as stream:
        final=response.geturl()
        need(final.startswith(('https://archive.torproject.org/','https://files.pythonhosted.org/','https://huggingface.co/','https://cdn-lfs','https://cas-bridge.xethub.hf.co/','https://us.aws.cdn.hf.co/')),'redirect host')
        while True:
            data=response.read(min(1024*1024,row['bytes']+1-count))
            if not data:break
            count+=len(data);need(count<=row['bytes'],'input overflow');digest.update(data);stream.write(data)
    need(count==row['bytes'] and digest.hexdigest()==row['sha256'],'input digest')

def inventory(root):
    result={}
    for path in sorted(root.rglob('*')):
        info=path.lstat();rel=path.relative_to(root).as_posix()
        need(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode),'unexpected installed member')
        result[rel]=dict(mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,kind='file' if path.is_file() else 'directory')
        if path.is_file():result[rel].update(bytes=info.st_size,sha256=sha(path.read_bytes()))
    return result

def source_guard():
    run=lambda *a:subprocess.check_output(['git',*a],cwd=ROOT).decode().strip()
    need(run('rev-parse','HEAD^')==BASE,'source parent')
    changed=set(run('diff','--name-only',BASE,'HEAD').splitlines())
    need(changed=={'tests/air-strong-build.py','.github/workflows/air-strong-build.yml'},'QA-only source scope')
    need(sha((ROOT/'optional/strong/upstream.json').read_bytes())==UPSTREAM,'input manifest')
    return dict(baseCommit=BASE,commit=run('rev-parse','HEAD'),productSourceUnchanged=True)

def prepare(work):
    work.mkdir(mode=0o700,parents=True,exist_ok=False)
    save(work/'source.json',source_guard())
    upstream=json.loads((ROOT/'optional/strong/upstream.json').read_bytes())
    wheels=work/'wheels';wheels.mkdir()
    download(TOR,work/'tor.tar.xz')
    for row in upstream['wheels']:download(row,wheels/row['name'])
    download(upstream['model'],work/'model.onnx')
    save(work/'inputs.json',dict(tor=TOR['sha256'],wheelCount=len(upstream['wheels']),model=upstream['model']['sha256']))

def extract_standard(work):
    need(os.geteuid()==0 and not STAGE.exists(),'new root stage only')
    STAGE.mkdir(mode=0o755)
    archive=work/'browser.tar.gz'
    count=total=0;seen=set()
    with tarfile.open(archive,'r:gz') as stream:
        for item in stream:
            parts=Path(item.name).parts
            need(parts and parts[0]=='altnet-browser' and '..' not in parts and not item.name.startswith('/') and item.name not in seen,'archive path')
            seen.add(item.name);count+=1;total+=item.size
            need(count<=1000 and total<1024*1024*1024 and (item.isdir() or item.isfile()),'archive bound/type')
            target=STAGE/item.name
            if item.isdir():target.mkdir(parents=True,exist_ok=True,mode=0o755);continue
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o755)
            with target.open('xb') as out:out.write(stream.extractfile(item).read())
            target.chmod(0o755 if item.mode&0o111 else 0o644)
    tools=STAGE/'tools/strong';tools.mkdir(parents=True,mode=0o755)
    # Actual trusted source tree for the ordinary installer, copied from the
    # exact checked commit before sudo. No writable input supplies tool code.
    for name in ('install.py','build.py','verify.py','archive.py'):
        (tools/name).write_bytes((ROOT/'tools/strong'/name).read_bytes());(tools/name).chmod(0o644)
    app=STAGE/'altnet-browser/Browser/altnet-linux'
    for name in ('voice_transport.py','air_strong_loader.py'):
        need((app/name).read_bytes()==(ROOT/'browser/tor-browser/linux'/name).read_bytes(),'assembled core')
    need(not (app/'air-strong-test').exists(),'base contains optional model')
    save(work/'stock-tree.json',inventory(STAGE/'altnet-browser'))
    save(work/'assembly.json',dict(archiveSha256=sha(archive.read_bytes()),archiveBytes=archive.stat().st_size,members=count,expandedBytes=total,loaderIncluded=True,optionalRuntimeAbsent=True))

async def probe(work,enabled):
    need(os.geteuid()!=0,'actual unprivileged Session')
    app=STAGE/'altnet-browser/Browser/altnet-linux'
    sys.path.insert(0,str(app))
    import voice_transport as voice
    row=dict(enabled=enabled,actualDefaultSession=True,factoryInjected=False,controls=[])
    for mode in ('off','music','balanced'):
        session=voice.Session();baseline=voice.MicrophoneFilter()
        need(bool(session.strong_factory)==enabled,'ordinary factory availability')
        session.phase='connected';session.noise.configure(mode);baseline.configure(mode)
        try:
            for i in range(10):
                pcm=(int(1000 if i%2 else -1000)).to_bytes(2,'little',signed=True)*960
                actual=await session.noise.process(pcm) if enabled else (session.noise.process(pcm),False)
                need(actual[0]==baseline.process(pcm) and not actual[1],'ordinary exact RN')
            need(session.strong_loading is None,'ordinary spawned child')
            if enabled:need(session.noise.worker.process_handle is None,'ordinary worker')
            row['controls'].append(dict(mode=mode,records=10,exactRn=True,spawned=False))
        finally:await session.close_strong()
    if enabled:
        session=voice.Session();session.phase='connected'
        need(session.noise.worker.process_handle is None,'eager child')
        session.noise.configure('strong')
        try:
            need(await asyncio.wait_for(session.strong_loading,7),'worker startup')
            child=session.noise.worker.process_handle
            # Only wiring/ownership: silence is not acoustic quality evidence.
            for i in range(20):
                pcm,used=await session.noise.process(bytes(1920))
                need(len(pcm)==1920,'worker record size')
                await asyncio.sleep(.020)
            state=session.noise.status()
            need(state['backend']=='dpdf-ceiling' and state['workerReady'] and not state['workerFailed'],'actual backend')
            row.update(actualBackend=state['backend'],records=20,workerReady=True)
        finally:await session.close_strong()
        need(child.returncode is not None and session.noise.worker.process_handle is None,'owned child not reaped')
        row['ownedChildReaped']=True
    save(work/('enabled-probe.json' if enabled else 'stock-probe.json'),row)

def final(work):
    before=json.loads((work/'stock-tree.json').read_bytes());after=inventory(STAGE/'altnet-browser')
    prefix='Browser/altnet-linux/air-strong-test'
    need({k:v for k,v in after.items() if not (k==prefix or k.startswith(prefix+'/'))}==before,'ordinary browser changed')
    report=runpy.run_path(str(ROOT/'tools/strong/verify.py'))['verify'](work/'addon')
    manifest=json.loads((ROOT/'optional/strong/manifest.json').read_bytes())
    folder=STAGE/'altnet-browser'/prefix
    for name,row in manifest['files'].items():
        raw=(folder/name).read_bytes();need(len(raw)==row['bytes'] and sha(raw)==row['sha256'],'installed payload')
    need((folder/'manifest.json').read_bytes()==(ROOT/'optional/strong/manifest.json').read_bytes(),'installed manifest')
    expected=set(manifest['files'])|{'manifest.json'}
    need({p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}==expected,'unexpected addon file')
    stock=json.loads((work/'stock-probe.json').read_bytes());enabled=json.loads((work/'enabled-probe.json').read_bytes())
    need(not stock['enabled'] and enabled['workerReady'] and enabled['ownedChildReaped'],'probe completeness')
    dry=json.loads((work/'install-dry.json').read_bytes());actual=json.loads((work/'install.json').read_bytes())
    need(dry['dryRun'] and not dry['installed'] and actual['installed'] and not actual['coreFilesChanged'],'install result')
    save(work/'result.json',dict(schema='altnet-standard-strong-build-v1',source=json.loads((work/'source.json').read_bytes()),
        standardAssembler=True,offlineBuilder=True,actualInstaller=True,installerDryRun=True,baseBrowserPreserved=True,
        optionalFiles=len(expected),optionalBytes=sum(r['bytes'] for r in manifest['files'].values())+(folder/'manifest.json').stat().st_size,
        assembly=json.loads((work/'assembly.json').read_bytes()),package=report,stock=stock,enabled=enabled,
        acceptedBuildAndWiring=True,acousticAcceptance=False,productAccepted=False))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','extract','stock','enabled','final']);parser.add_argument('work',type=Path)
    a=parser.parse_args()
    if a.action=='prepare':prepare(a.work)
    elif a.action=='extract':extract_standard(a.work)
    elif a.action in ('stock','enabled'):asyncio.run(probe(a.work,a.action=='enabled'))
    else:final(a.work)
