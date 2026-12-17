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
RATES = {360: 465, 720: 1440, 1080: 3150}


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


def pick(width, height, duration, cores, total_mem, budget, ceiling):
    """Фиксированная лестница, без увеличения разрешения и параллельных кодировщиков."""
    require(2 <= width <= 8192 and 2 <= height <= 8192 and width*height <= 34_000_000)
    require(2 <= duration <= 86400 and math.isfinite(duration))
    cap = 360 if cores < 2 or total_mem < 1400*MIB else 720 if cores < 4 or total_mem < 3000*MIB else 1080
    levels = []
    left = budget
    for target, rate in RATES.items():
        if target > min(cap, ceiling):
            break
        h = min(height, target)//2*2
        w = max(2, round(width*h/height/2)*2)
        if w > 3840 or (levels and h == levels[-1]["height"]):
            break
        # Запас на отклонение битрейта, контейнер и адресацию томов.
        estimate = int((rate+96)*1000*duration/8*1.22) + 128*1024
        if estimate > left:
            break
        left -= estimate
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
    require(container in ("webm", "mp4"))
    args = ["-protocol_whitelist", "file", "-f", "matroska" if container=="webm" else "mov"]
    if container=="mp4":
        args += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return args+["-i", "/proc/self/fd/0"]


def limits(max_size):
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
        require(self.container in ("mp4", "webm") and self.ceiling in RATES)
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
        self.child = None
        self.percent = 0
        self.read_index = 0
        self.tail = b""

    def push(self, data):
        require(not self.levels and 0 < len(data) <= CHUNK and self.source.tell()+len(data) <= self.size)
        require(shutil.disk_usage("/dev/shm").free > len(data)+32*MIB and available() > 384*MIB, "space")
        self.source.write(data)

    def launch(self):
        level = self.levels[len(self.sizes)]
        room = min(self.budget-sum(self.sizes), shutil.disk_usage("/dev/shm").free-32*MIB)
        require(room > 0 and available() > 384*MIB, "space")
        self.source.seek(0)
        target = tempfile.TemporaryFile(dir="/dev/shm")
        self.files.append(target)
        filters = "fps={},scale={}:{}:flags=bicubic,setsar=1".format(self.fps,level["width"],level["height"])
        args = sandbox("ffmpeg")+["-nostdin", "-y", "-nostats", "-progress", "pipe:2",
                                  "-filter_threads", "1", "-threads", str(self.threads)]
        args += input_args(self.container)
        args += ["-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
                 "-vf", filters, "-pix_fmt", "yuv420p", "-c:v", "libvpx-vp9", "-threads", str(self.threads),
                 "-deadline", "good", "-cpu-used", "4", "-lag-in-frames", "0",
                 "-row-mt", "1", "-tile-columns", "1" if level["height"] >= 720 else "0",
                 "-reserve_index_space", str(index_space(self.duration)),
                 "-b:v", str(level["rate"])+"k", "-g", str(2*self.fps), "-keyint_min", str(2*self.fps),
                 "-force_key_frames", "expr:gte(t,n_forced*2)", "-c:a", "libopus", "-ac", "2",
                 "-ar", "48000", "-b:a", "96k", "-fflags", "+bitexact", "-f", "webm", "/proc/self/fd/1"]
        self.child = subprocess.Popen(args,stdin=self.source,stdout=target,stderr=subprocess.PIPE,
                                      preexec_fn=lambda:limits(room))
        os.set_blocking(self.child.stderr.fileno(), False)
        self.percent = 0
        self.tail = b""

    def poll(self):
        if not self.levels:
            require(self.source.tell()==self.size)
            w,h,self.duration,self.fps = inspect(self.source,self.container)
            self.levels = pick(w,h,self.duration,self.cores,self.memory,self.budget,self.ceiling)
            self.launch()
        if self.child is not None:
            code = self.child.poll()
            raw = self.child.stderr.read(65536) or b""
            lines = (self.tail+raw).split(b"\n")
            self.tail = lines.pop()[-256:]
            for line in lines:
                if line.startswith(b"out_time_us=") and line[12:].isdigit():
                    self.percent = min(99, int(int(line[12:])/10000/self.duration))
            if code is not None:
                self.child.stderr.close()
                self.child = None
                length = self.files[-1].seek(0,2)
                require(code==0 and 0<length<=self.budget-sum(self.sizes), "encode")
                self.files[-1].seek(0)
                self.sizes.append(length)
                if len(self.sizes)<len(self.levels):
                    self.launch()
                else:
                    self.source.close()
        return dict(levels=[v["height"] for v in self.levels], completed=len(self.sizes),
                    progress=self.percent, sizes=self.sizes if not self.child else [])

    def read(self):
        require(self.levels and len(self.sizes)==len(self.levels) and self.read_index<len(self.files))
        f = self.files[self.read_index]
        data = f.read(CHUNK)
        require(data)
        if f.tell()==self.sizes[self.read_index]:
            f.close()
            self.read_index+=1
        return data

    def close(self):
        if self.child is not None:
            if self.child.poll() is None:
                self.child.kill()
            self.child.wait()
            self.child.stderr.close()
        self.source.close()
        for f in self.files:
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
    main()
