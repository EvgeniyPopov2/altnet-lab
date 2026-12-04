"""Одна ограниченная квитанция и один fd архива; далее только проверенные bytes."""
import argparse,gzip,hashlib,io,json,os,re,stat,tarfile
from pathlib import Path,PurePosixPath
sha=lambda raw:hashlib.sha256(raw).hexdigest()


def bounded_file(path,limit):
    path=Path(path);before=path.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0<=before.st_size<=limit:
        raise ValueError('regular bounded file required')
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_CLOEXEC',0))
    with os.fdopen(fd,'rb') as stream:
        opened=os.fstat(stream.fileno());after_open=path.lstat()
        # Windows lstat exposes creation time as ctime while fstat may expose
        # modification time. Compare ctime only between the two fd snapshots.
        identity=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
        if not stat.S_ISREG(opened.st_mode) or not stat.S_ISREG(after_open.st_mode) or identity(before)!=identity(opened) or identity(after_open)!=identity(opened):
            raise ValueError('input changed while opening')
        raw=stream.read(limit+1);after=os.fstat(stream.fileno())
        if len(raw)!=opened.st_size or identity(after)!=identity(opened) or after.st_ctime_ns!=opened.st_ctime_ns:raise ValueError('input changed while reading')
    return raw


def unique(pairs):
    out={}
    for key,value in pairs:
        if key in out:raise ValueError('duplicate JSON key')
        out[key]=value
    return out


def load(raw):return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda value:(_ for _ in ()).throw(ValueError('nonfinite JSON')))


def verified_payload(folder):
    folder=Path(folder)
    receipt=load(bounded_file(folder/'build-receipt.json',128*1024))
    if receipt.get('schema')!='altnet-strong-addon-build-v1':raise ValueError('receipt schema')
    name=receipt.get('archive')
    if not isinstance(name,str) or not name or PurePosixPath(name).name!=name or name in ('.','..') or '\\' in name or ':' in name:raise ValueError('archive path')
    size=receipt.get('archiveBytes')
    if type(size)is not int or not 0<size<=64*1024*1024:raise ValueError('archive quota')
    raw=bounded_file(folder/name,64*1024*1024)
    if len(raw)!=size or sha(raw)!=receipt['archiveSha256']:raise ValueError('archive digest')
    total=0
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        while True:
            block=stream.read(1024*1024)
            if not block:break
            total+=len(block)
            if total>176*1024*1024:raise ValueError('expanded quota')
    payload={};all_names=set();file_bytes=0
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:
        for item in archive:
            p=PurePosixPath(item.name)
            if p.is_absolute() or '..' in p.parts or '\\' in item.name or ':' in item.name or str(p)!=item.name or item.name in all_names or item.uid!=0 or item.gid!=0 or item.mtime!=0:raise ValueError('member')
            all_names.add(item.name)
            if len(all_names)>4500:raise ValueError('member quota')
            if item.isdir() and item.mode==0o755:continue
            if not item.isfile() or item.mode!=0o644:raise ValueError('member type')
            file_bytes+=item.size
            if len(payload)>=4000 or file_bytes>160*1024*1024:raise ValueError('payload quota')
            payload[item.name]=archive.extractfile(item).read()
    manifest_raw=payload['air-strong-test/manifest.json']
    if len(manifest_raw)>2*1024*1024:raise ValueError('manifest quota')
    for name,key in (('air-strong-test/manifest.json','manifestSha256'),('air_strong_loader.py','loaderSha256'),('voice_transport.py','voiceSha256')):
        if sha(payload[name])!=receipt[key]:raise ValueError('binding')
    manifest=load(manifest_raw);inventory=manifest['files']
    expected={'air-strong-test/'+name:row for name,row in inventory.items()}
    core={'air-strong-test/manifest.json','air_strong_loader.py','voice_transport.py'}
    if set(expected)|core!=set(payload) or set(expected)&core:raise ValueError('inventory')
    for name,row in expected.items():
        if type(row.get('bytes'))is not int or not re.fullmatch('[a-f0-9]{64}',row.get('sha256','')) or len(payload[name])!=row['bytes'] or sha(payload[name])!=row['sha256']:raise ValueError('content')
    if len(payload)!=receipt['fileCount'] or file_bytes!=receipt['expandedBytes']:raise ValueError('totals')
    actual={name:dict(bytes=len(data),sha256=sha(data)) for name,data in sorted(payload.items())}
    inventory_sha=sha((json.dumps(actual,sort_keys=True,indent=2,ensure_ascii=True,allow_nan=False)+'\n').encode())
    if receipt.get('payloadInventorySha256')!=inventory_sha:raise ValueError('complete inventory')
    audit=load(payload['air-strong-test/licenses/inventory.json'])
    if len(audit['wheels'])!=9 or not payload['air-strong-test/licenses/Apache-2.0.txt']:raise ValueError('licenses')
    for wheel in audit['wheels']:
        if any('air-strong-test/runtime/'+name not in payload for name in wheel['licenseFiles']):raise ValueError('missing license')
    report=dict(verified=True,archiveSha256=receipt['archiveSha256'],files=len(payload),expandedBytes=file_bytes,
        allWheelRecordsPreviouslyVerified=receipt['allWheelRecordsVerified'],nativeReady=manifest['nativeReady'],
        productAccepted=manifest['productAccepted'],runtimeExecuted=False,receiptReadOnce=True,archiveReadOnce=True)
    return report,receipt,payload


def verify(folder):return verified_payload(folder)[0]


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('folder',type=Path)
    print(json.dumps(verify(parser.parse_args().folder),indent=2))
