"""Сравнение кодирования на двух синтетических исходниках. Только Ubuntu, без пользовательских файлов."""
import json
import re
import runpy
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def compare(height, variants, seconds=8):
    width=height*16//9
    scale=f"fps=24,scale={width}:{height}:flags=bicubic,setsar=1"
    def ff(*args):
        return subprocess.run(["/usr/bin/ffmpeg","-hide_banner","-nostdin","-nostats","-y",
                               "-filter_threads","1","-filter_complex_threads","1","-threads","3",
                               *map(str,args)],capture_output=True,timeout=240,check=True).stderr.decode()
    rows=[]
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        src=Path(folder)/"input.mp4"
        clip=Path(folder)/"clip.webm"
        for source in [275,8000]:
            ff("-f","lavfi","-i",f"testsrc2=s=1920x1080:r=24:d={seconds}",
               "-f","lavfi","-i",f"sine=frequency=440:sample_rate=48000:duration={seconds}",
               "-c:v","libx264","-g",48,"-threads",2,"-b:v",f"{source}k","-preset","veryfast",
               "-c:a","aac","-b:a","80k",src)
            for codec,deadline,speed,rate in variants:
                before=time.monotonic()
                vp9=codec=="libvpx-vp9"
                ff("-i",src,"-map_metadata",-1,"-map_chapters",-1,"-vf",scale,"-pix_fmt","yuv420p",
                   "-c:v",codec,"-threads",3,"-deadline",deadline,"-cpu-used",speed,"-lag-in-frames",0,
                   *(["-row-mt",1,"-tile-columns",int(height>=720),"-reserve_index_space",512] if vp9 else []),
                   "-b:v",f"{rate}k","-g",48,"-keyint_min",48,"-force_key_frames","expr:gte(t,n_forced*2)",
                   "-c:a","libopus","-ac",2,"-ar",48000,"-b:a","96k","-fflags","+bitexact",clip)
                elapsed=round(time.monotonic()-before,2)
                log=ff("-i",clip,"-i",src,"-filter_complex",
                       "[0:v]settb=1/24,setpts=N,split[a][b];"
                       f"[1:v]{scale},settb=1/24,setpts=N,split[c][d];"
                       "[a][c]ssim;[b][d]psnr","-an","-f","null","-")
                rows.append(dict(height=height,source=source,mode=f"{codec}/{deadline}/{speed}",rate=rate,
                                 seconds=elapsed,size=clip.stat().st_size,
                                 ssim=float(re.search(r"All:([.0-9]+)",log)[1]),
                                 psnr=float(re.search(r"average:([.0-9]+)",log)[1])))
    return rows

def check_quality(rows, height, old_rate, new_rate):
    """И размер, и качество проверяются отдельно по каждому исходнику."""
    for source in (275, 8000):
        def sample(mode, rate):
            matches = [r for r in rows if r["height"] == height and r["source"] == source
                       and r["mode"] == mode and r["rate"] == rate]
            if len(matches) != 1:
                raise ValueError(f"{height}p / {source}k: нет однозначной выборки {mode} / {rate}k")
            return matches[0]
        old = sample("libvpx/realtime/5", old_rate)
        new = sample("libvpx-vp9/good/4", new_rate)
        if not (0 < new["size"] < old["size"] and new["ssim"] >= old["ssim"]
                and new["psnr"] >= old["psnr"]):
            raise AssertionError(f"{height}p / {source}k: проверьте размер, SSIM и PSNR относительно VP8")


# Сохраняем исходные параметры VP8 для повторяемого сравнения с рабочими
# настройками кодировщика Ubuntu. Здесь нет чтения профиля или сетевого ввода.
if __name__=="__main__":
    encoder=Path(__file__).resolve().parents[1]/"browser/tor-browser/linux/movie_encoder.py"
    rates=runpy.run_path(str(encoder))["RATES"]
    settings={360:(650,395),720:(2000,1150),1080:(4200,2500)}
    selected=[int(sys.argv[1])] if len(sys.argv)>1 else settings
    for height in selected:
        old,low=settings[height]
        current=rates[height]
        runs=[("libvpx","realtime",5,old),("libvpx-vp9","realtime",5,low),
              ("libvpx-vp9","good",4,low),("libvpx-vp9","good",4,current),
              ("libvpx-vp9","good",5,current),("libvpx-vp9","realtime",5,current)]
        rows=compare(height,list(dict.fromkeys(runs)))
        print(json.dumps(rows),flush=True)
        check_quality(rows,height,old,current)
