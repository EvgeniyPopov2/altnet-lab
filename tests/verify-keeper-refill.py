"""Две волны потерь в изолированных хранилищах Linux, без сетевых соединений.

Проверяем содержимое каждой восстановленной части. Второй ремонт читает
в том числе блоки, которые только что восстановил первый резерв.
"""
from pathlib import Path
import tempfile,hashlib,time,os,json,sys
installed=Path("/opt/altnet-browser/Browser/altnet-linux")
source=installed if sys.argv[1:]==["--installed"] else Path(__file__).resolve().parents[1]/"browser/tor-browser/linux"
sys.path.insert(0,str(source))
import attachment_store as a,keeper_service as k

def simulate(count,folder):
    # Размер каждой волны равен допустимому числу одновременных потерь.
    t=1 if count==3 else 2
    total=count+2*t
    names='0123456789'[:total]
    members=[x*64 for x in names]
    wire=8*k.MONTH+34
    pieces=[a.split_block(os.urandom(min(k.UNIT,wire-x)),count) for x in range(0,wire,k.UNIT)]
    header="H"*128
    width=len(pieces[0][0])
    hashes=[hashlib.sha256(header.encode()+b"".join(row[n] for row in pieces)).hexdigest() for n in range(count)]
    until=int(time.time())+600
    vaults=[]
    uid='d'*64
    for seat,x in enumerate(names):
        root=folder/(str(count)+'-'+x)
        root.mkdir(mode=0o700)
        host=x*64
        v=k.Vault(root,80,120)
        vaults.append(v)
        v.authorize(host,until,[dict(peer=y*64,tag=y*43,key=y*64,caller=host,inbound='e'*64,outbound='f'*64,routes=[['201::2','9'*64,17923]]) for y in names+'ab' if y!=x])
        v.admit('a'*43,dict(id=uid,target='b'*64,until=until,size=width*len(pieces),header=header,digest=hashes[seat%count],automatic=True,plan=dict(lane=seat,members=members,wire=wire,hashes=hashes)))
        if seat<count:
            for j in range(0,len(pieces),8):
                result=v.append(uid,j,b"".join(row[seat] for row in pieces[j:j+8]))
            assert result['ready']
    assert sum(v.counts()['queued'] for v in vaults)==t
    live={i:i for i in range(count)}
    for generation in range(2):
        missing=list(range(generation*t,(generation+1)*t))
        for lane in missing:del live[lane]
        # Блоки другой части, восстановленной в этой же волне, не нужны.
        sources=list(live)
        assert len(sources)==count-t
        for index,role in enumerate(missing):
            seat=count+generation*t+index
            v=vaults[seat]
            [job]=v.watches()
            assert k.missing_lane(job['plan'],sources)[0]==role
            v.promote(job,role)
            for j in range(0,len(pieces),8):
                req=dict(mode='share',id=uid,origin='a'*64,part=j,span=min(8,len(pieces)-j),batch=1)
                data=[vaults[live[n]].read(str(seat)*43,req) for n in sources]
                result=v.append(uid,j,k.restore(count,role,sources,data))
            assert result['ready'] and v.read('a'*43,dict(mode='proof',id=uid)).decode()==hashes[role]
            if generation==0:
                successor=vaults[seat+t]
                [next_job]=successor.watches()
                ack=v.read(str(seat+t)*43,dict(mode='refill',id=uid,origin='a'*64))
                successor.activate(next_job,successor.refill_source(next_job),ack)
                assert successor.counts()['replenished']==1
            live[role]=seat
        assert len(live)==count
    assert sum(v.counts()['covered'] for v in vaults)==2*t
    assert sum(v.counts()['waiting'] for v in vaults)==0
    for v in vaults:v.db.close()
    return dict(lanes=count,activations=t,verified=2*t,live=len(live),blocks=len(pieces))


if __name__=="__main__":
    if not __debug__:raise RuntimeError("Для проверки нужны включённые assert")
    assert Path(k.__file__).resolve().parent==Path(a.__file__).resolve().parent==source
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps([simulate(c,Path(tmp)) for c in (3,6)]))
    assert not Path(tmp).exists()
