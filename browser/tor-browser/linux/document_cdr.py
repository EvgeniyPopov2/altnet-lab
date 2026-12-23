"""Local attachment quarantine. Only the isolated worker parses document formats."""
import hashlib
import json
from contextlib import contextmanager, ExitStack
from io import BytesIO
import os
from pathlib import Path
import re
import resource
import stat
import struct
import subprocess
import sys
import unicodedata
import zipfile

MIB = 1024**2
LIMIT = 10*MIB
TRANSFER_LIMIT = 64*MIB
OFFICE = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml",
          "odt": "text", "ods": "spreadsheet", "odp": "presentation"}
FORMATS = {"pdf", "zip", "txt", "png", *OFFICE}
IMAGES = {"png": "PNG", "jpeg": "JPEG", "jpg": "JPEG", "webp": "WEBP", "gif": "GIF"}
SCAN_DIR = Path("/var/lib/clamav")


class Blocked(Exception):
    pass


def require(ok):
    if not ok:
        raise Blocked()


def bounded(data):
    require(0 < len(data) <= LIMIT)
    return data


def limits(scan_job=False):
    # ClamAV сверяет предел процесса с max-scansize до чтения файла.
    file_limit = (160 if scan_job else 80)*MIB
    for kind, size in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, file_limit),
                       (resource.RLIMIT_AS, 2048*MIB), (resource.RLIMIT_CPU, 60),
                       (resource.RLIMIT_NOFILE, 256)):
        resource.setrlimit(kind, (size, size))


def isolate(scanner):
    # No host networking, profile, D-Bus or writable host mount. No input paths from IPC.
    cmd = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
           "--clearenv", "--setenv", "LC_ALL", "C.UTF-8", "--setenv", "HOME", "/tmp",
           "--setenv", "PATH", "/usr/bin", "--setenv", "SAL_USE_VCLPLUGIN", "svp",
           "--setenv", "OMP_NUM_THREADS", "1", "--setenv", "TZ", "UTC",
           "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
           "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp"]
    for entry in ("ld.so.cache", "alternatives", "fonts", "libreoffice", "papersize", "localtime"):
        cmd += ["--ro-bind-try", "/etc/"+entry, "/etc/"+entry]
    if scanner:
        cmd += ["--setenv", "GLIBC_TUNABLES", "glibc.malloc.tcache_count=0:glibc.malloc.arena_max=1:glibc.malloc.mxfast=0:glibc.malloc.trim_threshold=0:glibc.malloc.mmap_threshold=65536",
                "--ro-bind", str(SCAN_DIR), str(SCAN_DIR),
                "--ro-bind-try", "/etc/clamav/certs", "/etc/clamav/certs"]
    else:
        cmd += ["--ro-bind", str(Path(__file__).resolve()), "/worker.py"]
    return cmd


@contextmanager
def scan_slot():
    """Один движок на домашний каталог. В очередь попадают только процессы AltNet."""
    import fcntl,time
    root=Path.home()/".local/share/altnet/attachments-v1"
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(root.resolve()==root)
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    # flock на каталогах не оставляет PID, путей и других файлов после сбоя.
    # Родитель сообщает о спросе, отдельный каталог защищает сам движок.
    with ExitStack() as stack:
        def directory(d):
            fd=os.open(d,flags)
            stack.callback(os.close,fd)
            require(os.fstat(fd).st_uid==os.getuid())
            return fd
        active=directory(root)
        require(not os.fstat(active).st_mode&0o077)
        queue=directory(root.parent)
        def waiting():
            try:fcntl.flock(queue,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:return True
            fcntl.flock(queue,fcntl.LOCK_UN)
            return False
        deadline=time.monotonic()+65
        for fd in (queue,active):
            while True:
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    require(time.monotonic()<deadline)
                    time.sleep(.05)
        fcntl.flock(queue,fcntl.LOCK_UN)
        yield waiting


def scan(data):
    # An empty database, stale signatures, parser limits and scanner failures never approve a file.
    require_db = ("main", "daily")
    if not all(any((SCAN_DIR/(name+suffix)).is_file() for suffix in (".cvd", ".cld"))
               for name in require_db):
        raise RuntimeError()
    cmd = isolate(True)+["/usr/bin/clamscan", "--stdout", "--no-summary", "--disable-cache", "--official-db-only=yes",
                         "--fail-if-cvd-older-than=7", "--alert-exceeds-max=yes", "--alert-encrypted=yes",
                         "--max-filesize=65M", "--max-scansize=160M", "--max-files=2048",
                         "--max-recursion=8", "--max-scantime=30000", "-"]
    with scan_slot():
        result = subprocess.run(cmd, input=data, capture_output=True, timeout=72, preexec_fn=lambda: limits(True))
    if result.returncode == 1:
        raise Blocked()
    if result.returncode or result.stdout.strip() != b"stdin: OK" or result.stderr.strip():
        raise RuntimeError()


def checked(kind, data):
    require(kind in FORMATS)
    scan(bounded(data))
    cmd = isolate(False)+["/usr/bin/python3", "-IB", "/worker.py"]
    if LIMIT==TRANSFER_LIMIT:cmd.append("--transfer")
    cmd+=["--worker",kind]
    # The worker's file-size limit also bounds a misbehaving parser's output.
    with os.fdopen(os.memfd_create("cdr"), "w+b") as result:
        job = subprocess.run(cmd, input=data, timeout=80, stdout=result, stderr=subprocess.DEVNULL,
                             preexec_fn=limits)
        if job.returncode == 11:
            raise RuntimeError()
        require(job.returncode == 0)
        result.seek(0)
        output = result.read(LIMIT+1)
    scan(bounded(output))
    return output


class Budget:
    def __init__(self):
        self.expanded = max(LIMIT,32*MIB)
        self.entries = 512
        self.files = 24
        self.pages = 32
        self.documents = 6


def members(data, budget, office=False):
    """Read by index into memory only. Never pass a member name to a filesystem."""
    require(data.startswith(b"PK\x03\x04"))
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data)-65557))
    require(eocd > 0 and eocd+22 <= len(data))
    disk, start, here, total, length, offset, comment = struct.unpack_from("<4H2LH", data, eocd+4)
    require(not disk and not start and 0 < here == total <= budget.entries and
            length+offset == eocd and eocd+22+comment == len(data))
    budget.entries -= total
    names = set()
    with zipfile.ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        require(len(entries) == total and min(i.header_offset for i in entries) == 0)
        for info in entries:
            path = info.filename.rstrip("/")
            parts = path.split("/")
            key = unicodedata.normalize("NFKC", path).casefold()
            require(info.orig_filename == info.filename and 0 < len(path) <= 240 and
                    len(parts) <= 12 and not set(parts).intersection({"", ".", ".."}) and
                    not any(c in path for c in "\\:") and
                    not any(unicodedata.category(c).startswith("C") for c in path) and key not in names)
            names.add(key)
            mode = stat.S_IFMT(info.external_attr >> 16)
            require(mode in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG) and
                    not info.external_attr & 0x400 and not info.flag_bits & ~0x80e and
                    info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
            require(0 <= info.file_size <= min(LIMIT, budget.expanded) and
                    info.file_size <= max(4096, info.compress_size * 120))
            budget.expanded -= info.file_size
            if info.is_dir():
                require(info.file_size == 0)
                continue
            if not office:
                budget.files -= 1
                require(budget.files >= 0)
            with archive.open(info) as stream:
                raw = stream.read(info.file_size+1)
            require(len(raw) == info.file_size)
            yield path, raw


