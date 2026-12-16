"""Восстановление предельной публикации без сети, профиля или записи на диск."""
from pathlib import Path
import itertools
import subprocess
import sys
import time

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"browser/tor-browser/linux"),str(root/"scripts")]
from replica_car import encode_pair, unpack_pair, restore, verify, pair_size

header,car=subprocess.check_output(
    ["node","tests/showcase-media.mjs","--limit"],cwd=root/"ui/altnet-ui",timeout=120
).split(b"\n",1)
cid=header.decode("ascii")
verify(car,cid)
print("CAR",len(car),"pair",pair_size(len(car)))
pairs=[]
for index in range(3):
    encoded=encode_pair(car,cid,index)
    assert len(encoded)==pair_size(len(car))
    head,parts=unpack_pair(encoded,cid,index)
    pairs.append(parts)
for a,b in itertools.combinations(range(3),2):
    started=time.monotonic()
    assert restore(head,{**pairs[a],**pairs[b]},cid)==car
    print("verified",a,b,round(time.monotonic()-started,3),"s")
