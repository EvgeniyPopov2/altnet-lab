"""Convert only the pinned U2NETP release. Usage: python pack-subject-model.py u2netp.onnx subject.bin."""
import json,sys
from pathlib import Path
from collections import defaultdict,Counter
import hashlib,struct
def decode(blob):
    i=0
    def varint():
        nonlocal i
        value=0
        for shift in range(0,70,7):
            b=blob[i];i+=1
            value|=(b&127)<<shift
            if b<128:return value
        raise ValueError()
    v=defaultdict(list)
    while i<len(blob):
        index,kind=divmod(varint(),8)
        if kind==0:b=varint()
        else:
            size=varint() if kind==2 else {5:4,1:8}[kind]
            b=blob[i:i+size];i+=size
        v[index].append(b)
    return v
raw=Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(raw).hexdigest()=="309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"
graph=decode(decode(raw)[7][0])
weights={v[8][0]:v for v in map(decode,graph[5])}
nodes=list(map(decode,graph[1]))

# Resolve all shape-only expressions offline, fuse ReLU into the preceding convolution.
table={b'input.1':0}
steps=[]
stream=bytearray()
for j,n in enumerate(nodes):
    kind=n[4][0]
    dest=n[2][0]
    a=n[1]
    if kind==b'Relu':
        table[dest]=table[a[0]]
        continue
    if kind==b'Conv':
        k,b=weights[a[1]],weights[a[2]]
        out,inc,width,height=k[1]
        dilation=next(v[8][0] for v in map(decode,n[5]) if v[1]==[b'dilations'])
        assert width==height and width in (1,3) and inc>0 and b[1]==[out]
        args=['conv',table[a[0]],out,width,dilation,int(nodes[j+1][4][0]==b'Relu')]
        for v in [k,b]:
            assert v[2]==[1]
            # Half precision for the on-disk representation only.
            raw=v[9][0]
            count=len(raw)//4
            stream.extend(struct.pack('<%de'%count,*struct.unpack('<%df'%count,raw)))
    elif kind==b'Resize':
        sizes=[s[1][0] for s in nodes[j-18:j] if s[4][0]==b'Shape']
        assert len(sizes)==3 and sizes[0]==sizes[1] and sizes[2]==a[0]
        args=['up',table[a[0]],table[sizes[0]]]
    elif kind==b'MaxPool':args=['pool',table[a[0]]]
    elif kind in (b'Add',b'Concat') and a[0] in table:
        args=['add' if kind==b'Add' else 'cat',*[table[x] for x in a]]
    elif kind==b'Sigmoid':break
    else:continue
    steps.append(args)
    table[dest]=len(steps)
assert table[n[1][0]]==len(steps)
header=json.dumps(steps,separators=(',',':')).encode('ascii')
data=struct.pack('<I',len(header))+header+stream
Path(sys.argv[2]).write_bytes(data)
print(len(data),hashlib.sha256(data).hexdigest())
