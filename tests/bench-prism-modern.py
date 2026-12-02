"""Дополнительные измерения на выделенной Ubuntu, с явно заданным opus_demo 1.6.1."""
from pathlib import Path
import argparse
import json
import runpy
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image


def command(args):
    return subprocess.run(list(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=120)


def compare_jxl(root):
    scenes=runpy.run_path(str(Path(__file__).with_name('bench-air-screen-compression.py')))
    results={}
    for scene in ('editor','scroll','motion'):
        total=0;elapsed=0.;count=0
        for pixels in scenes['images'](scene):
            original,packet,recovered=[root/p for p in ('in.ppm','frame.jxl','out.ppm')]
            Image.fromarray(pixels).save(original)
            begin=time.perf_counter()
            command(['cjxl',original,packet,'-d','0','-e','3','--num_threads=1'])
            elapsed+=time.perf_counter()-begin
            command(['djxl',packet,recovered,'--num_threads=1'])
            with Image.open(recovered) as image:
                assert np.array_equal(pixels,np.asarray(image.convert('RGB')))
            total+=packet.stat().st_size;count+=1
        results[scene]={'exactFrames':count,'kbps':round(total*8/(count/10)/1000,1),
                        'encodeFpsIncludingCLI':round(count/elapsed,1)}
    return results


def compare_speech(root,demo):
    wav=command(['espeak-ng','--stdout','-v','ru','Один участник проверяет звук, другой показывает экран. Повторяем тихую и громкую речь.']).stdout
    speech=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-i','pipe:0','-ar','48000','-ac','1','-f','s16le','pipe:1'],input=wav,stdout=subprocess.PIPE,check=True).stdout
    raw=root/'speech.s16'; raw.write_bytes(speech*3)
    samples=np.frombuffer(raw.read_bytes(),dtype='<i2').astype('float64')
    duration=len(samples)/48000
    mask=[int(i%101 in range(18,23) or i%101 in range(71,73)) for i in range(len(samples)//960+30)]
    pattern=root/'loss.txt';pattern.write_text('\n'.join(map(str,mask))+'\n')
    results={}
    for name,options in [('base',[]),('DRED-100ms',['-dred','10'])]:
        bitstream=root/(name+'.bit');start=time.perf_counter()
        args=[demo,'-e','voip','48000','1','24000','-framesize','20','-loss','7',*options,raw,bitstream]
        trace=command(args).stderr.decode();encode=time.perf_counter()-start
        assert '1.6.1' in trace
        content=bitstream.read_bytes();position=0;total=0;packets=0
        while position<len(content):
            size=int.from_bytes(content[position:position+4],'big')
            assert 0<size<=1500 and position+size+8<=len(content)
            total+=size;packets+=1;position+=size+8
        values={'kbps':round(total*8/1000/duration,2),'packets':packets,'encodeMsPer20ms':round(encode*1000/packets,3)}
        decoded={}
        for with_loss in (False,True):
            dst=root/(name+str(int(with_loss))+'.s16')
            args=[demo,'-d','48000','1','-dec_complexity','10']
            if with_loss:args+=['-lossfile',pattern]
            command([*args,bitstream,dst])
            decoded[with_loss]=np.frombuffer(dst.read_bytes(),dtype='<i2').astype('float64')
        good=decoded[False];impaired=decoded[True];n=min(len(good),len(impaired))
        assert n>=len(samples)*.98 and abs(len(good)-len(impaired))<=960
        # Это расхождение с декодированием того же потока без потерь, а не оценка слухом.
        error=np.mean((good[:n]-impaired[:n])**2)
        values.update(outputSeconds=round(n/48000,2),lostPackets=sum(mask[:packets]),
                      lossVsCleanSnrDb=round(10*np.log10(np.mean(good[:n]**2)/max(error,1e-12)),2))
        results[name]=values
    return results


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('opus_demo',type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        print('PRISM_MODERN '+json.dumps({'speech':compare_speech(path,args.opus_demo.resolve()),
                                         'jxl':compare_jxl(path)}),flush=True)
