"""Exact existing DPDF2 followed by the reviewed10ms wet ceiling, child only."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def factory():
    # These imports must only happen after the owned child starts.
    import numpy as np
    from air_dpdf import Backend
    from air_noise_ceiling import WetGainCeiling

    class CeilingBackend(Backend):
        delay_samples = 2880

        def reset(self):
            super().reset()
            self.ceiling = WetGainCeiling()

        def process(self, pcm):
            source = np.frombuffer(pcm,'<i2').astype(np.float32)/np.float32(32768.)
            wet = super().process(pcm)
            return np.concatenate([self.ceiling.process(source[i:i+480],wet[i:i+480]) for i in (0,480)])

        def close(self):
            self.ceiling = None
            super().close()

    return CeilingBackend()


if __name__ == '__main__':
    if len(sys.argv)!=2 or sys.version_info[:2]!=(3,10) or not sys.flags.isolated:
        raise SystemExit(2)
    for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
        os.environ[key]='1'
    sys.path[:0]=[str(ROOT),str(ROOT/'runtime')]
    from air_noise_worker import serve
    serve(factory,int(sys.argv[1]))

