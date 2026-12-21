"""Локальная подготовка ролика. Канал только между нативной панелью и дочерним процессом."""
import json
import math
import os
from pathlib import Path
import resource
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from fractions import Fraction

MIB = 1024**2
LIMIT = 1024*MIB
CHUNK = 2*MIB
# Публикация кодируется один раз. Сохраняем полосу звука при любом разрешении.
RATES = {360: 465, 720: 1440, 1080: 3150, 2160: 10500}
MUSIC=("mp3","ogg","opus","flac","m4a","wav","aac")


def index_space(duration):
    # Резерв перед первым кластером WebM под точки перемотки раз в две секунды.
    # Очень длинные ролики оставляем со штатным индексом, без большого префикса.
    size = 512 + 64 * math.ceil(duration / 2)
    return size if size <= 128*1024 else 0


class Rejected(Exception):
    pass


def require(ok, code="invalid"):
    if not ok:
        raise Rejected(code)


def available():
    mem = Path("/proc/meminfo").read_text().split("MemAvailable:", 1)[1]
    return int(mem.split()[0])*1024


def estimate(rate, duration):
    return int((rate+96)*1000*duration/8*1.22) + 128*1024


def power_ready():
    # Только системные показания. Если модуль датчиков недоступен, остаёмся
    # в обычном режиме. Изолированным процессам датчики не передаются.
    try:
        from network_store import battery_state, temperature
        battery, draining = battery_state()
        temp = temperature()
        return (battery is None or draining is False) and (temp is None or temp < 80)
    except (ImportError, OSError, ValueError):
        return False


def parallel_limits(levels, duration, cores, budget):
    if cores < 4 or len(levels) < 2:
        return []
    # Две независимые области вывода. Даже при превышении битрейта общий
    # лимит всех версий не больше исходной квоты и свободной временной памяти.
    caps = [max(MIB, 2*estimate(level["rate"], duration)) for level in levels]
    if sum(caps) > budget or available() < 3584*MIB + sum(caps) or not power_ready():
        return []
    return caps


def pick(width, height, duration, cores, total_mem, budget, ceiling):
    """Фиксированная лестница, без увеличения разрешения исходника."""
    require(2 <= width <= 8192 and 2 <= height <= 8192 and width*height <= 34_000_000)
    require(2 <= duration <= 86400 and math.isfinite(duration))
    cap = 360 if cores < 2 or total_mem < 1400*MIB else 720 if cores < 4 or total_mem < 3000*MIB else 1080
    ultra=ceiling==2160 and height>=2160 and cores>=4 and total_mem>=3000*MIB
    if ultra:cap=2160
    levels = []
    left = budget
    for target, rate in RATES.items():
        if ultra and target==720:continue
        if target > min(cap, ceiling):
            break
        h = min(height, target)//2*2
        w = max(2, round(width*h/height/2)*2)
        if w > 3840 or (levels and h == levels[-1]["height"]):
            break
        # Запас на отклонение битрейта, контейнер и адресацию томов.
        size = estimate(rate,duration)
        if size > left:
            break
        left -= size
        levels.append(dict(width=w, height=h, rate=rate))
    require(levels, "space")
    return levels


def sandbox(tool):
    # Внутри нет домашнего каталога, сокетов хоста и сетевых интерфейсов хоста.
    # Вход и выход — унаследованные анонимные файлы 0 и 1. Контейнер может перематывать их.
    require(tool in ("ffprobe", "ffmpeg"))
    program = "/usr/bin/"+tool
    cmd = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
           "--clearenv", "--setenv", "LC_ALL", "C", "--setenv", "OPENBLAS_NUM_THREADS", "1",
           "--ro-bind", program, program, "--ro-bind", "/usr/lib", "/usr/lib",
           "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
           "--ro-bind", "/etc/alternatives", "/etc/alternatives",
           "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache", "--proc", "/proc", "--dev", "/dev"]
    if Path("/usr/lib64").is_dir():
        cmd.extend(["--ro-bind", "/usr/lib64", "/usr/lib64"])
    return cmd+[program, "-loglevel", "error", "-max_alloc", str(256*MIB)]


