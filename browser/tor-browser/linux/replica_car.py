"""Общая проверка архивов перед записью и чтением на Windows и Linux."""
import base64
import hashlib
from site_onion import MAX_CAR, site_cid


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
