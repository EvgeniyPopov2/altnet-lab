"""Изолированный native C ABI DeepFilterNet3; критерии portable v3 неизменны.

Это диагностический backend, не интеграция в приложение. balanced/strong
намеренно повторяют один upstream default, без выдуманных режимов DFN.
"""
from pathlib import Path
import argparse
import ctypes as C
import hashlib
import json
import math
import os
import runpy
import signal
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
HELPERS = {
    'air-noise-offline.py': 'e03cb88ef2e1e3188d142527c01d9974791c4906bbc4bce87cd6621b142f4c33',
    'air-noise-reference.py': '48240bd8c90af38f1d325fdfa143df9480f536c33970a7de8473f137ed85509f',
    'air-noise-headroom.py': '58aaadc2399355a5af3d9785a386b03026018e6af8fcced258e8b822f1715fc5',
    'fixtures/air-noise-manifest.json': 'd92d3570faee023a0fc95a28fef88835e11ef9d0200bf3aa1e7ad393b20540d4',
    'fixtures/noise-reference-v2.py': 'b4067d27c0aca4d6b07d3b954d3898fce797c0b0d20fcd996c59c050a4873f61',
}
MODEL_SHA = 'c94d91f70911001c946e0fabb4aa9adc37045f45a03b56008cb0c8244cb63616'
UPSTREAM = '978576aa8400552a4ce9730838c635aa30db5e61'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def load_harness():
    for name, digest in HELPERS.items():
        require(sha(HERE / name) == digest, 'Frozen acoustic method differs')
    return runpy.run_path(str(HERE / 'air-noise-offline.py'))


def bind_library(path, digest):
    require(len(digest) == 64 and sha(path) == digest, 'Built DFN binary differs')
    lib = C.CDLL(str(Path(path).resolve()))
    for name, result, args in (
        ('df_create', C.c_void_p, [C.c_char_p, C.c_float]),
        ('df_get_frame_length', C.c_size_t, [C.c_void_p]),
        ('df_process_frame', C.c_float, [C.c_void_p, C.POINTER(C.c_float), C.POINTER(C.c_float)]),
        ('df_free', None, [C.c_void_p]),
    ):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


class DeepFilter:
    """Один state на независимую запись; два native hop по 480 на 20 мс."""
    def __init__(self, library, model, proof):
        self.library, self.model, self.proof = library, model, proof
        self.state, self.mode = None, 'off'

    def configure(self, mode):
        require(mode in ('off', 'music', 'balanced', 'strong'), 'Unknown microphone mode')
        if self.mode != mode:
            self.reset()
        self.mode = mode
        if mode in ('balanced', 'strong') and self.state is None:
            self.state = self.library.df_create(os.fsencode(self.model), 100.0)
            require(bool(self.state), 'DFN state creation failed')
            if self.library.df_get_frame_length(self.state) != 480:
                self.reset()
                raise ValueError('Pinned DFN hop differs')

    def process(self, pcm):
        require(type(pcm) is bytes and len(pcm) == 1920, 'Expected one PCM16 20ms record')
        if self.mode in ('off', 'music'):
            return pcm
        require(self.state is not None, 'Missing DFN state')
        import numpy as np
        # Соответствует upstream wav_utils input scale, без AGC или оценки VAD.
        source = np.frombuffer(pcm, '<i2').astype(np.float32) / np.float32(32767.)
        output = np.empty(960, dtype=np.float32)
        for offset in (0, 480):
            started = time.perf_counter_ns()
            snr = float(self.library.df_process_frame(self.state,
                source[offset:].ctypes.data_as(C.POINTER(C.c_float)),
                output[offset:].ctypes.data_as(C.POINTER(C.c_float))))
            elapsed = time.perf_counter_ns() - started
            require(math.isfinite(snr), 'Nonfinite DFN local SNR')
            self.proof['hops'] += 1
            self.proof['hopTotalNs'] += elapsed
            self.proof['hopMaxNs'] = max(self.proof['hopMaxNs'], elapsed)
            self.proof['hopOver10ms'] += int(elapsed > 10_000_000)
        require(bool(np.isfinite(output).all()), 'Nonfinite DFN output')
        scaled = output * np.float32(32767.)
        self.proof['preSaturationSamples'] += int(np.count_nonzero((scaled > 32767) | (scaled < -32768)))
        # Явное преобразование интеграции, не обещание побайтового совпадения CLI.
        return np.clip(np.rint(scaled), -32768, 32767).astype('<i2').tobytes()

    def reset(self):
        state, self.state = self.state, None
        if state is not None:
            self.library.df_free(state)


