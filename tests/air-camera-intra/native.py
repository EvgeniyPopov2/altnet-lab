"""One fixed libvpx keyframe budget A/B. Synthetic native pixels, no WAN claim."""
import argparse
import ast
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import runpy
import subprocess
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from camera_fixture import CAPTURE_SHA, MAX_FRAME, RECORD, pixels

HERE = Path(__file__).resolve().parent
BASE = '903776cb3dfab6de6d8e8a8f4966f0e79a0f6313'
PERCENT = 300
COUNT = 66
MAX_ARTIFACT = 40 * 1024 * 1024
ANCHOR = '"maxrate":str(rate),"bufsize":str(max(4000,rate//3))}'
REPLACEMENT = '"maxrate":str(rate),"bufsize":str(max(4000,rate//3)),"max-intra-rate":"300"}'


def require(value):
    if not value:
        raise ValueError('Native keyframe comparison invariant failed')


def changed_source(raw):
    require(hashlib.sha256(raw).hexdigest() == CAPTURE_SHA)
    text = raw.decode('utf-8')
    require(text.count(ANCHOR) == 1)
    value = text.replace(ANCHOR, REPLACEMENT)
    tree = ast.parse(value)
    matches = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for i, key in enumerate(node.keys):
                if isinstance(key, ast.Constant) and key.value == 'max-intra-rate':
                    require(isinstance(node.values[i], ast.Constant) and node.values[i].value == '300')
                    del node.keys[i]
                    del node.values[i]
                    matches += 1
                    break
    require(matches == 1 and ast.dump(tree) == ast.dump(ast.parse(text)))
    return value


def psnr(a, b):
    require(a.shape == b.shape and a.ndim == 2)
    delta = a.astype(np.float64) - b.astype(np.float64)
    mse = float(np.mean(delta * delta))
    return None if mse == 0 else 10 * math.log10(255 * 255 / mse)


def ssim_y(a, b, blur=None):
    require(a.shape == b.shape and a.ndim == 2 and min(a.shape) > 10)
    if blur is None:
        from scipy.ndimage import gaussian_filter
        blur = lambda x: gaussian_filter(x, sigma=1.5, truncate=3.3333333333333335, mode='reflect')
    a, b = a.astype(np.float64), b.astype(np.float64)
    ma, mb = blur(a), blur(b)
    va, vb = np.maximum(0, blur(a*a)-ma*ma), np.maximum(0, blur(b*b)-mb*mb)
    cov = blur(a*b)-ma*mb
    value = ((2*ma*mb+6.5025)*(2*cov+58.5225))/((ma*ma+mb*mb+6.5025)*(va+vb+58.5225))
    result = float(value[5:-5, 5:-5].mean())
    require(math.isfinite(result) and -1 <= result <= 1.000000001)
    return min(1., result)


def metrics(reference, decoded, height):
    return {'psnrYDb': psnr(reference[:height], decoded[:height]),
            'psnrYuvDb': psnr(reference, decoded),
            'ssimY': ssim_y(reference[:height], decoded[:height])}


def summarize(rows):
    require(bool(rows))
    return {'frames': len(rows), 'bytes': sum(r['bytes'] for r in rows),
            'keys': sum(r['key'] for r in rows),
            'maxEncodeMs': max(r['encodeMs'] for r in rows),
            'psnrYMeanDb': float(np.mean([r['psnrYDb'] for r in rows if r['psnrYDb'] is not None]))
                if any(r['psnrYDb'] is not None for r in rows) else None,
            'psnrYMinDb': min((r['psnrYDb'] for r in rows if r['psnrYDb'] is not None), default=None),
            'psnrYuvMeanDb': float(np.mean([r['psnrYuvDb'] for r in rows if r['psnrYuvDb'] is not None]))
                if any(r['psnrYuvDb'] is not None for r in rows) else None,
            'ssimYMean': float(np.mean([r['ssimY'] for r in rows])),
            'ssimYMin': min(r['ssimY'] for r in rows)}


