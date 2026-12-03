"""Rebuild the offline addon and bind it to a measured native prerequisite."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tarfile

HERE=Path(__file__).absolute().parent
PROOF_SHA='5d55ba17832cde44bf0de1893c7407c9d3950fda5d4ae1555139e72a2112bc50'
BASE='903776cb3dfab6de6d8e8a8f4966f0e79a0f6313'


def load_builder():
    spec=importlib.util.spec_from_file_location('offline_addon_builder',HERE/'build.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def checked_proof(builder):
    proof=json.loads(builder.pinned(HERE/'pilot-proof.json',PROOF_SHA))
    assert proof['schema']=='altnet-strong-addon-prerequisite-v1'
    assert proof['commit']=='6aac6492df9ce4c46fb2d645349ee45bf494f203'
    assert proof['runId']==47222285065 and proof['jobId']==144667380800
    assert proof['baseCommit']==BASE and proof['conclusion']=='success'
    for key in ('accepted','nativeReadyForSeparateAddonIntegrationTest','allSelectedSpeechPassed',
                'selectedNoisePassed','pcmSpeechTrainIndependentlyRecomputed','frozenCriterionArithmeticRecomputed'):
        assert proof[key] is True
    assert proof['productAccepted'] is False
    return proof


def make_package(wheels, model, source, output):
    assert not output.exists()
    b=load_builder();proof=checked_proof(b)
    output.mkdir(mode=0o700,parents=True)
    projects=output/'projects';projects.mkdir()
    pilot=projects/'air-noise-strong-pilot';pilot.mkdir()
    shutil.copyfile(HERE/'pilot-preparation.json',pilot/'preparation.json')
    prep=json.loads(b.pinned(pilot/'preparation.json',b.PREP_SHA))
    for name in (*b.MODULES,'voice_transport.py'):
        assert proof['runtimeSha256'][name]==prep['files']['tests/fixtures/strong-pilot/'+name]['sha256']
    required=['tests/fixtures/strong-pilot/'+n for n in (*b.MODULES,'voice_transport.py')]
    required += ['tests/qa-strong-inputs/fixtures/air-noise-dpdfnet-upstream.json']
    required += ['tests/qa-strong-inputs/fixtures/licenses/'+n for n in ('LICENSE','model-card.md')]
    for rel in required:
        target=pilot/'candidate'/rel;target.parent.mkdir(parents=True,exist_ok=True)
        row=prep['files'][rel]
        target.write_bytes(b.pinned(source/rel,row['sha256'],row['bytes']))
    wheel_target=projects/'air-noise-runtime/verified-wheels';wheel_target.mkdir(parents=True)
    upstream=json.loads((pilot/'candidate/tests/qa-strong-inputs/fixtures/air-noise-dpdfnet-upstream.json').read_bytes())
    for row in upstream['wheels']:
        (wheel_target/row['name']).write_bytes(b.pinned(wheels/row['name'],row['sha256'],row['bytes']))
    model_target=projects/'air-noise-dpdfnet/verified-model/dpdfnet2_48khz_hr.onnx';model_target.parent.mkdir(parents=True)
    model_target.write_bytes(b.pinned(model,upstream['model']['sha256'],upstream['model']['bytes']))
    b.P=projects;b.PILOT=pilot
    pending=output/'pending';pending_receipt=b.build(pending)
    with tarfile.open(pending/pending_receipt['archive'],'r:gz') as archive:
        payload={m.name:archive.extractfile(m).read() for m in archive if m.isfile()}
    manifest=json.loads(payload['air-strong-test/manifest.json'])
    assert manifest['nativeReady'] is False and manifest['productAccepted'] is False
    manifest['nativeReady']=True
    manifest.pop('pending')
    manifest['readinessScope']='Enabled only for isolated addon integration QA; no product acceptance'
    manifest['nativePrerequisite']=dict(proofSha256=PROOF_SHA,commit=proof['commit'],runId=proof['runId'],
                                      artifactSha256=proof['artifactSha256'],summarySha256=proof['summarySha256'])
    manifest_raw=b.canonical(manifest)
    loader=(HERE/'templates/loader.py').read_text(encoding='utf-8').replace('__MANIFEST_SHA__',b.sha(manifest_raw)).encode()
    hook=(HERE/'templates/voice_hook.py').read_text(encoding='utf-8').replace('__LOADER_SHA__',b.sha(loader))
    original=(pilot/'candidate/tests/fixtures/strong-pilot/voice_transport.py').read_bytes()
    voice=b.overlay_voice(original,hook)
    payload.update({'air-strong-test/manifest.json':manifest_raw,'air_strong_loader.py':loader,'voice_transport.py':voice})
    enabled=output/'enabled';enabled.mkdir()
    archive=enabled/pending_receipt['archive']
    b.deterministic_archive(payload,archive)
    receipt=dict(pending_receipt,nativeReady=True,productAccepted=False,
                 archiveBytes=archive.stat().st_size,archiveSha256=b.sha(archive.read_bytes()),
                 expandedBytes=sum(map(len,payload.values())),manifestSha256=b.sha(manifest_raw),
                 loaderSha256=b.sha(loader),voiceSha256=b.sha(voice),prerequisiteProofSha256=PROOF_SHA,
                 payloadInventorySha256=b.sha(b.canonical({n:dict(bytes=len(x),sha256=b.sha(x)) for n,x in sorted(payload.items())})))
    (enabled/'build-receipt.json').write_bytes(b.canonical(receipt))
    (enabled/'manifest.json').write_bytes(manifest_raw)
    verify_spec=importlib.util.spec_from_file_location('addon_archive_verify',HERE/'verify.py')
    verifier=importlib.util.module_from_spec(verify_spec);verify_spec.loader.exec_module(verifier)
    assert verifier.verify(enabled)['verified'] is True
    (output/'prepare.json').write_bytes(b.canonical(receipt))
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--wheels',required=True,type=Path)
    parser.add_argument('--model',required=True,type=Path)
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    a=parser.parse_args()
    print(json.dumps(make_package(a.wheels,a.model,a.source,a.output),indent=2))
