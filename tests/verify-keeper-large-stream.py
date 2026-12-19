"""Локальная проверка 4 из 6 в памяти. Не проверяет Tor, учёт трафика и службы ОС."""
from contextlib import contextmanager
from itertools import combinations
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time

# В закрытом временном каталоге нужны проверенный Node.js и codec.cjs из
# verify-attachment-six.prepare. Профили клиента и секреты службы не читаются.
lanes=range(6)
part=192*1024
unit=part+16


def frame(config):
    data=json.dumps(config).encode()
    return len(data).to_bytes(4,"big")+data


def identity():
    return json.loads(subprocess.check_output(["./node","codec.cjs"],
                      input=frame(dict(action="identity")),timeout=30))


@contextmanager
def codec(action,size,me,peer,**cfg):
    with subprocess.Popen(["./node","codec.cjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p:
        try:
            p.stdin.write(frame(dict(cfg,action=action,size=size,secret=me["secret"],
                                     me=me["endpoint"],peer=peer["endpoint"])))
            p.stdin.flush()
            yield p
            assert p.wait(timeout=30)==0 and not p.stdout.read(1)
        finally:
            if p.poll() is None:p.kill()


def check(split,restore,size,lost):
    before=time.monotonic()
    send,receive=identity(),identity()
    live=[j for j in lanes if j not in lost]
    # Получатель обязан использовать обе замены. Исходные байты этих двух
    # ролей доступны только проверке равенства, их нет во входе restore.
    selected=sorted([*lost,*live[:2]])
    total=1+(size-1)//part
    with codec("send",size,send,receive) as writer:
        info=json.loads(writer.stdout.readline())
        with codec("receive",size,receive,send,ids=selected,lanes=6,**info) as reader:
            for pos in range(0,total,8):
                span=min(8,total-pos)
                length=min(span*part,size-pos*part)+span*16
                raw=writer.stdout.read(length)
                assert len(raw)==length
                groups=[split(raw[j:j+unit],6) for j in range(0,length,unit)]
                assert len(groups)==span
                rows=[b"".join(group[k] for group in groups) for k in lanes]
                good=[rows[k] for k in live]
                rebuilt={k:restore(6,k,live,good) for k in lost}
                assert all(rebuilt[k]==rows[k] for k in lost)
                for k in selected:
                    reader.stdin.write(rebuilt[k] if k in rebuilt else rows[k])
                reader.stdin.flush()
                assert reader.stdout.read(length)==raw
            # Кодек выдаёт OK лишь после проверки заголовка, каждого тега GCM
            # и SHA-256 всего расшифрованного файла.
            assert reader.stdout.read(2)==b"OK"
    return dict(bytes=size,blocks=total,lost=lost,verified=True,seconds=round(time.monotonic()-before,2))


def main(slot):
    root=Path.cwd()
    assert root.parent==Path("/dev/shm") and root.name.startswith("altnet-vfy.")
    assert root.stat().st_uid==os.getuid()!=0 and not root.stat().st_mode&0o077
    app=Path("/opt/altnet-browser/Browser/altnet-linux")
    store=runpy.run_path(str(app/"attachment_store.py"))
    keeper=runpy.run_path("/usr/local/lib/altnet-keeper/keeper_service.py")
    assert unit==keeper["UNIT"]==store["CHUNK"]
    def verify(size,lost):
        return check(store["split_block"],keeper["restore"],size,lost)
    results=[verify(32*1024**2+1,pair) for pair in combinations(lanes,2)]
    # Один и два ГиБ с неполным хвостом, три ГиБ ровно на границе формата.
    size=slot*1024**3+int(slot<3)
    results.append(verify(size,[(4,5),(0,5),(1,2)][slot-1]))
    print(json.dumps(results))


if __name__=="__main__":
    if not __debug__ or len(sys.argv)!=2 or sys.argv[1] not in ("1","2","3"):
        raise SystemExit("Нужен номер набора данных от 1 до 3 и включённые проверки")
    main(int(sys.argv[1]))
