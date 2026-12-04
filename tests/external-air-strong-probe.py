"""Add bounded backend readback to the unchanged real six-phase PCM fixture."""
from pathlib import Path
import runpy
import time

HERE = Path(__file__).absolute().parent
BASE = runpy.run_path(str(HERE / 'external-air-noise-probe.py'))
require = BASE['require']
BACKENDS = ('rnnoise', 'rnnoise-fallback', 'dpdf-ceiling', 'priming', 'off', 'music', 'balanced', 'strong')


def processing_snapshot(state):
    """Never return room, peer, display text, error text, addresses or PID."""
    require(isinstance(state, dict) and state.get('phase') == 'connected', 'Connected native state required')
    data = state.get('noiseProcessing')
    require(isinstance(data, dict), 'Verified optional pipeline not exposed by native Session')
    require(data.get('requestedMode') in ('off', 'balanced', 'strong', 'music') and
            data.get('backend') in BACKENDS, 'Unknown processing state')
    result = {name: data[name] for name in ('requestedMode', 'backend')}
    for name in ('workerReady', 'workerFailed', 'ownedProcessPending', 'activationPending'):
        require(type(data.get(name)) is bool, 'Invalid processing flag')
        result[name] = data[name]
    for name in ('extraTimelineDelaySamples', 'strictPauseFrames', 'safePauseStarts'):
        value = data.get(name)
        require(type(value) is int and 0 <= value <= 2**53-1, 'Invalid processing counter')
        result[name] = value
    result['advancedStrong'] = (result['requestedMode'] == 'strong' and result['backend'] == 'dpdf-ceiling'
        and result['workerReady'] and not result['workerFailed'] and not result['activationPending'])
    return result


def evidence_passes(preset, samples):
    if not samples or len(samples) > 128:
        return False
    try:
        checked = [processing_snapshot({'phase': 'connected', 'noiseProcessing': s}) for s in samples]
    except (ValueError, TypeError):
        return False
    if any(s.get('requestedMode') != preset or s.get('workerFailed') is not False for s in checked):
        return False
    if preset == 'strong':
        return all(s.get('advancedStrong') is True for s in checked)
    allowed = {'off': {'off'}, 'music': {'music'}, 'balanced': {'rnnoise', 'balanced'}}
    return preset in allowed and all(s['backend'] in allowed[preset] for s in checked)


def extend_probe(base):
    class StrongProbe(BASE['extend_probe'](base)):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.strong_samples = []
            self.strong_next = 0.

        def processing(self):
            start = time.monotonic()
            # Only the small public processing status leaves the browser.
            state = self.ui.b.panel('const r=await win.altNetVoice.air("airPoll","{}");return {phase:r?.state?.phase,noiseProcessing:r?.state?.noiseProcessing};')
            sample = processing_snapshot(state)
            sample['queryMs'] = round((time.monotonic() - start) * 1000, 3)
            require(len(self.strong_samples) < 128, 'Processing sample quota')
            self.strong_samples.append(sample)
            return sample

        def do(self, op, cmd):
            if op == 'av_noise_prepare':
                result = super().do(op, cmd)
                self.strong_samples = []
                if result['preset'] == 'strong':
                    # The prior phase has ended in real digital silence. No
                    # DSP reset or invented VAD threshold: wait for actual policy.
                    deadline = time.monotonic() + 10
                    while True:
                        sample = self.processing()
                        if sample['advancedStrong']:
                            break
                        require(not sample['workerFailed'] and time.monotonic() < deadline,
                                'Advanced Strong was not activated before measured source')
                        time.sleep(.25)
                    # Startup waiting is evidence, not part of measured samples.
                    result['activationSamples'] = self.strong_samples
                    self.strong_samples = [sample]
                else:
                    # Preserve the tagged 60 ms tail of a prior Strong epoch.
                    # Start the next fixed source only after its new mode is visible.
                    deadline = time.monotonic() + 2
                    while True:
                        sample = self.processing()
                        if evidence_passes(result['preset'], [sample]):
                            break
                        require(time.monotonic() < deadline, 'Preset backend did not settle')
                        time.sleep(.1)
                    result['activationSamples'] = self.strong_samples
                    self.strong_samples = [sample]
                self.strong_next = time.monotonic() + 1
                return result
            if op == 'av_noise_progress':
                result = super().do(op, cmd)
                if time.monotonic() >= self.strong_next:
                    self.processing()
                    self.strong_next = time.monotonic() + 1
                return result
            if op == 'av_noise_finish':
                self.processing()
                result = super().do(op, cmd)
                result['processingEvidence'] = dict(samples=list(self.strong_samples),
                    expectedBackendObserved=evidence_passes(result['preset'], self.strong_samples),
                    perFrameBackendProof=False, sampleIntervalSeconds=1,
                    failedWorkerFlagMustRemainFalse=True)
                return result
            return super().do(op, cmd)
    return StrongProbe
