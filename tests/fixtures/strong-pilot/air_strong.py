"""QA-only strong controller: one owned worker and continuous RNNoise fallback.

No device, subprocess, model import, or network activity on import. The caller
supplies the reviewed worker and the installed MicrophoneFilter factory.
"""
from collections import deque

FRAME = 1920
ZERO = bytes(FRAME)
DELAY = 2880  # 60 ms: native DPDF50 + reviewed wet ceiling10.
MODES = ('off', 'balanced', 'strong', 'music')


class StrongPipeline:
    def __init__(self, filter_factory, worker):
        self.worker = worker
        self.on_strong = None
        self.baseline = filter_factory()
        self.strong = filter_factory()
        self.balanced = filter_factory()
        self.mode = 'off'
        self.closed = self.busy = False
        self.generation = 0
        self.safe_pause_starts = 0
        self.last_safe_pause_record = None
        self.reset()

    def configure(self, mode):
        if mode not in MODES:
            raise ValueError('Unknown noise mode')
        # A preset applies to newly captured records; previously captured
        # records keep their own mode and the epoch's original time axis.
        self.mode = mode
        self.baseline.configure(mode)
        if mode == 'strong' and self.on_strong is not None:
            self.on_strong()

    def reset(self):
        self.generation += 1
        self.input_records = 0
        self._clear_history()

    def _clear_history(self):
        self.armed = None
        self.strict_pause_frames = 0
        self.activate_next = False
        self.model_active = False
        self.last_backend = 'rnnoise'
        self.raw = deque([ZERO] * 3)
        self.tags = deque([None] * 3)
        self.rn_strong = deque([ZERO] * 2)
        self.rn_balanced = deque([ZERO] * 2)
        for filter_ in (self.baseline, self.strong, self.balanced):
            filter_.reset()
        self.worker.reset()

    def status(self):
        state = self.worker.status()
        return dict(requestedMode=self.mode, backend=self.last_backend,
                    extraTimelineDelaySamples=(1920 if self.mode in ('strong','balanced') else DELAY) if self.armed else 0,
                    fixedTimelineSamples=DELAY if self.armed else None,
                    activationPending=self.armed is False and self.mode=='strong' and state['ready'],
                    activationPolicy='new-epoch-or-80ms-exact-zero-input-and-RN',
                    strictPauseFrames=self.strict_pause_frames,
                    safePauseStarts=self.safe_pause_starts,
                    lastSafePauseRecord=self.last_safe_pause_record,
                    workerReady=state['ready'], workerFailed=state['failed'],
                    workerReason=state['reason'], ownedProcessPending=state['ownedProcessPending'])

    async def preload(self):
        return await self.worker.preload()

    @staticmethod
    def delayed(queue, value):
        queue.append(value)
        return queue.popleft()

    async def process(self, pcm, active=lambda: True):
        if type(pcm) is not bytes or len(pcm) != FRAME:
            raise ValueError('Expected one20ms PCM record')
        if self.busy:
            raise RuntimeError('One microphone record may be in flight')
        if self.closed or not active():
            return None
        if self.activate_next:
            if self.mode == 'strong' and self.worker.ready and not self.worker.failed:
                # This internal epoch change follows four complete records
                # whose input AND emitted RN samples are exactly digital zero.
                # No weak speech/VAD/energy threshold authorizes a restart.
                self._clear_history()
                self.safe_pause_starts += 1
                self.last_safe_pause_record = self.input_records
            else:
                self.activate_next = False
        self.input_records += 1
        generation = self.generation
        mode = self.mode
        if self.armed is None:
            # Readiness arriving later in a word never changes its latency.
            self.armed = mode == 'strong' and self.worker.ready and not self.worker.failed
            if self.armed:
                self.strong.configure('strong')
                self.balanced.configure('balanced')
        if not self.armed:
            result = self.baseline.process(pcm)
            self.last_backend = 'rnnoise' if mode in ('strong','balanced') else mode
            if mode=='strong' and self.worker.ready and not self.worker.failed and pcm==ZERO and result==ZERO:
                self.strict_pause_frames += 1
                self.activate_next = self.strict_pause_frames >= 4
            else:
                self.strict_pause_frames = 0
            return (result, False) if active() and not self.closed and generation==self.generation else None
        # Both RN states consume the same continuous input as the model.
        # Their native20ms latency plus40ms equals the model's60ms timeline.
        # Off/music use the unchanged source delayed60ms in this armed epoch.
        dry = self.delayed(self.raw, pcm)
        ordinary = self.delayed(self.rn_balanced, self.balanced.process(pcm))
        fallback = self.delayed(self.rn_strong, self.strong.process(pcm))
        target_mode = self.delayed(self.tags, mode)
        model_needed = mode == 'strong' or target_mode == 'strong' or 'strong' in self.tags
        model = None
        self.busy = True
        try:
            if model_needed and self.worker.ready and not self.worker.failed:
                if not self.model_active:
                    self.worker.reset()
                    self.model_active = True
                model = await self.worker.process(pcm)
            else:
                self.model_active = False
        finally:
            self.busy = False
        if self.closed or generation != self.generation or not active():
            return None
        if target_mode is None:
            self.last_backend = 'priming'
            return ZERO, False
        if target_mode == 'strong':
            # NoiseWorker's existing emergency output is dry. Never emit it:
            # its failed flag selects the continuously warm RNNoise shadow.
            if model is not None and not self.worker.failed and self.worker.ready:
                if type(model) is not bytes or len(model) != FRAME:
                    raise ValueError('Malformed reviewed worker result')
                self.last_backend = 'dpdf-ceiling'
                return model, True
            self.last_backend = 'rnnoise-fallback'
            return fallback, False
        self.last_backend = target_mode
        return (ordinary if target_mode == 'balanced' else dry), False

    async def close(self):
        self.closed = True
        self.reset()
        await self.worker.close()