class ObservedFilter:
    """Хеши всех входных записей без сохранения массового PCM или его содержимого."""
    def __init__(self, wrapped, proof):
        self.wrapped, self.proof = wrapped, proof
        self.mode, self.count = None, 0
        self.input, self.output = hashlib.sha256(), hashlib.sha256()

    def configure(self, mode):
        require(self.mode is None, 'One mode per independent render')
        self.mode = mode
        self.wrapped.configure(mode)

    def process(self, pcm):
        output = self.wrapped.process(pcm)
        require(type(output) is bytes and len(output) == len(pcm) == 1920, 'Native duration changed')
        self.count += 1
        require(self.count <= 1800, 'Render exceeds 36 seconds')
        self.input.update(pcm)
        self.output.update(output)
        return output

    def reset(self):
        try:
            self.wrapped.reset()
        finally:
            if self.mode is not None:
                require(len(self.proof['renders']) < 126, 'Too many renders')
                self.proof['renders'].append({'mode': self.mode, 'records': self.count,
                    'inputSha256': self.input.hexdigest(), 'outputSha256': self.output.hexdigest()})
                self.mode = None


def execute(args, harness, manifest, report):
    require(args.variant in ('rnnoise', 'dfn3'), 'Unknown comparison backend')
    proof = report['backendExperiment'] = {
        'variant': args.variant, 'upstreamCommit': UPSTREAM if args.variant == 'dfn3' else None,
        'modelSha256': MODEL_SHA if args.variant == 'dfn3' else None,
        'driverSha256': sha(__file__), 'criteriaUnchanged': True, 'productModified': False,
        'presetMeaning': ('DFN labels repeat identical upstream default; no product presets inferred'
            if args.variant == 'dfn3' else 'Actual shipped RNNoise balanced/strong settings'),
        'pcmNormalization': 32767 if args.variant == 'dfn3' else None,
        'outputConversion': ('finite-check, round-nearest, saturated PCM16'
            if args.variant == 'dfn3' else 'Unmodified shipped wrapper'),
        'attenuationLimitDb': 100 if args.variant == 'dfn3' else None,
        'postFilter': False if args.variant == 'dfn3' else None,
        'extraDryBlendOrVadGate': False if args.variant == 'dfn3' else 'Unmodified shipped wrapper',
        'renders': [], 'hops': 0, 'hopTotalNs': 0, 'hopMaxNs': 0, 'hopOver10ms': 0,
        'preSaturationSamples': 0, 'diagnosticValid': False,
    }
    library = None
    if args.variant == 'dfn3':
        require(args.library is not None and args.model is not None, 'DFN artifacts required')
        require(sha(args.model) == MODEL_SHA, 'Model differs from official pinned release')
        library = bind_library(args.library, args.library_sha256)
        proof['librarySha256'] = sha(args.library)
    target = harness['execute']
    scope, old = target.__globals__, target.__globals__['runpy']
    def loader(path):
        native = old.run_path(path)
        if Path(path) == args.native / 'voice_transport.py':
            native = dict(native)
            factory = native['MicrophoneFilter']
            native['MicrophoneFilter'] = lambda: ObservedFilter(
                DeepFilter(library, args.model, proof) if library is not None else factory(), proof)
        return native
    scope['runpy'] = SimpleNamespace(run_path=loader)
    wall, cpu = time.monotonic(), time.process_time()
    try:
        result = target(args, manifest, report)
        proof['diagnosticValid'] = (len(proof['renders']) == 126
            and all(row['records'] == 1800 for row in proof['renders'])
            and (library is None or proof['hops'] == 84 * 3600))
        require(proof['diagnosticValid'], 'Incomplete native DSP evidence')
        return result
    finally:
        scope['runpy'] = old
        proof['wallSeconds'] = time.monotonic() - wall
        proof['cpuSeconds'] = time.process_time() - cpu


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=('rnnoise', 'dfn3'), required=True)
    for name in ('native', 'probe', 'speech-dir', 'keyboards-dir'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--library', type=Path)
    parser.add_argument('--library-sha256')
    parser.add_argument('--model', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    args.corpus = 'recorded'
    harness = load_harness()
    manifest, report = harness['prepare'](args)
    if args.execute:
        require(args.output is not None and not args.output.exists(), 'A new output directory is required')
        os.umask(0o077)
        args.output.mkdir(mode=0o700)
        def terminate(*_):
            raise TimeoutError('Bounded DSP window expired')
        signal.signal(signal.SIGTERM, terminate)
        try:
            execute(args, harness, manifest, report)
        except Exception as error:
            report.update(status='failed', passed=False, failureClass=type(error).__name__)
            raise
        finally:
            with (args.output / 'result.json').open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(report, stream, indent=2, allow_nan=False)
                stream.write('\n')
    print(json.dumps({key: report[key] for key in ('status', 'passed', 'nativeExecuted', 'casesExpected')}))
    if args.execute and not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
