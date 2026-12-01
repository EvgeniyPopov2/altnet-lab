"""Сравнение кодеков Ubuntu на искусственных изображениях и синтезированной речи."""
from pathlib import Path
import json
import io
from PIL import Image
import runpy
import subprocess
import time
import numpy as np

def ff(args, data=b''):
    return subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-filter_threads','1',*args],
                          input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=140).stdout

def main():
    scenes=runpy.run_path(str(Path(__file__).with_name('bench-air-screen-compression.py')))
    prism=runpy.run_path(str(Path(__file__).resolve().parents[1]/'browser/tor-browser/linux/air_prism.py'))
    results={}
    for name in ('editor','scroll','motion'):
        frames=list(scenes['images'](name));raw=b''.join(f.tobytes() for f in frames)
        size=f"{frames[0].shape[1]}x{frames[0].shape[0]}";duration=len(frames)/10
        choices={}
        previous=decoded=None;ref=None;length=0;ok=True
        for n,f in enumerate(frames):
            key=n%20==0
            data=prism['exact'](f,n,None if key else previous,prism['ANCHOR'] if key else ref,96*1024-22)
            decoded=prism['restore'](data,n,{(640,360)},decoded,ref)
            ok=ok and np.array_equal(f,decoded);previous=f;ref=n;length+=len(data)
        choices['Prism RGB exact']={'kbps':round(length*8/1000/duration,1),'exact':ok}
        webp=[];valid=True
        for frame in frames:
            buf=io.BytesIO()
            Image.fromarray(frame).save(buf,"WEBP",lossless=True,method=3)
            webp.append(buf.tell());buf.seek(0)
            valid=valid and np.array_equal(np.asarray(Image.open(buf).convert("RGB")),frame)
        choices['WebP lossless']={'kbps':round(sum(webp)*8/1000/duration,1),'exact':valid}
        for title,params,pix in [
              ('FFV1',['-c:v','ffv1','-level','3'],'bgr0'),
              ('AV1 lossless',['-c:v','libaom-av1','-usage','realtime','-cpu-used','8','-crf','0','-b:v','0','-lag-in-frames','0'],'gbrp'),
              ('AV1 reference',['-c:v','libaom-av1','-usage','good','-cpu-used','6','-crf','0','-b:v','0','-aom-params','lossless=1','-lag-in-frames','0'],'gbrp'),
              ('JPEG-LS',['-c:v','jpegls'],'rgb24'),
              ('PNG',['-c:v','png','-pred','mixed'],'rgb24')]:
            try:
                now=time.perf_counter()
                encoded=ff(['-f','rawvideo','-pix_fmt','rgb24','-s',size,'-r','10','-i','pipe:0',*params,
                            '-threads','1','-g','20','-pix_fmt',pix,'-f','ivf' if title.startswith('AV1') else 'matroska','pipe:1'],raw)
                elapsed=time.perf_counter()-now
                restored=ff(['-i','pipe:0','-f','rawvideo','-pix_fmt','rgb24','pipe:1'],encoded)
                choices[title]={'kbps':round(len(encoded)*8/1000/duration,1),'exact':restored==raw,'encodeFps':round(len(frames)/elapsed,1)}
            except subprocess.CalledProcessError as e:
                choices[title]={'unavailable':e.stderr.decode(errors='replace')[-240:]}
        results[name]=choices
    words=subprocess.check_output(['espeak-ng','--stdout','-v','ru','Один участник проверяет звук, другой показывает экран. Повторяем тихую и громкую речь.'])
    pcm=ff(['-i','pipe:0','-ac','1','-ar','48000','-f','s16le','pipe:1'],words)
    sec=len(pcm)/96000;audio={}
    for title,params,container in [('FLAC',['-c:a','flac','-compression_level','5','-frame_size','960'],'flac'),
                                   ('Opus 16k',['-c:a','libopus','-application','voip','-frame_duration','20','-b:a','16k'],'ogg'),
                                   ('Opus 24k',['-c:a','libopus','-application','voip','-frame_duration','20','-b:a','24k'],'ogg')]:
        encoded=ff(['-f','s16le','-ar','48000','-ac','1','-i','pipe:0',*params,'-f',container,'pipe:1'],pcm)
        got=ff(['-i','pipe:0','-ac','1','-ar','48000','-f','s16le','pipe:1'],encoded)
        audio[title]={'kbps':round(len(encoded)*8/1000/sec,1),'exact':got==pcm,'duration':round(sec,2)}
    results['audio']=audio;print(json.dumps(results))

if __name__=='__main__':main()