def option_probe(av, mode):
    w, h, fps, rate = mode
    encoder = av.CodecContext.create('libvpx', 'w')
    encoder.width, encoder.height, encoder.pix_fmt = w, h, 'yuv420p'
    encoder.time_base, encoder.framerate = Fraction(1,1000), Fraction(fps,1)
    encoder.bit_rate, encoder.gop_size, encoder.thread_count = rate, max(2, fps*2), 2
    encoder.options = {'deadline':'realtime', 'cpu-used':'8', 'lag-in-frames':'0',
                       'maxrate':str(rate), 'bufsize':str(max(4000,rate//3)), 'max-intra-rate':str(PERCENT)}
    encoder.open()
    # avcodec_open2 leaves an unrecognised dictionary option unconsumed.
    require('max-intra-rate' not in encoder.options)
    return {'optionConsumed': True, 'mode': list(mode), 'percent': PERCENT,
            'nominalKeyBudgetBytes': rate / fps / 8 * PERCENT / 100,
            'hardByteCapClaimed': False}


def measure(source_dir, out, stream, variant, av):
    path = source_dir / 'air_capture.py'
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == CAPTURE_SHA)
    text = raw.decode('utf-8') if variant == 'baseline' else changed_source(raw)
    env = {'__file__': str(path), '__name__': 'intra_measure_' + variant}
    exec(compile(text, str(path), 'exec'), env)
    tracks = runpy.run_path(str(source_dir / 'air_tracks.py'))
    modes = tracks['spatial_modes']('720p30', 3, 'camera')
    mode = modes[0]
    require(mode[:3] == (1280,720,30) and tracks['MAX_FRAME'] == MAX_FRAME)
    now = [0.]
    source_hash = hashlib.sha256()
    reference_hash = hashlib.sha256()
    record_hash = hashlib.sha256()
    decoded_hash = hashlib.sha256()
    rows, skipped, accepted = [], [], []
    current = {}
    images = []
    original_graph = env['capture_graph']
    decoder = av.CodecContext.create('vp8', 'r')
    base = pixels(stream, 0, np, 'structured')
    phase = 'capture'

    class Capture:
        def __enter__(self): return self
        def __exit__(self, *_): return None
        def decode(self, *, video):
            require(video == 0)
            for index in range(COUNT):
                now[0] = (index+1)/30 + stream*.002
                image = pixels(stream, index, np, 'structured', base)
                source_hash.update(image.tobytes())
                frame = av.VideoFrame.from_ndarray(image, format='rgb24')
                frame.pts, frame.time_base = index, Fraction(1,30)
                yield frame

    class Graph:
        def __init__(self, graph): self.graph = graph
        def push(self, frame): self.graph.push(frame)
        def pull(self):
            output = self.graph.pull()
            stamp = int(now[0]*1000)
            require(stamp not in accepted)
            accepted.append(stamp)
            reference = output.to_ndarray(format='yuv420p')
            reference_hash.update(reference.tobytes())
            current.update(pts=stamp, reference=reference, output=output, begin=time.perf_counter_ns())
            return output

    class Sink:
        def write(self, data):
            nonlocal phase
            finished = time.perf_counter_ns()
            size, stamp, flags = RECORD.unpack_from(data)
            require(len(data) == RECORD.size+size and size <= MAX_FRAME and stamp == current['pts'])
            require(not rows or stamp > rows[-1]['pts'])
            if size == 0:
                require(flags == 1)
                skipped.append(stamp)
                return len(data)
            payload = data[RECORD.size:]
            pics = decoder.decode(av.Packet(payload))
            require(len(pics) == 1 and (pics[0].width,pics[0].height) == mode[:2])
            decoded = pics[0].to_ndarray(format='yuv420p')
            reference = current['reference']
            record_hash.update(data)
            decoded_hash.update(decoded.tobytes())
            key = not bool(payload[0] & 1)
            require(bool(rows) or key)
            row = {'pts': stamp, 'bytes': size, 'key': key,
                   'encodeMs': (finished-current['begin'])/1e6,
                   **metrics(reference, decoded, mode[1])}
            rows.append(row)
            label = 'first' if len(rows) == 1 else 'one-second' if stamp >= rows[0]['pts']+1000 and not any('one-second' in n for n in images) else None
            if label:
                from PIL import Image
                names = [(f's{stream}-{variant}-{label}.png', pics[0].to_ndarray(format='rgb24'))]
                if variant == 'baseline':
                    names.append((f's{stream}-source-{label}.png', current['output'].to_ndarray(format='rgb24')))
                for name, image in names:
                    require(not (out/name).exists())
                    Image.fromarray(image).save(out/name)
                    images.append(name)
            phase = 'capture'
            return len(data)
        def flush(self): pass

    sink = Sink()
    env.update(open_capture=lambda *_args, **_kwargs: Capture(), render_devices=lambda: iter(()),
               capture_graph=lambda *args: Graph(original_graph(*args)),
               sys=SimpleNamespace(stdin=SimpleNamespace(fileno=lambda:-1), stdout=SimpleNamespace(buffer=sink)),
               select=SimpleNamespace(select=lambda *_args:([],[],[])),
               time=SimpleNamespace(monotonic=lambda:now[0]), os=SimpleNamespace(environ={}))
    env['worker']([[1280,720,30], 'video4linux2', 'synthetic-owned', {}, MAX_FRAME,
                   modes, False, False, False, 0])
    require(rows and len(rows)+len(skipped) == len(accepted) <= COUNT and len(decoder.decode(None)) == 0)
    first = rows[0]
    following = [r for r in rows if first['pts'] < r['pts'] <= first['pts']+2000]
    require(len(following) >= 55)
    return {'stream':stream, 'variant':variant, 'mode':list(mode), 'sourceFrames':COUNT,
            'acceptedPts':accepted, 'encodedPts':[r['pts'] for r in rows], 'oversizeSkippedPts':skipped,
            'sourcePacerSkipped':COUNT-len(accepted), 'sourceRgbSha256':source_hash.hexdigest(),
            'referenceYuvSha256':reference_hash.hexdigest(), 'recordSha256':record_hash.hexdigest(),
            'decodedYuvSha256':decoded_hash.hexdigest(), 'rows':rows, 'first':first,
            'followingTwoSeconds':summarize(following), 'all':summarize(rows), 'images':images,
            'decodeSequenceValid':True, 'actualWorker':True, 'physicalCamera':False,
            'liveCaptureSchedulingMeasured':False, 'transportMeasured':False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {'schema':'altnet-camera-intra-native-v1', 'baseCommit':BASE,
              'diagnosticCompleted':False, 'productAccepted':False, 'cases':[],
              'pictureQualityAccepted':False, 'psnrSsimAcceptanceThresholdsSpecified':False,
              'ssimDefinition':'Y; Gaussian 11x11 sigma1.5; population covariance; data_range255; 5px border excluded',
              'psnrNullMeansExact':True, 'nativeScope':'software libvpx only; same two structured scenes; one fixed 300 percent candidate'}
    try:
        import av
        import scipy
        source_dir = args.source/'browser/tor-browser/linux'
        modes = runpy.run_path(str(source_dir/'air_tracks.py'))['spatial_modes']('720p30',3,'camera')
        report['option'] = option_probe(av,modes[0])
        report['libraries'] = {'pyav':av.__version__, 'numpy':np.__version__, 'scipy':scipy.__version__,
                               'linked':{k:list(v) for k,v in av.library_versions.items()}}
        for stream in (0,1):
            pair = [measure(source_dir,args.output,stream,variant,av) for variant in ('baseline','max-intra-300')]
            require(all(pair[0][key] == pair[1][key] for key in ('mode','sourceRgbSha256','referenceYuvSha256','acceptedPts')))
            report['cases'].extend(pair)
        report['diagnosticCompleted'] = True
    except Exception as error:
        report['errorType'] = type(error).__name__
        tail = error.__traceback__
        while tail.tb_next is not None: tail = tail.tb_next
        report['errorLine'] = tail.tb_lineno
    finally:
        files = list(args.output.iterdir())
        require(len(files) <= 12 and sum(p.stat().st_size for p in files) <= MAX_ARTIFACT)
        report['images'] = {p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in files}
        data = json.dumps(report,indent=2,sort_keys=True,allow_nan=False).encode()
        require(len(data) < 1024*1024)
        with (args.output/'result.json').open('xb') as f: f.write(data)
    return 0 if report['diagnosticCompleted'] else 1


if __name__ == '__main__': raise SystemExit(main())
