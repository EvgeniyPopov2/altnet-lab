"""Same live acoustic scenario with explicit immutable addon provenance."""
from pathlib import Path
import hashlib
import json
import os
import re
import runpy
import sys

HERE = Path(__file__).absolute().parent
BASE = runpy.run_path(str(HERE / 'external-air-noise-live.py'))
BASE_NEW = BASE['new_report']
CURRENT_PUBLIC = None


def stage_proof():
    # This file is installed by the stage controller after byte verification;
    # no local model path, PID, room or invitation enters the public report.
    data = CURRENT_PUBLIC if CURRENT_PUBLIC is not None else json.loads((HERE / 'strong-stage-public.json').read_bytes())
    if data.get('schema') != 'altnet-strong-live-stage-v1' or data.get('variant') != 'enabled':
        raise ValueError('Verified enabled stage required')
    for key in ('addonArchiveSha256', 'addonNativeReceiptSha256', 'baseArchiveSha256',
                'stageVoiceSha256', 'manifestSha256', 'loaderSha256'):
        if not isinstance(data.get(key), str) or not re.fullmatch('[a-f0-9]{64}', data[key]):
            raise ValueError('Exact stage digest missing')
    if not isinstance(data.get('baseCommit'), str) or not re.fullmatch('[a-f0-9]{40}', data['baseCommit']):
        raise ValueError('Exact source missing')
    if data.get('nativeAddonVerified') is not True or data.get('isolatedStageVerified') is not True:
        raise ValueError('Stage proof incomplete')
    allowed = ('schema', 'variant', 'addonArchiveSha256', 'addonNativeReceiptSha256', 'baseArchiveSha256',
               'baseCommit', 'stageVoiceSha256', 'manifestSha256', 'loaderSha256',
               'nativeAddonVerified', 'isolatedStageVerified')
    return {key: data[key] for key in allowed}


def new_report(role, api):
    report = BASE_NEW(role, api)
    proof = stage_proof()
    if proof['baseCommit'] != report['sourceCommit'] or proof['baseArchiveSha256'] != report['archiveSha256']:
        raise ValueError('Stage and verified base differ')
    report.update(schema='altnet-live-strong-addon-v1', isolatedStage=proof,
                  installedProductChanged=False, optionalAddonUnderTest=True,
                  runtimeModelDownload=False, comparison='same sources against retained stock Strong; different calls')
    return report


def actual_backend_observed(report):
    phases = report.get('phases', [])
    return (len(phases) == 6 and all(p.get('processingEvidence', {}).get('expectedBackendObserved') is True
                                   for p in phases))


def diagnostic_complete(report):
    # A fallback is still a valid captured measurement. It cannot become a
    # claim that the advanced backend passed the acoustic experiment.
    return BASE['diagnostic_complete'](report)


prepare = BASE['prepare']
runner = BASE['runner']
BASE_HOST = BASE['host']
BASE_MAIN = BASE['main']

# Only report provenance changes. Runtime phase ordering, source clocks,
# permission/cleanup and acoustic criteria stay in the inherited functions.
for function in (BASE_HOST, BASE_MAIN):
    function.__globals__['new_report'] = new_report


def host(endpoint, slot, wait, mark, api):
    global CURRENT_PUBLIC
    # This value comes from the actual successful owned stage create/readback,
    # never from a static assertion in the checkout.
    CURRENT_PUBLIC = endpoint.stage_public
    try:
        return BASE_HOST(endpoint, slot, wait, mark, api)
    finally:
        CURRENT_PUBLIC = None


def main(api):
    if len(sys.argv) > 1 and sys.argv[1] == 'install':
        try:
            cfg = json.loads(os.environ.pop('QA_TRANSFER'))
            api['install'](cfg)
        except Exception as error:
            print(json.dumps({'installationCompleted': False, 'failureType': type(error).__name__}))
            raise SystemExit(1) from None
        return
    return BASE_MAIN(api)
