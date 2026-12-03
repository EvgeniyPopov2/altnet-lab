"""Pinned official streaming class, fixed local ONNX, no resampling or network.

Only selected definitions are loaded from exact upstream source. This omits
unused librosa/model download imports; the StreamEnhancer class is unchanged.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace, ModuleType
from typing import Optional, Union
import time
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
MODEL_SHA = '7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b'
MODEL_BYTES = 10493337
STATE_SIZE = 56436
SOURCE_PINS = {'stream.py':'0926e33beda8a29a16c40476aead3b7879a0adc7e45b2c10fbdffc3698c23cd6',
    'audio.py':'98a466c88967d50fdcd89ea9e82936b1b50f88c0d2b5bf383d0e6d3e870dc2e9',
    'onnx_backend.py':'29a0e4c6b2881d30907f164b0351c5c34d1b040a0be9ffe16733b0bbdb9520d0'}


def require(value, message):
    if not value:
        raise ValueError(message)


def fields(data):
    """Bounded protobuf wire reader, inspection only; no ONNX execution."""
    pos = 0
    def varint():
        nonlocal pos
        value = 0
        for shift in range(0, 70, 7):
            require(pos < len(data), 'Truncated protobuf')
            byte = data[pos]; pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError('Oversized varint')
    while pos < len(data):
        key = varint(); number, wire = key >> 3, key & 7
        require(number > 0, 'Invalid protobuf field')
        if wire == 0:
            value = varint()
        else:
            require(wire in (1, 2, 5), 'Unsupported wire type')
            length = varint() if wire == 2 else (8 if wire == 1 else 4)
            require(pos + length <= len(data), 'Truncated protobuf field')
            value = data[pos:pos+length]; pos += length
        yield number, wire, value


def one(data, number):
    values = [v for n, _, v in fields(data) if n == number]
    require(len(values) == 1, 'Expected one protobuf field')
    return values[0]


def inspect_graph(graph, proof, depth=0):
    require(depth < 8, 'Unexpected graph nesting')
    def tensor(data):
        values = list(fields(data))
        require(not any(n == 13 or (n == 14 and v != 0) for n, _, v in values),
            'External tensor data prohibited')
        proof['tensors'] += 1
    def sparse(data):
        for n, _, v in fields(data):
            if n in (1, 2):
                tensor(v)
    for number, _, value in fields(graph):
        if number == 5:
            tensor(value)
        elif number == 15:
            sparse(value)
        elif number == 1:
            node = list(fields(value)); proof['nodes'] += 1
            require(all(v in (b'', b'ai.onnx') for n, _, v in node if n == 7), 'Custom operator domain prohibited')
            for n, _, attr in node:
                if n != 5:
                    continue
                for a, _, item in fields(attr):
                    if a in (5, 10):
                        tensor(item)
                    elif a in (6, 11):
                        inspect_graph(item, proof, depth+1)
                    elif a in (22, 23):
                        sparse(item)


def value_signature(data):
    name = one(data, 1).decode('utf8')
    tensor = one(one(data, 2), 1)
    require(one(tensor, 1) == 1, 'Expected float32 graph values')
    dims = [one(v, 1) for n, _, v in fields(one(tensor, 2)) if n == 1]
    return name, dims


def inspect_model(path):
    raw = Path(path).read_bytes()
    require(len(raw) == MODEL_BYTES and hashlib.sha256(raw).hexdigest() == MODEL_SHA, 'Pinned model differs')
    model = list(fields(raw))
    require(not any(n == 25 for n, _, _ in model), 'Local function graphs prohibited')
    graph = one(raw, 7)
    proof = {'modelSha256':MODEL_SHA,'bytes':len(raw),'nodes':0,'tensors':0}
    inspect_graph(graph, proof)
    signatures = {tag:[value_signature(v) for n, _, v in fields(graph) if n == tag] for tag in (11, 12)}
    require([x[1] for x in signatures[11]] == [[1,1,481,2], [STATE_SIZE]], 'Input shapes differ')
    require([x[1] for x in signatures[12]] == [[1,1,481,2], [STATE_SIZE]], 'Output shapes differ')
    metadata = {one(v, 1).decode():one(v, 2).decode() for n, _, v in model if n == 14}
    for key, value in {'profile':'dpdfnet2_48khz_hr','sample_rate':'48000','n_fft':'960',
        'hop_length':'480','state_size':str(STATE_SIZE),'erb_norm_state_size':'481','spec_norm_state_size':'96'}.items():
        require(metadata.get(key) == value, 'Expected model metadata differs')
    proof.update(inputs=signatures[11], outputs=signatures[12], externalData=False,
        customOperators=False, stateFloats=STATE_SIZE, sampleRate=48000, fft=960, hop=480)
    return proof


def definitions(name, selected, scope):
    path = HERE/'fixtures/air-noise-dpdfnet'/name
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SOURCE_PINS[name], 'Upstream source changed')
    tree = ast.parse(raw)
    nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in selected]
    require({n.name for n in nodes} == set(selected) and len(nodes) == len(selected), 'Upstream definitions differ')
    # Future annotations avoid requiring optional package imports at definition time.
    future = ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)
    module = ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[]))
    exec(compile(module, str(path), 'exec'), scope)


def upstream_scope(ort=None):
    name = '_altnet_dpdfnet_upstream_qa'
    require(name not in sys.modules, 'Concurrent source loading prohibited')
    module = ModuleType(name)
    scope = module.__dict__
    scope.update(np=np, Path=Path, Optional=Optional, Union=Union, dataclass=dataclass,
        ort=ort, DEFAULT_MODEL='dpdfnet2_48khz_hr')
    # dataclasses resolves string annotations via sys.modules while decorating.
    # Retain this private globals dict, not an installed/importable package.
    sys.modules[name] = module
    try:
        definitions('audio.py', ('to_mono','vorbis_window','StftConfig','make_stft_config'), scope)
        def same_rate(audio, sample_rate, target_sample_rate):
            require(sample_rate == target_sample_rate == 48000, 'Resampling prohibited in this pilot')
            return np.asarray(audio, dtype=np.float32)
        scope['ensure_sample_rate'] = same_rate
        definitions('onnx_backend.py', ('RuntimeModel','create_cpu_session','load_initial_state_from_metadata',
            'build_runtime_model','infer_win_len'), scope)
        definitions('stream.py', ('StreamEnhancer',), scope)
        return scope
    finally:
        del sys.modules[name]


class StreamFactory:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.proof = inspect_model(self.path)
        import onnxruntime as ort
        require(ort.__version__ == '1.20.1', 'Pinned ONNX Runtime differs')
        self.scope = upstream_scope(ort)
        runtime = self.scope['build_runtime_model'](self.path)
        session = runtime.session
        require(session.get_providers() == ['CPUExecutionProvider'], 'Unexpected provider')
        options = session.get_session_options()
        require(options.intra_op_num_threads == options.inter_op_num_threads == 1, 'Thread limits differ')
        require(runtime.init_state.shape == (STATE_SIZE,) and np.isfinite(runtime.init_state).all(), 'Bad state')
        require(self.scope['infer_win_len'](session,48000) == 960, 'Bad window')
        for rows, expected_rows in ((session.get_inputs(),self.proof['inputs']), (session.get_outputs(),self.proof['outputs'])):
            require(len(rows) == len(expected_rows), 'Runtime value count differs')
            for row, expected in zip(rows,expected_rows):
                require(row.name == expected[0] and row.shape == expected[1] and row.type == 'tensor(float)', 'Runtime value differs')
        def resolver(*, model, onnx_path, auto_download, verbose):
            require(model == 'dpdfnet2_48khz_hr' and Path(onnx_path).resolve() == self.path,
                'Only the verified local model is allowed')
            return SimpleNamespace(onnx_path=self.path, info=SimpleNamespace(sample_rate=48000))
        self.scope.update(resolve_model=resolver, build_runtime_model=lambda p:runtime)
        self.proof.update(runtime=ort.__version__, provider='CPUExecutionProvider', intraThreads=1, interThreads=1)

    def create(self):
        return self.scope['StreamEnhancer'](model='dpdfnet2_48khz_hr', onnx_path=self.path)


class FrameAdapter:
    """One 480-sample arrival per call; never sees a future frame or peak.

    The first empty upstream return becomes one startup hop of silence on the
    arrival-time axis. No head trimming, loudness normalization or dry blend.
    """
    def __init__(self, stream, proof):
        self.stream, self.proof, self.hops = stream, proof, 0

    def process(self, pcm):
        require(type(pcm) is bytes and len(pcm) == 1920, 'Expected20ms PCM16')
        source = np.frombuffer(pcm,'<i2').astype(np.float32)/np.float32(32768.)
        result = []
        for first in (0,480):
            began = time.perf_counter_ns()
            out = self.stream.process(source[first:first+480], sample_rate=48000)
            elapsed = time.perf_counter_ns()-began
            require(out.ndim == 1 and np.isfinite(out).all(), 'Nonfinite stream output')
            if not len(out):
                require(self.hops == 0, 'Unexpected missing output after startup')
                out = np.zeros(480,dtype=np.float32)
                self.proof['startupZeroSamples'] += 480
            require(len(out) == 480, 'Output hop differs')
            self.hops += 1
            require(self.hops <= 3616, 'Render bound exceeded')
            self.proof['hops'] += 1; self.proof['hopTotalNs'] += elapsed
            self.proof['hopMaxNs'] = max(self.proof['hopMaxNs'],elapsed)
            self.proof['hopOver10ms'] += int(elapsed>10_000_000)
            scaled = out*np.float32(32768.)
            self.proof['preSaturationSamples'] += int(np.count_nonzero((scaled>32767)|(scaled<-32768)))
            result.append(np.clip(np.rint(scaled),-32768,32767).astype('<i2').tobytes())
        return b''.join(result)

    def reset(self):
        self.stream.reset()