def input_args(container):
    formats={"webm":"matroska","mkv":"matroska","mp4":"mov","avi":"avi","mp3":"mp3",
             "flac":"flac","m4a":"mov","wav":"wav","ogg":"ogg","opus":"ogg","aac":"aac"}
    require(container in formats)
    args = ["-protocol_whitelist", "file", "-f", formats[container]]
    if container in ("mp4","m4a"):
        args += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return args+["-i", "/proc/self/fd/0"]


def limits(max_size, cpus=None):
    if cpus:
        os.sched_setaffinity(0,cpus)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (max_size, max_size))
    resource.setrlimit(resource.RLIMIT_AS, (1536*MIB, 1536*MIB))
    resource.setrlimit(resource.RLIMIT_CPU, (7200, 7200))
    os.nice(10)


def inspect(source, container):
    cmd = sandbox("ffprobe")+["-select_streams", "v:0", "-show_streams", "-show_entries", "format=duration", "-of", "json"]+input_args(container)
    source.seek(0)
    with tempfile.TemporaryFile(dir="/dev/shm") as result:
        ret = subprocess.run(cmd, stdin=source, stdout=result, stderr=subprocess.DEVNULL,
                             preexec_fn=lambda:limits(65536), timeout=12)
        require(ret.returncode == 0, "decode")
        result.seek(0)
        info = json.load(result)
    video = info["streams"][0]
    width, height = video["width"], video["height"]
    if int(video.get("tags",{}).get("rotate",0))%180 or any(item.get("rotation", 0)%180 for item in video.get("side_data_list", [])):
        width, height = height, width
    duration = float(info["format"]["duration"])
    fps = float(Fraction(video.get("avg_frame_rate", "0") or "0")) if video.get("avg_frame_rate")!="0/0" else 0
    return width, height, duration, max(1, min(30, round(fps or 25)))