def check_office(data, kind, budget):
    from defusedxml.ElementTree import fromstring
    package = dict(members(data, budget, True))
    if kind.startswith("o"):
        require(package.get("mimetype") == ("application/vnd.oasis.opendocument."+OFFICE[kind]).encode()
                and "content.xml" in package and "META-INF/manifest.xml" in package)
    else:
        require(OFFICE[kind] in package and "[Content_Types].xml" in package and "_rels/.rels" in package)
    for name, value in package.items():
        low = name.lower()
        require(not any(part in low for part in ("vba", "macros/", "activex", "embeddings/", "externallinks/",
                                                "scripts/", "basic/", "oleobject", "customui/", "macrosheets/")))
        if low.endswith((".xml", ".rels")) or low == "manifest.rdf":
            root = fromstring(value, forbid_dtd=True)
            for node in root.iter():
                tag = node.tag.split("}")[-1].lower()
                if tag == "scripts":
                    require(not len(node) and not (node.text or "").strip())
                require(tag not in ("script", "event-listener", "object", "object-ole", "oleobject",
                                    "encrypted-data", "encryption-data", "dde-link", "ddelink", "altchunk"))
                for attr, text in node.attrib.items():
                    attr = attr.split("}")[-1].lower()
                    text = text.strip().lower()
                    if attr == "contenttype":
                        require(not any(w in text for w in ("macroenabled", "vba", "oleobject", "activex")))
                    if attr == "targetmode":
                        require(text != "external")
                    if attr in ("href", "target"):
                        require(not re.match(r"^(?:[a-z][\w+.-]*:|[/\\]{2})", text))
        else:
            require(low.endswith((".png", ".jpeg", ".jpg", ".gif", ".webp")) or low == "mimetype")
    # Give Office exactly the objects inspected above, without original ZIP headers or extra bytes.
    normalized = BytesIO()
    with zipfile.ZipFile(normalized, "w") as out:
        for name, value in package.items():
            out.writestr(name, value)
    return normalized.getvalue()


def stream(payload, fields=b""):
    return b"<< "+fields+b" /Length %d >>\nstream\n" % len(payload)+payload+b"\nendstream"


def static_pdf(pages):
    # Fixed PDF/A-1b structure. No source objects, fonts, actions, links, Info or attachments.
    srgb = Path("/usr/share/color/icc/sRGB.icc").read_bytes()
    require(srgb[36:40] == b"acsp" and srgb[16:20] == b"RGB ")
    xml = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           b'<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/" '
           b'pdfaid:part="1" pdfaid:conformance="B"/></rdf:RDF></x:xmpmeta>')
    objects = [b"<< /Type /Catalog /Pages 2 0 R /Metadata 3 0 R /OutputIntents [4 0 R] >>", None,
               stream(xml, b"/Type /Metadata /Subtype /XML"),
               b"<< /Type /OutputIntent /S /GTS_PDFA1 /OutputConditionIdentifier (sRGB) /DestOutputProfile 5 0 R >>",
               stream(srgb, b"/N 3")]
    kids = []
    size = 0
    for width, height, jpeg, paper in pages:
        size += len(jpeg)
        require(size <= LIMIT)
        page = len(objects)+1
        kids.append(b"%d 0 R" % page)
        objects += [
            (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] /Resources << /XObject << /Im %d 0 R >> >> "
             b"/Contents %d 0 R >>") % (*paper, page+1, page+2),
            stream(jpeg, (b"/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                          b"/BitsPerComponent 8 /Filter /DCTDecode") % (width, height)),
            stream(b"q %.3f 0 0 %.3f 0 0 cm /Im Do Q" % paper)]
    objects[1] = b"<< /Type /Pages /Count %d /Kids [" % len(kids)+b" ".join(kids)+b"] >>"
    out = BytesIO(b"")
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for idx, obj in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % idx+obj+b"\nendobj\n")
    xref = out.tell()
    count = len(objects)+1
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % count)
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    identity = hashlib.sha256(out.getvalue()).hexdigest()[:32].encode()
    out.write(b"trailer\n<< /Size %d /Root 1 0 R /ID [<%s><%s>] >>\nstartxref\n%d\n%%%%EOF\n" %
              (count, identity, identity, xref))
    return bounded(out.getvalue())


