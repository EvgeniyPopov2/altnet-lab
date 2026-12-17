"""Общая проверка архивов перед записью и чтением на Windows и Linux."""
import base64
import hashlib
from site_onion import MAX_CAR, site_cid


class DirectDemand:
    """Два последних разных владельца за пять минут, только в памяти сеанса."""
    WINDOW = 300

    def __init__(self):
        self.cid = None
        self.recent = {}

    def reset(self):
        self.cid = None
        self.recent.clear()

    def completed(self, cid, owner, now):
        if owner is None:
            return
        if cid != self.cid:
            self.reset()
            self.cid = cid
        self.recent.pop(owner, None)
        self.recent[owner] = now
        if len(self.recent) > 2:
            del self.recent[next(iter(self.recent))]

    def remaining(self, cid, now):
        if cid != self.cid:
            return 0
        self.recent = {key:t for key,t in self.recent.items() if 0 <= now-t < self.WINDOW}
        return self.WINDOW - (now-min(self.recent.values())) if len(self.recent)==2 else 0

    def target(self, cid, now):
        return 3 if self.remaining(cid, now) else 2


class SendPressure:
    """Два медленных получателя. Один контакт не может сам вызвать замену."""
    WINDOW = 150
    SLOW_SECONDS = 8

    def __init__(self):
        self.recent = DirectDemand()
        self.recent.WINDOW = self.WINDOW

    def completed(self, owner, elapsed, now):
        if elapsed >= self.SLOW_SECONDS:
            self.recent.completed("send", owner, now)

    def active(self, now):
        return bool(self.recent.remaining("send", now))


def suggested_mib(free,reserve,used=0):
    """Только предложение для выключенной раздачи. Не меняет согласие или квоту."""
    available=free-max(reserve,2**31)
    return next((n for n in (5120,1024,512,128) if used<=n*2**20<=available+used),0)


