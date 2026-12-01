"""Короткое измерение эталонного AV2 без преобразований цветового пространства."""
from pathlib import Path
import argparse
import json
import subprocess
import tempfile
import time

def main(directory):
    width,height,count=256,144,12
    raw=bytearray()
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp);source=path/'motion.y4m';stream=path/'motion.ivf';output=path/'decoded.yuv'
        with source.open('wb') as f:
            f.write(f'YUV4MPEG2 W{width} H{height} F10:1 Ip A1:1 C420jpeg\n'.encode())
            for n in range(count):
                y=bytes((45+((x//7+i//11)%3)*45 if ((x+n*7)%180)<80 else 19)
                        for i in range(height) for x in range(width))
                u=bytes([96+n])*(width*height//4);v=bytes([144-n])*(width*height//4)
                frame=y+u+v;raw.extend(frame);f.write(b'FRAME\n'+frame)
        encoder=directory/'avmenc';decoder=directory/'avmdec'
        start=time.perf_counter()
        subprocess.run([encoder,'--ivf','--threads=2','--cpu-used=9','--lossless=1','--lag-in-frames=0',
                        '--min-q=0','--max-q=0','--bit-depth=8','-o',stream,source],check=True,timeout=240)
        encode=time.perf_counter()-start;start=time.perf_counter()
        subprocess.run([decoder,'--rawvideo','--output-bit-depth=8','-o',output,stream],check=True,timeout=90)
        decode=time.perf_counter()-start
        result=output.read_bytes()
        assert bytes(raw)==result,(len(raw),len(result))
        print('PRISM_AV2 '+json.dumps({'exactYuvFrames':count,'width':width,'height':height,
          'kbps':round(stream.stat().st_size*8/(count/10)/1000,1),
          'encodeFpsIncludingCLI':round(count/encode,2),'decodeFpsIncludingCLI':round(count/decode,2)}))
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('bin',type=Path);main(p.parse_args().bin.resolve())
