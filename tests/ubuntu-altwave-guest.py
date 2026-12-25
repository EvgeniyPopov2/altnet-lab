"""AltWave native playback test. Run only on an isolated Xvfb display in /dev/shm."""
from pathlib import Path
import array,math,zipfile,runpy,os,shutil,time,secrets,json,subprocess
root=Path(__file__).parent.resolve()
assert root.parent==Path("/dev/shm") and root.name.startswith("altwave-")
assert os.geteuid()!=0 and root.stat().st_uid==os.geteuid() and root.stat().st_mode&0o077==0
assert os.environ.get("DISPLAY","").startswith(":")
app=runpy.run_path(str(root/'ubuntu-workspace.py'))
original=Path("/opt/altnet-browser")
home=root/"home"
home.mkdir(mode=0o700)
os.environ.update(HOME=str(home),TMPDIR=str(root),XDG_CONFIG_HOME=str(home/'cfg'),XDG_RUNTIME_DIR=str(home),MOZ_DISABLE_NONLOCAL_CONNECTIONS="1",MOZ_CRASHREPORTER_DISABLE="1")
appdir=root/'app'
source=original/'Browser'/'omni.ja'
shutil.copytree(original,appdir,ignore=lambda path,names: ["omni.ja"] if Path(path)==source.parent else [])
with zipfile.ZipFile(source) as z,zipfile.ZipFile(appdir/'Browser/omni.ja','w',zipfile.ZIP_DEFLATED,compresslevel=1) as out:
    prefix='altnet-workspace-client/'
    modules={"moz-src/browser/components/abouttor/"+name:root/name for name in json.loads((root/'modules.json').read_text())}
    for name in z.namelist():
        if name.startswith(prefix):continue
        if name not in modules:out.writestr(name,z.read(name))
    for k,p in modules.items():out.writestr(k,p.read_bytes())
    out.writestr(prefix+'index.html','<!doctype html><html lang="ru"><head><meta charset="utf-8"/><title>AltNet</title></head><body><div id="root"></div><script src="/test.js" type="module"></script></body></html>')
    out.writestr(prefix+'test.js',(root/'test.js').read_bytes())
click=runpy.run_path(str(root/"ubuntu-password-driver.py"))["click"]
password=secrets.token_urlsafe(27)
print('Test package ready',flush=True)
wait=app["wait"]
try:
 with app['sound'](root):
    for second in (False,True):
        with app['session'](root,headless=False,executable=appdir/'altnet-browser',require_tor_status=False) as b:
            print("Panel",second,flush=True)
            def loaded():
                return b.panel('return !!win.startTest;')
            wait(loaded,"test js",22)
            b.panel('win.startTest(args[0],args[1]);return true;',password,second)
            prev=[]
            samples=root/("audio"+str(second)+".pcm")
            assert os.environ["PULSE_SERVER"].endswith("/pa/socket") and os.environ["PULSE_SINK"]=="speakers"
            pcm=samples.open('wb')
            proc=subprocess.Popen(["parec","--device=speakers.monitor","--latency-msec=40","--raw","--format=s16le","--channels=1","--rate=16000"],stdout=pcm,stderr=subprocess.DEVNULL)
            def ended():
                step,failure,data=b.panel('return ["step","error","result"].map(k=>win.document.body.dataset[k]||"");')
                if failure:raise RuntimeError(failure)
                if step not in prev:
                    print("Step",step,flush=True)
                    prev.append(step)
                    if step=="click":click(b,"#play")
                return data
            try:
                result=json.loads(wait(ended,"audio",90))
                time.sleep(.45)
            finally:
                proc.terminate();proc.wait(timeout=5);pcm.close()
            audio=array.array("h",samples.read_bytes())
            levels=[round(math.sqrt(sum(float(v)**2 for v in audio[i:i+1600])/1600)) for i in range(0,len(audio)-1599,1600)]
            nonzero=[i for i,n in enumerate(levels) if n>60]
            print("signal",len(nonzero),max(levels,default=0),flush=True)
            assert len(nonzero)>30
            first,last=nonzero[0],nonzero[-1]
            data=levels[first:last+1]
            avg=lambda xs:round(sum(xs)/len(xs))
            result["rms"]=rms=[avg(data[:4]),avg(data[len(data)//2-4:len(data)//2+4]),avg(data[-4:])]
            print("envelope",rms,flush=True)
            assert max(rms[0],rms[-1])<rms[1]*.8
            print("PASS",json.dumps(result),flush=True)
except Exception as error:
    print("error",str(error)[:350],flush=True)
    for name in ["firefox.log","pulse.log"]:
        f=root/name
        if f.is_file():print(name,f.read_text(errors="replace")[-550:],flush=True)
    raise