def needs_relief(cfg, used, free, count):
    """Только явное согласие. Предельные значения остаются на устройстве."""
    return bool(cfg.get("balance") is True and cfg.get("automatic") is True and cfg["quota"] and
                (count >= 256 or used*10 >= cfg["quota"]*9 or
                 free-cfg["reserve"] <= min(16*2**20, cfg["quota"]//10)))


def varint(buf,pos):
    number=0
    for i in range(5):
        if pos>=len(buf):break
        byte=buf[pos];pos+=1
        number|=(byte&127)<<(7*i)
        if byte<128:
            if i and not byte:break
            return number,pos
    raise ValueError("Некорректная длина записи CAR")


def verify(data,cid):
    cid=site_cid(cid)
    root=base64.b32decode(cid[1:].upper()+"="*(-len(cid[1:])%8))
    header=b"\xa2\x65roots\x81\xd8\x2a\x58\x25\x00"+root+b"\x67version\x01"
    size,pos=varint(data,0)
    if not 0<len(data)<=MAX_CAR or size!=len(header) or data[pos:pos+size]!=header:
        raise ValueError("Корневой CID или заголовок CAR не совпал")
    pos+=size
    seen=set()
    while pos<len(data):
        size,pos=varint(data,pos)
        end=pos+size
        if size<34 or end>len(data) or len(seen)>=65536:raise ValueError("Повреждён блок CAR")
        if data[pos:pos+2]==b"\x12\x20":
            block=data[pos:pos+34]
        else:
            block=data[pos:pos+36]
            if len(block)!=36 or block[0]!=1 or block[1] not in (0x55,0x70,0x71) or block[2:4]!=b"\x12\x20":
                raise ValueError("Неподдерживаемая версия CID")
        if size<len(block) or block in seen or hashlib.sha256(memoryview(data)[pos+len(block):end]).digest()!=block[-32:]:
            raise ValueError("Содержимое блока не соответствует CID")
        seen.add(block)
        pos=end
    if root not in seen:raise ValueError("Корневой блок отсутствует")

def selection(value):
    """Только CID сырых блоков. Клиент не может передать путь или смещение."""
    if value == "start":
        return value
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise ValueError()
    keys = set()
    for item in value:
        if not isinstance(item, str) or len(item) != 59 or item[0] != "b":
            raise ValueError()
        try:
            cid = base64.b32decode(item[1:].upper() + "======")
        except (ValueError, TypeError):
            raise ValueError() from None
        if (len(cid) != 36 or cid[:4] != b"\x01\x55\x12\x20" or cid in keys or
                base64.b32encode(cid).rstrip(b"=").lower() != item[1:].encode("ascii")):
            raise ValueError()
        keys.add(cid)
    return keys


def slice_limit(count):
    """Манифест до 512 КиБ и не более count блоков по 256 КиБ с обрамлением CAR."""
    if type(count) is not int or not 1<=count<=64:raise ValueError()
    return 524544+count*262208


def checked_slice(data,root,ids):
    """От каждого хранителя принимаем ровно заказанный набор, без дублей и лишних блоков."""
    if len(data)>slice_limit(len(ids)):raise ValueError()
    wanted=selection(ids)
    if not isinstance(wanted,set):raise ValueError()
    verify(data,root)
    length,pos=varint(data,0)
    length,pos=varint(data,pos+length)
    end=pos+length
    header=data[:end]
    if (length>524288+36 or data[pos:pos+36]!=base64.b32decode(root[1:].upper()+"======")
            or not header.endswith(b"\x67version\x02")):raise ValueError()
    pieces={}
    while end<len(data):
        start=end
        size,pos=varint(data,start)
        end=pos+size
        key=data[pos:pos+36]
        if not 36<size<=262144+36 or key not in wanted:raise ValueError()
        pieces["b"+base64.b32encode(key).decode("ascii").lower().rstrip("=")]=data[start:end]
    if len(pieces)!=len(wanted):raise ValueError()
    return header,pieces


def combine_selected(header,pieces,root,ids):
    if not header or set(pieces)!=set(ids) or len(pieces)!=len(ids):raise ValueError()
    merged=b"".join([header,*(pieces[key] for key in ids)])
    if len(merged)>slice_limit(len(ids)):raise ValueError()
    verify(merged,root)
    return merged


def select_car(data, root, value):
    """Подмножество одного уже разрешённого CAR. Манифест всегда идёт целиком."""
    wanted = selection(value)
    verify(data, root)
    root_key = base64.b32decode(root[1:].upper() + "======")
    size, pos = varint(data, 0)
    pos += size
    header = data[:pos]
    manifest = None
    raw = []
    while pos < len(data):
        start = pos
        size, pos = varint(data, pos)
        end = pos + size
        key = data[pos:pos+36]
        if key == root_key:
            manifest = data[start:end]
        elif key[:4] == b"\x01\x55\x12\x20":
            if wanted == "start":
                if not raw:
                    raw.append(memoryview(data)[start:end])
            elif key in wanted:
                raw.append(memoryview(data)[start:end])
        pos = end
    # Канонический DAG-CBOR AltNet v2 заканчивается полем version.
    # Это только выбор режима передачи. Получатель проверяет всю схему и хеши.
    if not manifest or root_key[1] != 0x71 or not manifest.endswith(b"\x67version\x02"):
        return data
    if len(raw) != (1 if wanted == "start" else len(wanted)):
        raise ValueError("Отсутствует блок публикации")
    return b"".join([header, manifest, *raw])


# Систематический код (6,4) над GF(256), полином x^8+x^4+x^3+x^2+1.
# Строки P и Q независимы для любой пары потерянных исходных полос.
_ROWS = ((1,0,0,0), (0,1,0,0), (0,0,1,0), (0,0,0,1), (1,1,1,1), (1,2,4,8))
GROUPS = (0,1,2)
HEADER = 4+32+32


def _mul(a,b):
    v=0
    while b:
        if b&1:v^=a
        a=(a<<1) ^ (0x11d if a&128 else 0)
        b>>=1
    return v


def _combine(row,blocks):
    # translate и сложение целых работают в нативном коде. Нет цикла Python по байтам.
    v=0
    for coefficient,data in zip(row,blocks):
        if coefficient:
            if coefficient!=1:
                data=bytes(data).translate(bytes(_mul(coefficient,x) for x in range(256)))
            v^=int.from_bytes(data,"little")
    return v.to_bytes(len(blocks[0]),"little")


def pair_size(size):
    if type(size) is not int or not 0<size<=MAX_CAR:raise ValueError()
    return HEADER+2*((size+3)//4)


def part_name(cid,group=None):
    if group is not None and (type(group) is not int or group not in GROUPS):raise ValueError()
    return site_cid(cid)+(".car" if group is None else ".p"+str(group))


def stored_item(name,size):
    stem,_,ext=name.rpartition(".")
    if ext=="car":
        return dict(cid=site_cid(stem),bytes=size)
    if ext in ("p0","p1","p2"):
        if not HEADER<size<=pair_size(MAX_CAR) or (size-HEADER)%2:raise ValueError()
        return dict(cid=site_cid(stem),bytes=size,group=int(ext[1]))


def _checksum(cid,group,head,payload):
    h=hashlib.sha256(b"altnet-pair-v1\0"+part_name(cid,group).encode("ascii")+head)
    h.update(payload)
    return h.digest()


def encode_pair(data,cid,group):
    part_name(cid,group)
    width=(pair_size(len(data))-HEADER)//2
    padded=data.ljust(4*width,b"\0")
    if group==2:
        blocks=[padded[i:i+width] for i in range(0,len(padded),width)]
        payload=b"".join(_combine(row,blocks) for row in _ROWS[4:])
    elif group in (0,1):
        payload=padded[group*2*width:(group+1)*2*width]
    else:raise ValueError()
    head=len(data).to_bytes(4,"big")+hashlib.sha256(data).digest()
    return head+_checksum(cid,group,head,payload)+payload


def unpack_pair(data,cid,group):
    head=data[:36]
    size=int.from_bytes(head[:4],"big")
    payload=memoryview(data)[HEADER:]
    if (group is None or len(data)!=pair_size(size) or
            data[36:HEADER]!=_checksum(cid,group,head,payload)):raise ValueError()
    half=len(payload)//2
    return head,{2*group:payload[:half],2*group+1:payload[half:]}


def for_storage(data,cid,group,automatic,packed=None,repair=False):
    """Только служебная запись из транспорта может содержать подписанную пару."""
    part_name(cid,group)
    if type(repair) is not bool or (group is not None and not automatic):raise ValueError()
    if repair and (group is None or packed is not None):raise ValueError()
    if packed is None:
        verify(data,cid)
        return encode_pair(data,cid,group) if group is not None else data
    # Подпись проверена на парном канале. Привязываем запись к точным байтам
    # ответа, повторно проверяем заголовок и хеш перед атомарной заменой.
    if group is None or hashlib.sha256(data).hexdigest()!=packed:raise ValueError()
    unpack_pair(data,cid,group)
    return data


def restore(head,parts,cid):
    size=int.from_bytes(head[:4],"big")
    width=(pair_size(size)-HEADER)//2
    if len(head)!=36 or len(parts)!=4 or any(type(i) is not int or not 0<=i<6 or
            len(part)!=width for i,part in parts.items()):raise ValueError()
    # Обращаем только матрицу 4x4. Целые исходные полосы не пересчитываем.
    matrix=[list(_ROWS[k]+_ROWS[i]) for i,k in enumerate(parts)]
    for i in range(4):
        pivot=next(j for j in range(i,4) if matrix[j][i])
        matrix[i],matrix[pivot]=matrix[pivot],matrix[i]
        inv=next(k for k in range(1,256) if _mul(matrix[i][i],k)==1)
        matrix[i]=[_mul(x,inv) for x in matrix[i]]
        for j in range(4):
            if j!=i and matrix[j][i]:
                factor=matrix[j][i]
                matrix[j]=[x^_mul(factor,y) for x,y in zip(matrix[j],matrix[i])]
    blocks=list(parts.values())
    data=b"".join(parts[i] if i in parts else _combine(matrix[i][4:],blocks) for i in range(4))
    if any(data[size:]):raise ValueError()
    data=data[:size]
    if hashlib.sha256(data).digest()!=head[4:]:raise ValueError()
    verify(data,cid)
    return data
