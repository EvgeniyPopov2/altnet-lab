"""Эталон для двух стендов. Только синтетическая публикация, никаких адресов хранителей."""
import base64
import hashlib
from pathlib import Path
import sys


def sample(data,root):
    repo=Path(__file__).resolve().parents[1]
    old=sys.path[:]
    try:
        sys.path[:0]=[str(repo/"scripts"),str(repo/"browser/tor-browser/linux")]
        from replica_car import varint,verify,select_car
    finally:
        sys.path[:]=old
    verify(data,root)
    size,pos=varint(data,0)
    pos+=size
    ids=[]
    while pos<len(data) and len(ids)<32:
        size,pos=varint(data,pos)
        if size>=65536+36 and data[pos:pos+4]==b"\x01\x55\x12\x20":
            ids.append("b"+base64.b32encode(data[pos:pos+36]).decode().lower().rstrip("="))
        pos+=size
    assert 8<=len(ids)<=32
    car=select_car(data,root,ids)
    return ids,len(car),base64.urlsafe_b64encode(hashlib.sha256(car).digest()).decode("ascii").rstrip("=")