def render(data, kind, budget):
    from PIL import Image
    budget.documents -= 1
    require(budget.documents >= 0)
    if kind in OFFICE:
        data = check_office(data, kind, budget)
        source = Path("input."+kind)
        source.write_bytes(data)
        # One disposable, offline, high-security user profile per conversion.
        profile = Path.cwd()/("lo"+str(budget.documents))
        (profile/"user").mkdir(parents=True)
        (profile/"user/registrymodifications.xcu").write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>')
        subprocess.run(["/usr/bin/libreoffice", "-env:UserInstallation="+profile.as_uri(),
                        "--headless", "--norestore", "--nodefault", "--convert-to", "pdf", str(source)],
                       check=True, timeout=30, stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        source.unlink()
        pdf = Path("input.pdf")
        require(pdf.is_file() and not pdf.is_symlink() and 0 < pdf.stat().st_size <= 32*MIB)
        data = pdf.read_bytes()
        pdf.unlink()
    require(data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF"))
    Path("source.pdf").write_bytes(data)
    info = subprocess.check_output(["/usr/bin/pdfinfo", "source.pdf"], timeout=8)
    matches = re.findall(rb"(?m)^Pages:[ \t]+([0-9]+)[ \t]*$", info)
    require(len(matches) == 1 and re.findall(rb"(?m)^Encrypted:[ \t]+(.*)$", info) == [b"no"])
    count = int(matches[0])
    require(0 < count <= budget.pages)
    budget.pages -= count
    info = subprocess.check_output(["/usr/bin/pdfinfo", "-f", "1", "-l", str(count), "source.pdf"], timeout=8)
    sizes = re.findall(rb"(?m)^Page +(\d+) size: +([\d.]+) x ([\d.]+) pts", info)
    require(len(sizes) == count)

    def images():
        for i in range(1, count+1):
            index, w, h = sizes[i-1]
            paper = float(w), float(h)
            require(int(index) == i and min(paper) >= 1 and max(paper) <= 14400)
            proc = subprocess.run(["/usr/bin/pdftoppm", "-f", str(i), "-l", str(i), "-scale-to", "1800",
                                   "-singlefile", "source.pdf"],
                                  capture_output=True, check=True, timeout=12)
            require(b"Error" not in proc.stderr)
            with Image.open(BytesIO(proc.stdout), formats=["PPM"]) as bitmap:
                require(0 < min(bitmap.size) and max(bitmap.size) <= 1801)
                jpeg = BytesIO()
                bitmap.convert("RGB").save(jpeg, "JPEG", quality=92, subsampling=0)
                if (bitmap.width < bitmap.height) != (paper[0] < paper[1]):
                    paper = paper[::-1]
                yield bitmap.width, bitmap.height, jpeg.getvalue(), paper

    result = static_pdf(images())
    Path("source.pdf").unlink()
    return result


def sanitize(kind, data, budget, depth=0):
    bounded(data)
    if kind == "txt":
        text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        require(text and not text.startswith(("MZ", "#!", "%PDF-", "PK\x03\x04")) and
                all(c in "\t\n" or not unicodedata.category(c).startswith("C") for c in text))
        return "txt", text.encode()
    if kind in IMAGES and (depth or kind == "png"):
        from PIL import Image, ImageOps
        with Image.open(BytesIO(data), formats=[IMAGES[kind]]) as image:
            require(image.width*image.height <= 16000000 and max(image.size) <= 16384)
            encoded = BytesIO()
            pixels = ImageOps.exif_transpose(image).convert("RGBA")
            pixels.info.clear()
            pixels.save(encoded, "PNG")
            return "png", bounded(encoded.getvalue())
    if kind in OFFICE or kind == "pdf":
        return "pdf", render(data, kind, budget)
    require(kind == "zip" and depth < 2)
    result = BytesIO()
    with zipfile.ZipFile(result, "w") as out:
        for i, (name, value) in enumerate(members(data, budget), 1):
            require("." in name.split("/")[-1])
            ext, clean = sanitize(name.rsplit(".", 1)[1].lower(), value, budget, depth+1)
            item = zipfile.ZipInfo(f"file-{i:02d}.{ext}", date_time=(1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | 0o600) << 16
            # Stored entries keep the canonical archive within the input expansion policy.
            out.writestr(item, clean)
            require(result.tell() <= LIMIT)
        require(out.filelist)
    return "zip", bounded(result.getvalue())


# Одноразовый процесс, связанный с открытым профилем. Содержимое больших
# вложений помещается только в анонимные файлы с ограниченным сроком жизни.
STREAM_LIMIT=3*1024**3
STREAM_BLOCK=8*192*1024


def stream_scan(source):
    source.seek(0)
    # Перечитываем перекрытие из того же файла. Конкатенация здесь
    # раньше удваивала память входного буфера на всём протяжении проверки.
    offset=0
    while True:
        overlap=min(offset,65536)
        source.seek(offset-overlap)
        chunk=source.read(60*MIB+overlap)
        if len(chunk)<=overlap:break
        scan(chunk)
        offset+=len(chunk)-overlap
        del chunk


def stream_text(source,out):
    import io
    source.seek(0)
    # Универсальные переводы строк и декодер сохраняют границы между блоками.
    reader=io.TextIOWrapper(source,encoding="utf-8-sig",errors="strict",newline=None)
    try:
        while True:
            text=reader.read(MIB)
            if not text:break
            if out.tell()==0:require(not text.startswith(("MZ","#!","%PDF-","PK\x03\x04")))
            require(not re.search(r"[\x00-\x08\x0b-\x1f\x7f]",text))
            if not text.isascii():
                require(all(c in "\t\n" or not unicodedata.category(c).startswith("C") for c in text))
            out.write(text.encode())
            require(out.tell()<=STREAM_LIMIT)
    finally:
        reader.detach()


MUSIC=("mp3","ogg","opus","flac","m4a","wav","aac")
MEDIA=("webm","mp4","mkv","avi",*MUSIC)
VOD2=b"ALTVOD2\n"
HD_MAX=16*MIB


def tracks(source,kind):
    import tempfile,math
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import movie_encoder as media
    source.seek(0)
    # Не запрашиваем заголовки с названиями дорожек, тегами или вложенными картинками.
    cmd=media.sandbox("ffprobe")+["-show_entries","stream=codec_type,codec_name,index:format=duration",
        "-of","json"]+media.input_args(kind)
    with tempfile.TemporaryFile(dir="/dev/shm") as result:
        ret=subprocess.run(cmd,stdin=source,stdout=result,stderr=subprocess.DEVNULL,
                           timeout=15,preexec_fn=lambda:media.limits(65536))
        require(ret.returncode==0)
        result.seek(0)
        info=json.load(result)
    rows=info["streams"]
    require(1<=len(rows)<=64)
    audio=sum(t["codec_type"]=="audio" for t in rows)
    music=kind in MUSIC or not any(t["codec_type"]=="video" for t in rows)
    require(0<=audio<=4 and (not music or audio==1))
    duration=float(info["format"]["duration"])
    require(math.isfinite(duration) and 0<duration<=14400)
    subs=[t["index"] for t in rows if t.get("codec_name") in ("subrip","ass","ssa","webvtt","mov_text")
          and t["codec_type"]=="subtitle"][:4]
    return music,audio,duration,subs


def captions(source,kind,index,root):
    import tempfile,movie_encoder as media
    require(type(index) is int and 0<=index<64)
    source.seek(0)
    with tempfile.TemporaryFile(dir=root) as text:
        cmd=media.sandbox("ffmpeg")+["-nostdin","-y","-xerror"]+media.input_args(kind)+[
            "-map",f"0:{index}","-map_metadata","-1","-map_chapters","-1","-c:s","srt","-f","srt","/proc/self/fd/1"]
        ret=subprocess.run(cmd,stdin=source,stdout=text,stderr=subprocess.DEVNULL,
                           timeout=45,preexec_fn=lambda:media.limits(MIB))
        require(ret.returncode==0 and 0<text.seek(0,2)<=MIB)
        text.seek(0)
        # Удаляем разметку и команды позиционирования. Клиент повторяет фильтрацию.
        value=re.sub(r"<[^>\n]{0,256}>|\{[^}\n]{0,256}\}","",text.read().decode("utf-8"))
        return "".join(x for x in value if x in "\n\r" or not unicodedata.category(x).startswith("C")).encode()


def stream_video(source,out,kind,preview=False,release=None):
    music,audio,duration,_=tracks(source,kind)
    import movie_encoder as media
    if not music:
        w,h,duration,_=media.inspect(source,kind)
        require(0<w<=4096 and 0<h<=4096 and w*h<=8847360 and 0<duration<=14400)
        if preview:
            require(w<=4096 and h<=2160)
            # Учитываем реальную геометрию после проверки фрагмента, а не заявленный уровень.
            if release and media.available() < 192*MIB + w*h*112:
                release()
    if preview:require(duration<=9)
    source.seek(0)
    cmd=media.sandbox("ffmpeg")+["-nostdin","-y","-xerror","-threads","2"]+media.input_args(kind)
    if not music:
        cmd+=["-map","0:v:0","-c:v","libvpx-vp9","-deadline","realtime","-cpu-used","5","-threads","2",
              "-b:v","0","-crf","30","-pix_fmt","yuv420p","-fpsmax","60"]
    cmd+=["-map","0:a?","-sn","-dn","-map_metadata","-1","-map_metadata:s","-1","-map_chapters","-1",
          "-c:a","libopus","-b:a","160k" if music else "128k","-ac","2","-ar","48000",
          "-f","webm","/proc/self/fd/1"]
    import shutil
    if preview:
        cmd[-3:-3]=["-t","8"]+([] if music else ["-frames:v","242"])
    cap=min(HD_MAX if preview else STREAM_LIMIT,shutil.disk_usage(Path.home()).free-128*MIB)
    require(cap>0)
    result=subprocess.run(cmd,stdin=source,stdout=out,stderr=subprocess.DEVNULL,timeout=7100,
                          preexec_fn=lambda:media.limits(cap))
    require(result.returncode==0)


# В отдельном режиме к очищенному оригиналу добавляются короткие версии
# для просмотра. В оглавлении нет имён, адресов и команд от отправителя.
VOD_MAGIC=b"ALTVOD1\n"
VOD_SECONDS=8
VOD_MAX=4*MIB


def vod_preview(source,kind,out,root,*,limit=STREAM_LIMIT,subtitles=()):
    import tempfile,shutil,math
    music,count_audio,duration,_=tracks(source,kind)
    import movie_encoder as media
    require(2<=duration<=14400)
    if music:
        w,h,fps=0,0,0
        variants=[(0,0)]
    else:
        w,h,duration,fps=media.inspect(source,kind)
        require(2<=w<=4096 and 2<=h<=4096 and w*h<=8847360)
        fps=min(30,fps)
        variants=[(120,34),(180,135),(540,780)]
        if h>=1080:variants.append((1080,3300))
        if h>=2160:variants.append((2160,10500))
    levels=[]
    # Предел на файл дополняет отдельные пределы длительности, памяти, диска и времени.
    with tempfile.TemporaryFile(dir=root) as clips:
        for target,rate in variants:
            frame_rate=min(fps,15) if target==120 else fps
            audio=["-ac","1","-b:a","20k"] if target==120 else ["-ac","2","-b:a","160k" if music else "96k"]
            height=min(target,h)//2*2
            width=min(4096,max(2,round(w*height/h/2)*2)) if h else 0
            if levels and height<=levels[-1]["height"]:continue
            budget=int(duration*(rate+max(1,count_audio)*(160 if music else 96))*200)+8*MIB
            if target>540 and budget>limit-clips.tell():break
            require(shutil.disk_usage(root).free>128*MIB+budget*2 and clips.tell()<limit)
            maximum=HD_MAX if height>540 else VOD_MAX
            with tempfile.TemporaryDirectory(dir=root) as folder:
                cmd=media.sandbox("ffmpeg")
                cmd[1:1]=["--bind",folder,"/clips"]
                source.seek(0)
                cmd+=["-nostdin","-xerror","-threads","2"]+media.input_args(kind)+["-t",str(duration)]
                if not music:
                    cmd+=["-map","0:v:0","-vf",f"fps={frame_rate},scale={width}:{height},setsar=1","-pix_fmt","yuv420p",
                        "-c:v","libvpx-vp9","-deadline","realtime","-cpu-used","6","-threads","2",
                        "-b:v",f"{rate}k","-maxrate",f"{rate*2}k","-bufsize",f"{rate*2}k",
                        "-g",str(frame_rate*VOD_SECONDS),"-force_key_frames",f"expr:gte(t,n_forced*{VOD_SECONDS})"]
                cmd+=["-map","0:a?","-sn","-dn","-map_metadata","-1","-map_metadata:s","-1","-map_chapters","-1",
                    "-c:a","libopus",*audio,"-f","segment","-segment_format","webm",
                    "-segment_time",str(VOD_SECONDS),"-reset_timestamps","1","/clips/%05d.webm"]
                ret=subprocess.run(cmd,stdin=source,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                   timeout=7100,preexec_fn=lambda:media.limits(maximum))
                require(ret.returncode==0)
                sizes=[]
                count=len(os.listdir(folder))
                if music and count>1 and duration-(count-1)*VOD_SECONDS<.04:count-=1
                require(1<=count<=1800 and -0.25<duration-(count-1)*VOD_SECONDS<=VOD_SECONDS+.25)
                for n in range(count):
                    clip=Path(folder)/f"{n:05d}.webm"
                    info=clip.lstat()
                    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=maximum)
                    require(clips.tell()+info.st_size<=limit and shutil.disk_usage(root).free>128*MIB+info.st_size)
                    with clip.open("rb") as f:shutil.copyfileobj(f,clips)
                    sizes.append(info.st_size)
                levels.append(dict(height=height,sizes=sizes))
        require(all(len(t["sizes"])==len(levels[0]["sizes"]) for t in levels))
        ms=max((len(levels[0]["sizes"])-1)*8000+1,min(len(levels[0]["sizes"])*8000,round(duration*1000)))
        fields=dict(ms=ms,levels=levels)
        extended=music or count_audio>1 or bool(subtitles) or levels[-1]["height"]>540
        if extended:
            fields.update(audio=count_audio,subs=[len(t) for t in subtitles])
            for data in subtitles:clips.write(data)
        header=json.dumps(fields,separators=(",",":")).encode()
        require(len(header)<=(180000 if extended else 65536) and len(header)+12+clips.tell()<limit)
        require(shutil.disk_usage(root).free>128*MIB+clips.tell()+len(header)+12)
        out.write((VOD2 if extended else VOD_MAGIC)+struct.pack(">I",len(header))+header)
        clips.seek(0)
        shutil.copyfileobj(clips,out)


def vod_original(raw,original):
    import shutil
    raw.seek(0)
    magic=raw.read(8)
    require(magic in (VOD_MAGIC,VOD2))
    extended=magic==VOD2
    n=struct.unpack(">I",raw.read(4))[0]
    require(0<n<=(180000 if extended else 65536))
    info=json.loads(raw.read(n))
    require(type(info) is dict and set(info)==({"ms","levels","audio","subs"} if extended else {"ms","levels"}) and type(info["ms"]) is int and
            2000<=info["ms"]<=14400000 and type(info["levels"]) is list and 1<=len(info["levels"])<=(5 if extended else 3))
    end=raw.tell()
    if extended:
        require(type(info["audio"]) is int and 0<=info["audio"]<=4 and type(info["subs"]) is list and len(info["subs"])<=4)
        for length in info["subs"]:
            require(type(length) is int and 0<length<=MIB)
            end+=length
    h=-1 if extended else 0
    for row in info["levels"]:
        require(type(row) is dict and set(row)=={"height","sizes"} and type(row["height"]) is int and
                h<row["height"]<=(2160 if extended else 540) and type(row["sizes"]) is list and len(row["sizes"])==(info["ms"]+7999)//8000)
        h=row["height"]
        if not h:require(len(info["levels"])==1 and info["audio"]==1 and not info["subs"])
        for length in row["sizes"]:
            require(type(length) is int and 0<length<=(HD_MAX if h>540 else VOD_MAX))
            end+=length
    require(end<raw.seek(0,2))
    raw.seek(end)
    shutil.copyfileobj(raw,original)
    original.seek(0)


def vod_build(raw,clean,kind,root):
    import tempfile,shutil
    with tempfile.TemporaryFile(dir=root) as original:
        stream_clean(raw,original,kind)
        size=original.seek(0,2)
        music,_,_,indexes=tracks(raw,kind)
        subtitles=[] if music else [captions(raw,kind,i,root) for i in indexes]
        vod_preview(original,"webm",clean,root,limit=STREAM_LIMIT-size,subtitles=subtitles)
        require(shutil.disk_usage(root).free>128*MIB+size)
        original.seek(0)
        shutil.copyfileobj(original,clean)
    return stream_digest(clean,"film")


@contextmanager
def clip_scanner():
    # Слот принадлежит всей операции, включая паузу на перекодирование.
    # Другой просмотр не сможет занять освобождённую память своим сканером.
    with scan_slot() as waiting, ExitStack() as tasks:
        scan=tasks.enter_context(clip_engine())
        def release():
            nonlocal scan
            tasks.close()
            scan=None
        def check(data):
            nonlocal scan
            if scan is None:scan=tasks.enter_context(clip_engine())
            scan(data)
        yield check,waiting,release


@contextmanager
def clip_engine():
    import tempfile,select
    with tempfile.NamedTemporaryFile(dir="/dev/shm",delete=False) as sample:
        path=Path(sample.name)
        try:
            cmd=isolate(True)+["--ro-bind",str(path),"/clip","/usr/bin/stdbuf","-oL",
                "/usr/bin/clamscan","--stdout","--no-summary","--disable-cache","--official-db-only=yes",
                "--fail-if-cvd-older-than=7","--alert-exceeds-max=yes","--alert-encrypted=yes",
                "--max-filesize=65M","--max-scansize=160M","--max-files=2048","--max-recursion=8",
                "--max-scantime=30000","--file-list=/proc/self/fd/0"]
            with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  bufsize=0,preexec_fn=lambda:limits(True)) as p:
                def check(data):
                    sample.seek(0)
                    sample.truncate()
                    sample.write(data)
                    sample.flush()
                    require(p.poll() is None and p.stdin.write(b"/clip\n")==6)
                    require(select.select([p.stdout],[],[],72)[0] and p.stdout.readline(128)==b"/clip: OK\n")
                    sample.seek(0)
                    sample.truncate()
                try:
                    check(b"AltNet")
                    path.unlink()
                    yield check
                finally:
                    if p.poll() is None:
                        p.stdin.close()
                        try:p.wait(timeout=2)
                        except subprocess.TimeoutExpired:p.kill()
        finally:
            path.unlink(missing_ok=True)


def clip_worker(request,reply):
    import select,tempfile,time
    for name in ("main","daily"):
        require(any((SCAN_DIR/(name+suffix)).is_file() for suffix in (".cvd",".cld")))
    with ExitStack() as engine, tempfile.TemporaryFile(dir="/dev/shm") as raw, tempfile.TemporaryFile(dir="/dev/shm") as clean:
        # Загрузка баз может идти одновременно с получением блока.
        # Никакие данные не возвращаются до обеих проверок.
        reply({"ok":True})
        check,waiting,release=engine.enter_context(clip_scanner())
        until=time.monotonic()+14400
        left=0
        while True:
            # Протокол с подтверждением каждого кадра. Не удерживаем сканер
            # за медленной сетью, если ещё один просмотр или документ ждёт.
            while check and not left and not raw.tell():
                if waiting():
                    engine.close()
                    check=None
                    break
                if select.select([sys.stdin.buffer],[],[],.5)[0]:break
                require(time.monotonic()<until)
            msg=request()
            require(time.monotonic()<until)
            if left:
                require(msg=={"phase":"read"})
                block=clean.read(min(left,STREAM_BLOCK))
                require(block)
                left-=len(block)
                reply(block)
                continue
            if "n" in msg:
                n=msg["n"]
                require(type(n) is int and 0<n<=STREAM_BLOCK and raw.tell()+n<=HD_MAX)
                chunk=sys.stdin.buffer.read(n)
                require(len(chunk)==n)
                raw.write(chunk)
                reply({"ok":True})
                continue
            require(msg in ({"phase":"poll"},{"phase":"poll","text":True}) and raw.tell())
            if not check:check,waiting,release=engine.enter_context(clip_scanner())
            raw.seek(0)
            check(raw.read())
            clean.seek(0)
            clean.truncate()
            if msg.get("text") is True:
                require(raw.tell()<=MIB)
                stream_text(raw,clean)
            else:
                stream_video(raw,clean,"webm",preview=True,release=release)
            raw.seek(0)
            raw.truncate()
            left=clean.seek(0,2)
            require(0<left<=HD_MAX)
            clean.seek(0)
            check(clean.read())
            clean.seek(0)
            reply({"size":left})


def stream_clean(source,out,kind):
    stream_scan(source)
    if kind=="txt":stream_text(source,out)
    else:stream_video(source,out,kind)
    return stream_digest(out,"txt" if kind=="txt" else "webm")


def stream_digest(out,kind):
    out.flush()
    size=out.seek(0,2)
    require(0<size<=STREAM_LIMIT)
    stream_scan(out)
    out.seek(0)
    digest=hashlib.sha256()
    for block in iter(lambda:out.read(MIB),b""):digest.update(block)
    cid=digest.hexdigest()
    out.seek(0)
    return dict(size=size,kind=kind,cid="cidv1-sha256-"+cid)


def stream_save(source,kind):
    import secrets
    directory=Path.home()/"Downloads"
    directory.mkdir(mode=0o700,exist_ok=True)
    require(directory.resolve()==directory and directory.stat().st_uid==os.getuid())
    name="altnet-"+secrets.token_hex(8)+"."+kind
    # Создать новое имя атомарно только после всех проверок, без перезаписи.
    fd=os.open(directory,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(source.fileno())
        os.link("/proc/self/fd/"+str(source.fileno()),name,dst_dir_fd=fd,follow_symlinks=True)
    finally:
        os.close(fd)
    return name


def stream_worker():
    import tempfile,shutil,hashlib,threading,struct
    from concurrent.futures import Future
    root=Path.home()/".local/share/altnet/attachments-v1"
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(root.resolve()==root and root.stat().st_uid==os.getuid() and not root.stat().st_mode&0o077)
    def reply(value):
        binary=isinstance(value,bytes)
        data=value if binary else json.dumps(value).encode()
        sys.stdout.buffer.write(struct.pack(">BI",int(binary),len(data))+data)
        sys.stdout.buffer.flush()
    def request():
        line=sys.stdin.buffer.readline(2048)
        return json.loads(line)
    spec=request()
    kind,size=spec["kind"],spec["size"]
    receive=spec["receive"]
    require(type(receive) is bool and type(size) is int and 0<size<=STREAM_LIMIT)
    if kind=="clip":
        require(not receive and size==1)
        return clip_worker(request,reply)
    require(kind in (("txt","webm","film") if receive else ("txt",*MEDIA)))
    require(shutil.disk_usage(root).free>128*MIB+size*2)
    with tempfile.TemporaryFile(dir=root) as raw,os.fdopen(os.open(root,os.O_TMPFILE|os.O_RDWR,0o600),'w+b') as clean:
        reply({"ok":True})
        incoming=hashlib.sha256()
        while raw.tell()<size:
            n=request()["n"]
            require(type(n) is int and 0<n<=STREAM_BLOCK and n<=size-raw.tell())
            require(shutil.disk_usage(root).free>128*MIB+n)
            data=sys.stdin.buffer.read(n)
            require(len(data)==n)
            incoming.update(data)
            raw.write(data)
            reply({"ok":True})
        raw.flush()
        if receive:require(spec["cid"]=="cidv1-sha256-"+incoming.hexdigest())
        future=Future()
        def process():
            try:
                if kind=="film":
                    stream_scan(raw)
                    with tempfile.TemporaryFile(dir=root) as original:
                        vod_original(raw,original)
                        status=stream_clean(original,clean,"webm")
                elif not receive and kind in MEDIA and (spec.get("vod") is True or kind in MUSIC):
                    status=vod_build(raw,clean,kind,root)
                else:
                    status=stream_clean(raw,clean,kind)
                raw.close()
                future.set_result(status)
            except Exception:
                future.set_result({"error":True})
        threading.Thread(target=process,daemon=True).start()
        while True:
            cmd=request()["phase"]
            if cmd=="poll":
                reply(future.result() if future.done() else {"working":True})
                continue
            require(future.done() and "error" not in future.result())
            if cmd=="save" and receive:
                reply({"name":stream_save(clean,future.result()["kind"])})
                return
            require(cmd=="read" and not receive)
            block=clean.read(STREAM_BLOCK)
            require(block)
            reply(block)


# Для переписки используем короткие автономные файлы. Внешние ссылки, имя
# исходника и команды кодировщика не принимаются через интерфейс клиента.
MESSAGES = {"voice", "circle", "gif", "animated", "transcribe", "music-source", "music-cut"}
SPEECH = Path("/opt/altnet-speech-ru-v1")


def decoder_headroom():
    try:
        table = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        return int(table["MemTotal"].split()[0]) >= 3*1024**2 and int(table["MemAvailable"].split()[0]) >= 768*1024
    except (OSError, KeyError, ValueError, IndexError):
        return False


def message_job(kind, data):
    require(kind in MESSAGES and len(data) <= 10*MIB and LIMIT == 10*MIB)
    for name in ("main", "daily"):
        if not any((SCAN_DIR/(name+ext)).is_file() for ext in (".cvd", ".cld")):
            raise RuntimeError()
    cmd = isolate(False) + ["--setenv", "OPENBLAS_NUM_THREADS", "1",
                            "--setenv", "GLIBC_TUNABLES", "glibc.malloc.arena_max=2"]
    if kind == "transcribe":
        if not SPEECH.is_dir():
            raise RuntimeError()
        for item in (SPEECH, *SPEECH.rglob("*")):
            info = item.lstat()
            if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                raise RuntimeError()
        cmd += ["--ro-bind", str(SPEECH), "/speech"]
    cmd += ["/usr/bin/python3", "-IB", "/worker.py", "--worker", kind]
    # При нехватке памяти освобождаем базы на время декодирования. Слот
    # остаётся за операцией. verify заново поднимет сканер для результата.
    with clip_scanner() as (verify, _, release):
        verify(data)
        if kind == "transcribe" or not decoder_headroom():
            release()
        with os.fdopen(os.memfd_create("message"), "w+b") as result:
            job = subprocess.run(cmd, input=data, timeout=85, stdout=result,
                                 stderr=subprocess.DEVNULL, preexec_fn=limits)
            if job.returncode == 11:
                raise RuntimeError()
            require(job.returncode == 0)
            result.seek(0)
            output = bounded(result.read(LIMIT+1))
        if kind != "transcribe":
            verify(output)
        return output


def animation(kind, data):
    from PIL import Image, ImageOps
    require(data.startswith((b"GIF87a", b"GIF89a")) and len(data) <= 4*MIB)
    frames, times = [], []
    with Image.open(BytesIO(data), formats=["GIF"]) as source:
        require(max(source.size) <= 1024)
        edge = 192 if kind == "animated" else 360
        for n in range(121):
            try:
                source.seek(n)
            except EOFError:
                break
            require(n < 120 and max(source.size) <= 1024 and
                    (n+1)*source.width*source.height <= 32_000_000)
            times.append(max(40, min(2000, int(source.info.get("duration", 100)))))
            require(sum(times) <= 12000)
            frame = ImageOps.contain(source.convert("RGBA"), (min(source.width, edge), min(source.height, edge)))
            frame.info.clear()
            frames.append(frame)
    require(len(frames) >= 2)
    result = BytesIO()
    frames[0].save(result, format="GIF", save_all=True, append_images=frames[1:],
                   duration=times, loop=0, disposal=2, optimize=False)
    require(result.tell() <= (1 if kind == "animated" else 4)*MIB)
    return result.getvalue()


def recognize(pcm):
    # Минимальный интерфейс к установленной библиотеке. Автозагрузки моделей нет.
    import ctypes as c
    lib = c.CDLL("/speech/libvosk.so")
    ptr, text, num = c.c_void_p, c.c_char_p, c.c_int
    def function(name, result, *args):
        f = getattr(lib, "vosk_" + name)
        f.argtypes, f.restype = args, result
        return f
    function("set_log_level", None, num)(-1)
    model = function("model_new", ptr, text)(b"/speech/ru")
    if not model:
        raise RuntimeError()
    try:
        rec = function("recognizer_new", ptr, ptr, c.c_float)(model, 16000.)
        if not rec:
            raise RuntimeError()
        try:
            accept = function("recognizer_accept_waveform", num, ptr, text, num)
            result = function("recognizer_result", text, ptr)
            words = []
            for start in range(0, len(pcm), 8000):
                block = pcm[start:start+8000]
                code = accept(rec, block, len(block))
                require(code in (0, 1))
                if code:
                    words.append(json.loads(result(rec))["text"])
            words.append(json.loads(function("recognizer_final_result", text, ptr)(rec))["text"])
            return json.dumps({"text": " ".join(" ".join(words).split())[:5000]},
                              ensure_ascii=False).encode()
        finally:
            function("recognizer_free", None, ptr)(rec)
    finally:
        function("model_free", None, ptr)(model)


def music(kind, data):
    # Both jobs are local to the authenticated editor. Never accept a path or URL.
    src, dst = Path("/tmp/source"), Path("/tmp/result")
    src.write_bytes(data)
    common = ["-loglevel", "error", "-max_alloc", str(64*MIB), "-protocol_whitelist", "file"]
    if kind == "music-cut":
        require(24000 <= len(data) <= 60*48000 and len(data) % 2 == 0)
        args = ["-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(src)]
    else:
        if data.startswith(b"fLaC"):
            fmt, codecs = "flac", {"flac"}
        elif data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            fmt, codecs = "wav", {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le"}
        elif data.startswith(b"OggS"):
            fmt, codecs = "ogg", {"opus", "vorbis"}
        elif data.startswith(b"\x1aE\xdf\xa3"):
            fmt, codecs = "matroska", {"opus", "vorbis"}
        else:
            require(data.startswith(b"ID3") or (len(data) >= 2 and data[0] == 255 and data[1] & 224 == 224))
            fmt, codecs = "mp3", {"mp3"}
        args = ["-f", fmt, "-i", str(src)]
        probe = subprocess.run(["/usr/bin/ffprobe", *common, *args, "-show_entries",
                                "stream=codec_name,codec_type,channels,sample_rate:format=duration",
                                "-of", "json"], stdout=subprocess.PIPE, timeout=15, check=True)
        require(len(probe.stdout) < 32768)
        info = json.loads(probe.stdout)
        require(len(info["streams"]) == 1)
        stream = info["streams"][0]
        require(stream["codec_type"] == "audio" and stream["codec_name"] in codecs and
                0 < stream["channels"] <= 2 and 8000 <= int(stream["sample_rate"]) <= 192000)
        duration = info["format"].get("duration")
        if duration is not None:
            require(.5 <= float(duration) <= 600.1)
    subprocess.run(["/usr/bin/ffmpeg", *common, "-nostdin", "-xerror", "-threads", "1", *args,
                    "-t", "600" if kind == "music-source" else "60", "-vn", "-sn", "-dn",
                    "-map", "0:a:0", "-map_metadata", "-1", "-map_metadata:s:a", "-1",
                    "-map_chapters", "-1", "-ac", "1", "-ar", "48000", "-threads", "1",
                    "-c:a", "libopus", "-b:a", "80k", "-vbr", "off", "-f", "ogg", str(dst)],
                   check=True, timeout=65)
    require(0 < dst.stat().st_size <= LIMIT)
    return dst.read_bytes()


def recording(kind, data):
    if kind in ("music-source", "music-cut"):
        return music(kind, data)
    if kind in ("gif", "animated"):
        return animation(kind, data)
    circle = kind == "circle"
    webm = data.startswith(b"\x1aE\xdf\xa3")
    require(webm or (not circle and data.startswith(b"OggS")))
    # Явные контейнер, кодеки и единственный файловый объект в пустой /tmp.
    src = Path("/tmp/recording")
    src.write_bytes(data)
    args = ["-protocol_whitelist", "file", "-f", "matroska" if webm else "ogg", "-i", str(src)]
    common = ["-loglevel", "error", "-max_alloc", str(64*MIB)]
    result = subprocess.run(["/usr/bin/ffprobe", *common, *args, "-show_entries",
                             "stream=codec_name,codec_type,width,height,channels:format=duration",
                             "-of", "json"], stdout=subprocess.PIPE, timeout=15, check=True)
    require(len(result.stdout) < 32768)
    info = json.loads(result.stdout)
    streams = info["streams"]
    require(len(streams) == (2 if circle else 1))
    require(sum(s["codec_type"] == "audio" and s["codec_name"] == "opus" and
                0 < s["channels"] <= 2 for s in streams) == 1)
    if circle:
        require(webm and any(s["codec_type"] == "video" and s["codec_name"] == "vp8" and
                             0 < s["width"] <= 1920 and 0 < s["height"] <= 1920 for s in streams))
    duration = info.get("format", {}).get("duration")
    if duration is not None:
        require(0 < float(duration) <= 62)
    cmd = ["/usr/bin/ffmpeg", *common, "-nostdin", "-xerror", "-threads", "1", *args,
           "-t", "60", "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn",
           "-map", "0:a:0", "-ac", "1", "-threads", "2"]
    if kind == "transcribe":
        cmd += ["-vn", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "s16le"]
    else:
        cmd += ["-c:a", "libopus", "-b:a", "48k", "-ar", "48000"]
        if circle:
            cmd += ["-map", "0:v:0", "-vf", r"crop=min(iw\,ih):min(iw\,ih),scale=384:384,setsar=1,fps=24",
                    "-c:v", "libvpx", "-pix_fmt", "yuv420p", "-deadline", "realtime", "-cpu-used", "6",
                    "-b:v", "600k", "-g", "48", "-threads:v", "2", "-f", "webm"]
        else:
            cmd += ["-vn", "-f", "ogg"]
    target = Path("/tmp/output")
    subprocess.run([*cmd, str(target)], check=True, timeout=65)
    require(0 < target.stat().st_size <= LIMIT)
    output = target.read_bytes()
    if kind == "transcribe":
        require(320 <= len(output) <= 1920000)
        return recognize(output)
    return output


def capture(kind):
    # Собственный процесс видит один локальный звуковой сокет и при необходимости
    # одну камеру. URI, системный звук, пути и аргументы от панели не принимаются.
    require(kind in ("voice", "circle") and os.getuid() != 0)
    pulse = Path("/run/user") / str(os.getuid()) / "pulse/native"
    require(pulse.is_socket() and pulse.resolve() == pulse and pulse.stat().st_uid == os.getuid())
    box = isolate(False) + ["--ro-bind", str(pulse), "/tmp/pulse",
                            "--setenv", "PULSE_SERVER", "unix:/tmp/pulse"]
    def audio(*args):
        return subprocess.check_output(box + ["/usr/bin/pactl", *args], timeout=4,
                                       stderr=subprocess.DEVNULL).decode().strip()
    source = audio("get-default-source")
    require(re.fullmatch(r"[a-zA-Z0-9._-]{1,160}", source) and not source.endswith(".monitor"))
    sinks = json.loads(audio("-f", "json", "list", "sinks"))
    require(all(row.get("monitor_source") != source for row in sinks))
    cmd = ["/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "quiet", "-stdin",
           "-thread_queue_size", "64", "-f", "pulse", "-fragment_size", "1920", "-i", source]
    if kind == "circle":
        import runpy
        videos = runpy.run_path(str(Path(__file__).with_name("air_video.py")))
        device = videos["camera_args"]("")[-1]
        require(re.fullmatch(r"/dev/video[0-9]{1,4}", device) and Path(device).resolve() == Path(device))
        box += ["--dev-bind", device, device]
        cmd += ["-thread_queue_size", "8", "-f", "video4linux2", "-i", device,
                "-vf", r"crop=min(iw\,ih):min(iw\,ih),scale=384:384,setsar=1,fps=24",
                "-c:v", "libvpx", "-pix_fmt", "yuv420p", "-b:v", "700k", "-g", "48",
                "-deadline", "realtime", "-cpu-used", "6", "-threads:v", "2"]
    cmd += ["-map_metadata", "-1", "-ac", "1", "-ar", "48000", "-c:a", "libopus",
            "-b:a", "48k", "-t", "60", "-fs", "9500000",
            "-f", "webm" if kind == "circle" else "ogg", "pipe:1"]
    # exec сохраняет привязку к родителю. Запись завершается по 'q', при
    # закрытии сеанса или по лимиту. Никаких файлов записи в домашнем каталоге.
    limits()
    os.execv(box[0], box + cmd)


def main(args):
    global LIMIT
    if args and args[0]=="--transfer":
        LIMIT=TRANSFER_LIMIT
        args=args[1:]
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if len(args)==2 and args[0]=="--capture":
        return capture(args[1])
    if args==["--stream"]:
        return stream_worker()
    data = bounded(sys.stdin.buffer.read(LIMIT+1))
    if len(args) == 2 and args[0] == "--worker" and os.getcwd() == "/tmp" and __file__ == "/worker.py":
        result = recording(args[1], data) if args[1] in MESSAGES else sanitize(args[1], data, Budget())[1]
    else:
        require(len(args) == 1)
        result = message_job(args[0], data) if args[0] in MESSAGES else checked(args[0], data)
    sys.stdout.buffer.write(bounded(result))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Blocked, ValueError, UnicodeError, zipfile.BadZipFile, subprocess.CalledProcessError):
        sys.exit(10)
    except Exception:
        sys.exit(11)
