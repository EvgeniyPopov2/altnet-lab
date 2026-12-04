"""Сборка необязательного Strong из локальных закреплённых wheel и модели."""
import argparse
import json
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OPTIONAL=ROOT/'optional/strong'
APP=ROOT/'browser/tor-browser/linux'
MANIFEST_SHA='751392095b6ac2925b8adc74bd43d5601101cde470a8760f59131cb548234704'
UPSTREAM_SHA='19bcdf86a90d8b7aa1f1c4c279ff88dd7ad18b4115c4d358075d45b9818f733e'
VOICE_SHA='bb565868c510b8099c1278ffe3c667366638d14f8778fff4527218f79025235a'
LOADER_SHA='d079cea82273230159b2bac2299ebdd0f15c1f66496b889404cd0bd0e512b3f3'
INVENTORY_SHA='31c14857c0e15310ebc39cde9fab9b6a2fb5e700de5ffb8622b1eb97207b2ee0'
MODULES=('air_strong.py','air_noise_worker.py','air_dpdf.py','air_noise_ceiling.py','air_dpdf_ceiling.py')
A=runpy.run_path(str(HERE/'archive.py'))


def build(wheels,model,output):
    wheels,model,output=map(Path,(wheels,model,output))
    if output.exists():raise FileExistsError('exclusive output required')
    manifest_raw=A['pinned'](OPTIONAL/'manifest.json',MANIFEST_SHA)
    manifest=json.loads(manifest_raw)
    if manifest['nativeReady'] is not True or manifest['productAccepted'] is not False:
        raise ValueError('test addon scope')
    upstream=json.loads(A['pinned'](OPTIONAL/'upstream.json',UPSTREAM_SHA))
    payload={}
    for row in upstream['wheels']:
        contents=A['wheel_members'](A['pinned'](wheels/row['name'],row['sha256'],row['bytes']))
        for name,data in contents.items():
            key='runtime/'+name
            if key in payload:raise ValueError('wheel collision')
            payload[key]=data
    payload['dpdfnet2_48khz_hr.onnx']=A['pinned'](model,upstream['model']['sha256'],upstream['model']['bytes'])
    for name in MODULES:
        row=manifest['files'][name]
        payload[name]=A['pinned'](OPTIONAL/'src'/name,row['sha256'],row['bytes'])
    for name,row in manifest['files'].items():
        if name.startswith('licenses/'):
            payload[name]=A['pinned'](OPTIONAL/name,row['sha256'],row['bytes'])
    actual={name:dict(bytes=len(data),sha256=A['sha'](data)) for name,data in sorted(payload.items())}
    if actual!=manifest['files']:raise ValueError('payload inventory differs from measured package')
    files={'air-strong-test/'+name:data for name,data in payload.items()}
    files['air-strong-test/manifest.json']=manifest_raw
    files['air_strong_loader.py']=A['pinned'](APP/'air_strong_loader.py',LOADER_SHA)
    files['voice_transport.py']=A['pinned'](APP/'voice_transport.py',VOICE_SHA)
    inventory={name:dict(bytes=len(data),sha256=A['sha'](data)) for name,data in sorted(files.items())}
    if A['sha'](A['canonical'](inventory))!=INVENTORY_SHA:raise ValueError('complete payload differs')
    output.mkdir(parents=True)
    archive=output/'altnet-strong-test-ubuntu22.04-py310-x86_64.tar.gz'
    A['deterministic_archive'](files,archive)
    receipt=dict(schema='altnet-strong-addon-build-v1',archive=archive.name,
        archiveSha256=A['sha'](archive.read_bytes()),archiveBytes=archive.stat().st_size,
        expandedBytes=sum(map(len,files.values())),fileCount=len(files),
        manifestSha256=MANIFEST_SHA,voiceSha256=VOICE_SHA,loaderSha256=LOADER_SHA,
        payloadInventorySha256=INVENTORY_SHA,nativeReady=True,productAccepted=False,
        allWheelRecordsVerified=True,archiveAllBytesVerified=True,licensesRetained=True,
        runtimeExecuted=False,installed=False,offlineInputsOnly=True,
        evidenceSha256=A['sha']((OPTIONAL/'evidence.json').read_bytes()))
    (output/'manifest.json').write_bytes(manifest_raw)
    (output/'build-receipt.json').write_bytes(A['canonical'](receipt))
    verified=runpy.run_path(str(HERE/'verify.py'))['verify'](output)
    if verified['verified'] is not True:raise ValueError('archive verification')
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheels',required=True,type=Path)
    parser.add_argument('--model',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(build(args.wheels,args.model,args.output),indent=2))
