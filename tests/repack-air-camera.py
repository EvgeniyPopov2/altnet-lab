"""Create the exact Ubuntu QA package from a known base and the reviewed native media modules."""
import copy
import gzip
import hashlib
import io
from pathlib import Path
import sys
import tarfile


BASE="056837a2c41e803bf11b401a5d725d7fe94fd92ad9157149b324832a78172ed1"


def digest(path):
    with path.open("rb") as source:
        h=hashlib.sha256()
        for block in iter(lambda:source.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def build(base,target,modules):
    if digest(base)!=BASE:
        raise ValueError("Unexpected Ubuntu QA base")
    patches={"altnet-browser/Browser/altnet-linux/"+n:(modules/n).read_bytes()
             for n in ("air_video.py","contact_air.py","voice_transport.py","rnnoise/librnnoise.so")}
    with tarfile.open(base,"r|gz") as old,target.open("xb") as raw:
        with gzip.GzipFile(filename="",fileobj=raw,mode="wb",mtime=0,compresslevel=1) as compressed:
            with tarfile.open(fileobj=compressed,mode="w|",format=tarfile.PAX_FORMAT) as out:
                for entry in old:
                    item=copy.copy(entry)
                    source=old.extractfile(entry) if entry.isfile() else None
                    if item.name in patches:
                        assert item.isfile()
                        data=patches.pop(item.name)
                        item.size=len(data)
                        source=io.BytesIO(data)
                    out.addfile(item,source)
                for name in ("air_motion.py","air_tracks.py", "air_relay.py","air_live.py","air_capture.py"):
                    data=(modules/name).read_bytes()
                    item=tarfile.TarInfo("altnet-browser/Browser/altnet-linux/"+name)
                    item.mode,item.size=0o644,len(data)
                    out.addfile(item,io.BytesIO(data))
    if patches:
        raise ValueError("Incomplete Ubuntu QA base")
    return digest(target)


if __name__=="__main__":
    print(build(*(Path(arg) for arg in sys.argv[1:])))