class Encoder:
    def __init__(self, msg):
        self.size = msg["size"]
        self.container = msg["container"]
        self.ceiling = msg["ceiling"]
        quota = msg["budget"]
        require(type(self.size) is int and 0 < self.size <= LIMIT)
        require(self.container in ("mp4","webm","mkv","avi",*MUSIC) and self.ceiling in RATES)
        require(type(quota) is int and 0 <= quota <= LIMIT)
        require(all(os.access("/usr/bin/"+name, os.X_OK) for name in ("bwrap", "ffmpeg", "ffprobe")), "tools")
        self.memory = available()
        free = shutil.disk_usage("/dev/shm").free
        # Учитываем копии в браузере при создании File и сохраняем запас для системы.
        self.budget = min(quota - quota//100, free-self.size-64*MIB, (self.memory-self.size-512*MIB)//3)
        require(self.budget > 0, "space")
        self.cores = len(os.sched_getaffinity(0))
        self.threads = max(1, min(3, self.cores-1))
        self.source = tempfile.TemporaryFile(dir="/dev/shm")
        self.files = []
        self.sizes = []
        self.levels = []
        self.running = {}
        self.serial = False
        self.cpus = None
        self.overall = 0
        self.read_index = 0
        self.checked = None

    def push(self, data):
        require(not self.levels and self.checked is None and 0 < len(data) <= CHUNK and self.source.tell()+len(data) <= self.size)
        require(shutil.disk_usage("/dev/shm").free > len(data)+32*MIB and available() > 384*MIB, "space")
        self.source.write(data)

    def launch(self, index):
        level = self.levels[index]
        limited = bool(self.caps) and not self.serial
        reserved = sum(task["room"] for task in self.running.values())
        room = min(self.budget-sum(self.sizes)-reserved,
                   shutil.disk_usage("/dev/shm").free-32*MIB-reserved)
        if limited:
            room = min(room,self.caps[index])
        require(room > 0 and available() > 384*MIB, "space")
        # Дочерние процессы получают независимые дескрипторы только для чтения.
        self.source.flush()
        target = tempfile.TemporaryFile(dir="/dev/shm")
        self.files[index]=target
        threads = min(self.threads,(len(self.cpus)+1)//2) if limited else self.threads
        filters = "fps={},scale={}:{}:flags=bicubic,setsar=1".format(self.fps,level["width"],level["height"])
        args = sandbox("ffmpeg")+["-nostdin", "-y", "-nostats", "-progress", "pipe:2",
                                  "-filter_threads", "1", "-threads", str(threads)]
        args += input_args(self.container)
        if self.container in MUSIC:
            args+=["-map","0:a:0","-vn","-sn","-dn","-map_metadata","-1","-map_metadata:s","-1","-map_chapters","-1",
                   "-reserve_index_space",str(index_space(self.duration)),"-c:a","libopus","-ac","2","-ar","48000",
                   "-b:a","160k","-fflags","+bitexact","-f","webm","/proc/self/fd/1"]
        else:
            args += ["-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
                 "-vf", filters, "-pix_fmt", "yuv420p", "-c:v", "libvpx-vp9", "-threads", str(threads),
                 "-deadline", "good", "-cpu-used", "4", "-lag-in-frames", "0",
                 "-row-mt", "1", "-tile-columns", "1" if level["height"] >= 720 else "0",
                 "-reserve_index_space", str(index_space(self.duration)),
                 "-b:v", str(level["rate"])+"k", "-g", str(2*self.fps), "-keyint_min", str(2*self.fps),
                 "-force_key_frames", "expr:gte(t,n_forced*2)", "-c:a", "libopus", "-ac", "2",
                 "-ar", "48000", "-b:a", "96k", "-fflags", "+bitexact", "-f", "webm", "/proc/self/fd/1"]
        with open(f"/proc/self/fd/{self.source.fileno()}","rb") as source:
            child = subprocess.Popen(args,stdin=source,stdout=target,stderr=subprocess.PIPE,
                                     preexec_fn=lambda:limits(room,self.cpus))
        self.running[index]=dict(child=child,room=room,limited=limited,percent=0,tail=b"")
        os.set_blocking(child.stderr.fileno(),False)

    def poll(self):
        if not self.levels:
            require(self.source.tell()==self.size)
            if self.container in MUSIC or self.container in ("mkv","avi"):
                sys.path.insert(0,str(Path(__file__).resolve().parent))
                from document_cdr import stream_scan,tracks
                self.source.flush()
                # Проверка больших файлов не должна блокировать опрос и отмену из интерфейса.
                if self.checked is None:
                    import threading
                    from concurrent.futures import Future
                    self.checked=Future()
                    def scan_source():
                        try:
                            with open(f"/proc/self/fd/{self.source.fileno()}","rb") as copy:
                                stream_scan(copy)
                            self.checked.set_result(True)
                        except Exception:
                            self.checked.set_result(False)
                    threading.Thread(target=scan_source,daemon=True).start()
                if not self.checked.done():return {"checking":True}
                require(self.checked.result(),"scan")
            if self.container in MUSIC:
                _,_,self.duration,_=tracks(self.source,self.container)
                require(2<=self.duration<=14400)
                self.fps=1
                self.levels=[dict(width=0,height=0,rate=160)]
            else:
                w,h,self.duration,self.fps = inspect(self.source,self.container)
                self.levels = pick(w,h,self.duration,self.cores,self.memory,self.budget,self.ceiling)
            self.caps = parallel_limits(self.levels,self.duration,self.cores,self.budget)
            self.pending = list(range(len(self.levels)))
            self.files = [None]*len(self.levels)
            self.sizes = [0]*len(self.levels)
            if self.caps:
                # Полная версия самая долгая. Пока она готовится, второй
                # процесс последовательно обрабатывает малые разрешения.
                self.pending.insert(0,self.pending.pop())
                self.cpus = sorted(os.sched_getaffinity(0))[:min(6,self.cores-1)]
        for index,task in list(self.running.items()):
            child=task["child"]
            code=child.poll()
            raw=child.stderr.read(65536) or b""
            lines=(task["tail"]+raw).split(b"\n")
            task["tail"]=lines.pop()[-256:]
            for line in lines:
                if line.startswith(b"out_time_us=") and line[12:].isdigit():
                    task["percent"]=min(99,int(int(line[12:])/10000/self.duration))
            if code is None:
                continue
            child.stderr.close()
            del self.running[index]
            f=self.files[index]
            length=f.seek(0,2)
            if task["limited"] and length>=task["room"]:
                # Сложная сцена исчерпала свою долю. После остальных задач
                # повторяем только эту дорожку с оставшейся общей квотой.
                f.close()
                self.files[index]=None
                self.pending.append(index)
                self.serial=True
                continue
            require(code==0 and 0<length<=self.budget-sum(self.sizes),"encode")
            f.seek(0)
            self.sizes[index]=length
        while self.pending and len(self.running)<(2 if self.caps and not self.serial else 1):
            if self.running and (available()<2048*MIB or not power_ready() or
                    shutil.disk_usage("/dev/shm").free < sum(self.caps)+32*MIB):
                self.serial=True
                break
            self.launch(self.pending.pop(0))
        done=sum(bool(s) for s in self.sizes)
        if not self.running:
            require(done==len(self.levels))
            self.source.close()
        result=dict(levels=[v["height"] for v in self.levels],completed=done,
                    progress=next((v["percent"] for v in self.running.values()),99),
                    sizes=self.sizes if not self.running else [])
        if self.caps and self.running:
            result["active"]=[self.levels[i]["height"] for i in sorted(self.running)]
            total=100*done+sum(task["percent"] for task in self.running.values())
            self.overall=max(self.overall,total//len(self.levels))
            result["overall"]=self.overall
        return result

    def read(self):
        require(self.levels and all(self.sizes) and not self.running and self.read_index<len(self.files))
        f = self.files[self.read_index]
        data = f.read(CHUNK)
        require(data)
        if f.tell()==self.sizes[self.read_index]:
            f.close()
            self.read_index+=1
        return data

    def close(self):
        for task in self.running.values():
            child=task["child"]
            if child.poll() is None:
                child.kill()
            child.wait()
            child.stderr.close()
        self.running.clear()
        self.source.close()
        for f in self.files:
            if f is not None:
                f.close()


def send(value):
    binary = isinstance(value,bytes)
    data = value if binary else json.dumps(value).encode("ascii")
    sys.stdout.buffer.write(struct.pack(">BI",int(binary),len(data))+data)
    sys.stdout.buffer.flush()


def main():
    encoder = None
    start = time.monotonic()
    try:
        while time.monotonic()-start < 7200:
            signal.alarm(40)
            line = sys.stdin.buffer.readline(512)
            if not line:
                return
            require(line.endswith(b"\n"))
            msg = json.loads(line)
            op = msg["op"]
            if encoder is None:
                require(op=="start")
                encoder=Encoder(msg)
                send({"ready":True})
            elif op=="put":
                n=msg["bytes"]
                require(type(n) is int and 0<n<=CHUNK)
                data=sys.stdin.buffer.read(n)
                require(len(data)==n)
                encoder.push(data)
                send({"received":n})
            elif op=="status":
                send(encoder.poll())
            elif op=="read":
                send(encoder.read())
            else:
                raise Rejected("invalid")
    except Rejected as e:
        send({"error":str(e)})
    except Exception:
        send({"error":"decode"})
    finally:
        if encoder:
            encoder.close()


if __name__=="__main__":
    # В режиме python -I путь к установленным модулям не добавляется автоматически.
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main()
