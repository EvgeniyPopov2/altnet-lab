"""Подготовить одноразовый стенд с актуальной панелью. Ничего не устанавливает."""
from pathlib import Path
import hashlib,json,runpy,subprocess,sys

root=Path(__file__).resolve().parents[1]
qa=runpy.run_path(str(root/'tests/verify-policy-panel-node2.py'))
base=qa['qa']['QA'].resolve()
dist=Path(sys.argv[1]).resolve(strict=True)
tag=sys.argv[2]
assert dist.parent==base and tag.isdigit()
dest=base/('overlay-policy-v'+tag)
bundle=base/('gecko-tor-receiver-external-v'+tag+'.js')
manifest=base/('gecko-tor-receiver-source-manifest-v'+tag+'.json')
sender=base/('gecko-tor-sender-external-driver-v'+tag+'.js')
sender_manifest=base/('gecko-tor-driver-source-manifest-v'+tag+'.json')
assert not any(f.exists() for f in (dest,bundle,manifest,sender,sender_manifest))
files=qa['build'](dist)
dest.mkdir()
for name in ['omni.ja','contact_air.py','contact_sync.py']:
    with (dest/name).open('xb') as f:f.write(files[name])
hashes={p.name:qa['sha'](p) for p in dest.iterdir()}
(dest/'manifest.json').write_text(json.dumps(dict(testOnly=True,installed=False,files=hashes),indent=2),encoding='utf-8')
js="""
const esbuild=require('esbuild'),fs=require('fs'),crypto=require('crypto');
const r=esbuild.buildSync({entryPoints:['../../tests/gecko-tor-receiver-external-fixture.mjs'],bundle:true,
  format:'iife',globalName:'AltTorReceiverFixture',platform:'browser',target:'firefox128',metafile:true,
  nodePaths:[process.cwd()+'/node_modules'],write:false});
const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
const bundle=r.outputFiles[0].contents;
const inputs=Object.fromEntries(Object.keys(r.metafile.inputs).map(name=>[name,hash(fs.readFileSync(name))]));
fs.writeFileSync(process.argv[1],bundle,{flag:'wx'});
fs.writeFileSync(process.argv[2],JSON.stringify({testOnly:true,input_sha256:inputs,bundle_sha256:hash(bundle)},null,2),{flag:'wx'});
"""
subprocess.run(['node','-e',js,str(bundle),str(manifest)],cwd=root/'ui/altnet-ui',check=True)
driver=js.replace('gecko-tor-receiver-external-fixture.mjs','gecko-tor-sender-external-driver.mjs').replace('AltTorReceiverFixture','AltTorSenderDriver')
subprocess.run(['node','-e',driver,str(sender),str(sender_manifest)],cwd=root/'ui/altnet-ui',check=True)
print('sender',qa['sha'](sender))
print('panel',hashes['omni.ja'])
print('receiver',qa['sha'](bundle))
print('guest',qa['sha'](root/'tests/ubuntu-gecko-tor-external-receiver-guest.py'))
