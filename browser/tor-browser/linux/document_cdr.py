"""Local attachment quarantine. Only the isolated worker parses document formats."""
import hashlib
import json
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
        cmd += ["--ro-bind", str(SCAN_DIR), str(SCAN_DIR),
                "--ro-bind-try", "/etc/clamav/certs", "/etc/clamav/certs"]
    else:
        cmd += ["--ro-bind", str(Path(__file__).resolve()), "/worker.py"]
    return cmd


def scan(data):
    # An empty database, stale signatures, parser limits and scanner failures never approve a file.
    require_db = ("main", "daily")
    if not all(any((SCAN_DIR/(name+suffix)).is_file() for suffix in (".cvd", ".cld"))
               for name in require_db):
        raise RuntimeError()
    cmd = isolate(True)+["/usr/bin/clamscan", "--stdout", "--no-summary", "--official-db-only=yes",
                         "--fail-if-cvd-older-than=7", "--alert-exceeds-max=yes", "--alert-encrypted=yes",
                         "--max-filesize=65M", "--max-scansize=160M", "--max-files=2048",
                         "--max-recursion=8", "--max-scantime=30000", "-"]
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
    tail=b""
    while True:
        chunk=source.read(60*MIB)
        if not chunk:break
        scan(tail+chunk)
        tail=chunk[-65536:]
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


def stream_video(source,out,kind):
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import movie_encoder as media
    w,h,duration,_=media.inspect(source,kind)
    require(0<w<=4096 and 0<h<=4096 and w*h<=8847360 and 0<duration<=14400)
    source.seek(0)
    cmd=media.sandbox("ffmpeg")+["-nostdin","-y","-xerror","-threads","2"]+media.input_args(kind)+[
        "-map","0:v:0","-map","0:a:0?","-sn","-dn","-map_metadata","-1","-map_metadata:s","-1",
        "-map_chapters","-1","-c:v","libvpx-vp9","-deadline","realtime","-cpu-used","5","-threads","2",
        "-b:v","0","-crf","30","-pix_fmt","yuv420p","-fpsmax","60","-c:a","libopus","-b:a","128k",
        "-f","webm","/proc/self/fd/1"]
    import shutil
    cap=min(STREAM_LIMIT,shutil.disk_usage(Path.home()).free-128*MIB)
    require(cap>0)
    result=subprocess.run(cmd,stdin=source,stdout=out,stderr=subprocess.DEVNULL,timeout=7100,
                          preexec_fn=lambda:media.limits(cap))
    require(result.returncode==0)


def stream_clean(source,out,kind):
    import hashlib
    stream_scan(source)
    if kind=="txt":stream_text(source,out)
    else:stream_video(source,out,kind)
    out.flush()
    size=out.seek(0,2)
    require(0<size<=STREAM_LIMIT)
    stream_scan(out)
    out.seek(0)
    digest=hashlib.sha256()
    for block in iter(lambda:out.read(MIB),b""):digest.update(block)
    cid=digest.hexdigest()
    out.seek(0)
    return dict(size=size,kind="txt" if kind=="txt" else "webm",cid="cidv1-sha256-"+cid)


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
    require(kind in (("txt","webm") if receive else ("txt","webm","mp4")))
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


def main(args):
    global LIMIT
    if args and args[0]=="--transfer":
        LIMIT=TRANSFER_LIMIT
        args=args[1:]
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if args==["--stream"]:
        return stream_worker()
    data = bounded(sys.stdin.buffer.read(LIMIT+1))
    if len(args) == 2 and args[0] == "--worker" and os.getcwd() == "/tmp" and __file__ == "/worker.py":
        result = sanitize(args[1], data, Budget())[1]
    else:
        require(len(args) == 1)
        result = checked(args[0], data)
    sys.stdout.buffer.write(bounded(result))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Blocked, ValueError, UnicodeError, zipfile.BadZipFile, subprocess.CalledProcessError):
        sys.exit(10)
    except Exception:
        sys.exit(11)
