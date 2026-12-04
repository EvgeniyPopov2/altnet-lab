"""Local streaming backend for the isolated AltNet 48 kHz noise worker."""
import hashlib
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "dpdfnet2_48khz_hr.onnx"
DIGEST = "7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b"
BLOCK = 960
HOP = 480


class Backend:
    # Includes the model's internal group delay and the causal input window.
    delay_samples = 2400

    def __init__(self):
        import numpy as np
        import onnxruntime as ort
        if (np.__version__, ort.__version__) != ("1.26.4", "1.20.1"):
            raise RuntimeError("Unexpected local speech runtime")
        # Pass the checked bytes, so ORT cannot resolve an alternative model path.
        with MODEL.open("rb") as file:
            raw = file.read(10493338)
        if len(raw) != 10493337 or hashlib.sha256(raw).hexdigest() != DIGEST:
            raise ValueError("Invalid local speech model")
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(raw, options, providers=["CPUExecutionProvider"])
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("Unexpected inference provider")
        self.np = np
        meta = self.session.get_modelmeta().custom_metadata_map
        self.initial = np.zeros(56436, dtype=np.float32)
        self.initial[:481] = np.asarray(meta["erb_norm_init"].split(","), dtype=np.float32)
        self.initial[481:577] = np.asarray(meta["spec_norm_init"].split(","), dtype=np.float32)
        self.input_names = [x.name for x in self.session.get_inputs()]
        self.output_names = [x.name for x in self.session.get_outputs()]
        phase = np.sin(np.pi * .5 * (np.arange(BLOCK) + .5) / HOP)
        self.window = np.sin(np.pi * .5 * phase * phase).astype(np.float32)
        self.reset()
        self.process(bytes(BLOCK * 2))
        self.reset()

    def reset(self):
        self.state = self.initial.copy()
        self.previous = None
        self.overlap = self.np.zeros(HOP, dtype=self.np.float32)

    def process(self, pcm):
        if len(pcm) != 2 * BLOCK:
            raise ValueError("Expected 20 ms of PCM")
        np = self.np
        source = np.frombuffer(pcm, "<i2").astype(np.float32) / np.float32(32768.)
        result = np.empty(BLOCK, dtype=np.float32)
        for start in (0, HOP):
            current = source[start:start + HOP]
            if self.previous is None:
                result[start:start + HOP] = 0.
            else:
                signal = np.concatenate((self.previous, current)) * self.window
                spectrum = np.fft.rfft(signal, n=BLOCK)
                pairs = np.stack((spectrum.real, spectrum.imag), axis=-1).astype(np.float32)
                enhanced, self.state = self.session.run(self.output_names, {
                    self.input_names[0]: pairs[None, None],
                    self.input_names[1]: self.state
                })
                values = enhanced[0, 0]
                temporal = (np.fft.irfft(values[:, 0] + 1j * values[:, 1], n=BLOCK)
                            * self.window).astype(np.float32)
                result[start:start + HOP] = self.overlap + temporal[:HOP]
                self.overlap = temporal[HOP:].copy()
            self.previous = current.copy()
        # The parent validates finite, in-range samples before quantization.
        return result * np.float32(2.)

    def close(self):
        self.previous = self.state = self.initial = self.overlap = self.session = None


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.version_info[:2] != (3, 10) or not sys.flags.isolated:
        raise SystemExit(2)
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = "1"
    sys.path[:0] = [str(ROOT), str(ROOT / "runtime")]
    from air_noise_worker import serve
    serve(Backend, int(sys.argv[1]))
