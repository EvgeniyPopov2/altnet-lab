"""Одноразовые клиенты на трёх ВМ. SSH используется только для запуска и действий тестировщика."""
from pathlib import Path
import hashlib,json,runpy,subprocess,sys,time

root=Path(__file__).resolve().parents[1]
tools=runpy.run_path(str(root/'tests/verify-policy-panel-node2.py'))
qa=tools['qa']
nodes=('node1','node2','node3')
def build(dist,*,installed=False):
    if installed:
        files={name:(root/'tests'/name).read_bytes() for name in
               ('ubuntu-workspace.py','ubuntu-password-driver.py','tor-native-ui.py')}
    else:
        files=tools['build'](dist)
        add_runtime(files)
    files['ubuntu-mailbox-guest.py']=(root/'tests/ubuntu-mailbox-guest.py').read_bytes()
    files['mailbox-fixture.js']=fixture('mailbox')
    return files

def add_runtime(files):
    for name in ('reputation_mailbox','network_store','replica_car','mailbox_bridge','bridge_runtime','anonymous_personal_onion','anonymous_tor_credentials',
                 'anonymous_tor_session','anonymous_reputation_transport'):
        files[name+'.py']=(root/'browser/tor-browser/linux'/(name+'.py')).read_bytes()
    for name in ('bridge_tor','site_onion','bridge_route','bridge_manager','bridge_power','bridge_sources',
                 'bridge_exchange','tor-bridge-catalog'):
        files[name+'.py']=(root/'scripts'/(name+'.py')).read_bytes()
def fixture(name):
    assert name in ('mailbox','device-tor')
    return subprocess.check_output(['node','-e',"""
        const bundle=require('esbuild').buildSync({entryPoints:['../../tests/'+process.argv[1]+'-fixture.mjs'],
          bundle:true,format:'iife',globalName:'MailFixture',platform:'browser',target:'firefox128',
          nodePaths:[process.cwd()+'/node_modules'],loader:{'.gif':'dataurl'},write:false});
        process.stdout.write(bundle.outputFiles[0].contents);
    """,name],cwd=root/'ui/altnet-ui')

def devices(files):
    files['mailbox-tools.py']=files.pop('ubuntu-mailbox-guest.py')
    del files['mailbox-fixture.js']
    files['ubuntu-mailbox-guest.py']=(root/'tests/ubuntu-device-tor-guest.py').read_bytes()
    files['device-fixture.js']=fixture('device-tor')

def main(installed=None,nodes=nodes):
    shards="--attachment-stripes" in sys.argv[3:]
    if shards:
        sys.argv.remove("--attachment-stripes")
        assert "--auto-custody" in sys.argv[3:]
    multiple="--auto-custody" in sys.argv[3:]
    if multiple:
        sys.argv.remove("--auto-custody")
        assert "--offline-files" in sys.argv and "--movie" not in sys.argv
        nodes+=("reader","third") if shards else ("reader",)
    offline_files="--offline-files" in sys.argv[3:]
    if offline_files:
        sys.argv.remove("--offline-files")
        assert installed and "--auto" in sys.argv[3:]
    communities="--communities" in sys.argv[3:]
    channels="--channels" in sys.argv[3:]
    group="--group" in sys.argv[3:]
    keepers="--keepers" in sys.argv[3:]
    if keepers:
        assert group
        sys.argv.remove("--keepers")
    if group:
        assert channels
        sys.argv.remove("--group")
    if channels:
        assert communities
        sys.argv.remove("--channels")
    if communities:
        assert "--video-hub" in sys.argv[3:]
        sys.argv.remove("--communities")
    video_hub="--video-hub" in sys.argv[3:]
    if video_hub:
        assert installed and set(sys.argv[3:])=={"--auto","--movie","--video-hub"}
        sys.argv.remove("--video-hub")
    showcase=None
    attachments="--attachments" in sys.argv[3:]
    if attachments:
        assert installed and set(sys.argv[3:])=={"--auto","--attachments"}
        sys.argv.remove("--attachments")
    studio_only="--studio-only" in sys.argv[3:]
    documents="--documents" in sys.argv[3:]
    if documents:
        assert studio_only
        sys.argv.remove("--documents")
    if studio_only:
        assert installed and set(sys.argv[3:])=={"--auto","--studio-only"}
        sys.argv.remove("--studio-only")
    preview_cache="--preview-cache" in sys.argv[3:]
    if preview_cache:sys.argv.remove("--preview-cache")
    returned="--return-holder" in sys.argv[3:]
    if returned:
        assert installed and "--cold-reader" in sys.argv[3:] and "--stream-hd" in sys.argv[3:]
        sys.argv.remove("--return-holder")
    hd="--stream-hd" in sys.argv[3:]
    if hd:
        assert installed and set(sys.argv[3:])-{"--cold-reader"}=={"--stream-hd","--movie","--auto","--mirror","--encode"}
        sys.argv.remove("--stream-hd")
    movie="--movie" in sys.argv[3:]
    mirror="--mirror" in sys.argv[3:]
    resume_movie="--resume-mirror" in sys.argv[3:]
    mouse="--resume-mouse" in sys.argv[3:]
    if mouse:
        assert resume_movie
        sys.argv.remove("--resume-mouse")
    if resume_movie:
        assert mirror and movie and "--encode" in sys.argv[3:]
        sys.argv.remove("--resume-mirror")
    cold="--cold-reader" in sys.argv[3:]
    if cold:
        assert mirror and movie and "--encode" in sys.argv[3:]
        sys.argv.remove("--cold-reader")
    encode="--encode" in sys.argv[3:]
    if encode:
        assert mirror and movie
        sys.argv.remove("--encode")
    if mirror:
        assert movie
        sys.argv.remove("--mirror")
    if movie:
        assert installed and set(sys.argv[3:])=={"--movie","--auto"}
        sys.argv.remove("--movie")
        clips=json.loads(subprocess.check_output(["node","tests/movie-fixture.mjs"]+(["--encode","--stream-hd" if hd else "--hd"] if encode else ["--vp9"] if video_hub else []),cwd=root/"ui/altnet-ui",timeout=60))
        if not encode:
            import base64
            clean_root=subprocess.check_output(["node","tests/movie-clean-root.mjs"],input=json.dumps(clips).encode(),
                cwd=root/"ui/altnet-ui",timeout=60).decode()
            # Другое значение тега той же длины не меняет ни кадры, ни звук.
            alternates=[base64.b64encode(base64.b64decode(s).replace(b"source-only-metadata",b"second-only-metadata")).decode() for s in clips]
            assert all(a!=b for a,b in zip(clips,alternates))
        assert len(clips)==(1 if encode else 2) and all(0<len(c)<3500000 for c in clips)
    rate='--keeper-rate' in sys.argv[3:]
    timing='--receipt-time' in sys.argv[3:]
    if timing:
        assert rate
        sys.argv.remove('--receipt-time')
    playback='--playback-cut' in sys.argv[3:]
    if playback:
        assert set(sys.argv[3:])=={'--race-keepers','--stream-video','--auto','--distributed','--keeper-album','--playback-cut'}
        sys.argv.remove('--playback-cut')
    spare='--spare' in sys.argv[3:]
    if spare:
        assert '--interrupt' in sys.argv
        sys.argv.remove('--spare')
    interrupt='--interrupt' in sys.argv[3:]
    if interrupt:
        assert not rate and '--adaptive' not in sys.argv
        assert '--keeper-album' in sys.argv[3:] and '--race-keepers' in sys.argv[3:]
        sys.argv.remove('--interrupt')
    adaptive='--adaptive' in sys.argv[3:]
    if adaptive:
        assert '--race-keepers' in sys.argv[3:]
        sys.argv.remove('--adaptive')
    album='--keeper-album' in sys.argv[3:]
    if album:
        assert rate or adaptive or interrupt or playback
        sys.argv.remove('--keeper-album')
    if rate:
        assert '--race-keepers' in sys.argv[3:]
        sys.argv.remove('--keeper-rate')
    race='--race-keepers' in sys.argv[3:]
    if race:
        assert installed and set(sys.argv[3:])=={'--race-keepers','--stream-video','--auto','--distributed'}
        sys.argv.remove('--race-keepers')
    streaming='--stream-video' in sys.argv[3:]
    if streaming:
        assert race or ('--neighbors-media' in sys.argv[3:] and '--neighbors-failover' not in sys.argv[3:])
        sys.argv.remove('--stream-video')
    repeat_cold='--repeat-cold' in sys.argv[3:]
    if repeat_cold:
        assert streaming and installed
        sys.argv.remove('--repeat-cold')
    demand='--demand-media' in sys.argv[3:]
    if demand:
        assert set(sys.argv[3:])=={'--demand-media','--auto','--distributed'} and installed
        sys.argv.remove('--demand-media')
    failover='--neighbors-failover' in sys.argv[3:]
    if failover:
        assert '--neighbors-media' in sys.argv[3:]
        sys.argv.remove('--neighbors-failover')
    neighbors='--neighbors-media' in sys.argv[3:]
    media='--striped-media' in sys.argv[3:] or neighbors or demand or race
    if media:
        assert '--showcase-car' not in sys.argv[3:] and (neighbors or demand or race or '--striped' in sys.argv[3:])
        if neighbors:assert set(sys.argv[3:])=={'--neighbors-media','--auto','--distributed'}
        if not (demand or race):sys.argv.remove('--neighbors-media' if neighbors else '--striped-media')
        header,showcase=subprocess.check_output(['node','tests/showcase-media.mjs']+(['--continuity'] if playback else [])+(['--stream','--album'] if album else ['--album'] if failover else ['--stream'] if streaming else []),
                                                cwd=root/'ui/altnet-ui',
                                                timeout=50).split(b'\n',1)
        assert len(header)==59 and ((8*1024**2<len(showcase)<24*1024**2) if failover or album else (1024**2<len(showcase)<3*1024**2))
    if '--showcase-car' in sys.argv[3:]:
        i=sys.argv.index('--showcase-car')
        showcase=Path(sys.argv[i+1]).read_bytes()
        del sys.argv[i:i+2]
        assert hashlib.sha256(showcase).hexdigest()=='bfe7ef3ba66e772c74e2eee27c5c6716176bc1d841b739bddeecbb719f682ab3'
    assert set(sys.argv[3:]) <= {'--auto','--remove','--bridges','--offline-replica','--distributed','--survivor-node2','--replace-custodian','--repair-offline','--balance','--striped','--heal'}
    offline='--offline-replica' in sys.argv[3:]
    distributed='--distributed' in sys.argv[3:]
    repair='--repair-offline' in sys.argv[3:]
    balance='--balance' in sys.argv[3:]
    if balance:assert not repair and '--replace-custodian' not in sys.argv[3:]
    striped='--striped' in sys.argv[3:]
    replace='--replace-custodian' in sys.argv[3:] or repair or (balance and not striped)
    heal='--heal' in sys.argv[3:]
    if balance:assert not heal
    if heal:assert striped
    if striped:assert distributed and not replace and '--survivor-node2' not in sys.argv[3:]
    if repair:assert '--replace-custodian' not in sys.argv[3:]
    if replace:assert distributed and '--survivor-node2' not in sys.argv[3:]
    if '--survivor-node2' in sys.argv[3:]:assert distributed
    survivor='node2' if '--survivor-node2' in sys.argv[3:] else 'node3'
    if distributed:
        assert showcase and not offline and '--auto' in sys.argv[3:]
        nodes+=('reader','third') if striped or failover or demand or spare else ('reader',)
    if offline:assert showcase and '--auto' in sys.argv[3:]
    auto='--auto' in sys.argv[3:]
    bridges='--bridges' in sys.argv[3:]
    remove='--remove' in sys.argv[3:]
    dist=Path(sys.argv[1]).resolve(strict=True)
    output=Path(sys.argv[2])
    assert dist.parent==qa['QA'].resolve() and output.parent.resolve()==dist.parent and not output.exists()
    files=build(dist,installed=installed is not None)
    result={'testOnly':True,'userProfile':False,'installed':installed is not None,'accepted':False,'cleanup':False,'auto':auto,'bridges':bridges,
            'installedBuild':installed['package'] if installed else None,
            'sha256':{k:hashlib.sha256(v).hexdigest() for k,v in files.items()},'events':[]}
    if media:
        meta=dict(cid=header.decode('ascii'),size=len(showcase),streaming=streaming)
        files['atlas-meta.json']=json.dumps(meta).encode('ascii')
        result['media']=dict(meta,sha256=hashlib.sha256(showcase).hexdigest())
    helper=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](helper['MESH'])==helper['MESH_SHA']
    configs=json.loads(helper['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    ssh=runpy.run_path(str(helper['MESH']))['PinnedSSH']
    clients={};guests={};stages={};cards={};codes={}
    started=time.monotonic()
    def log(event):
        row={'seconds':round(time.monotonic()-started,1),'event':event}
        result['events'].append(row)
        print(row,flush=True)
    def receive(node,status):
        # Локальный запрос состояния карточек не должен удерживать весь стенд,
        # если при зависании ВМ SSH оставил открытым промежуточный канал.
        stream=guests[node].stdout
        if status=="cards":
            channel=stream.channel
            previous=channel.gettimeout()
            try:
                channel.settimeout(45)
                raw=stream.readline()
            finally:
                channel.settimeout(previous)
        else:
            raw=stream.readline()
        if not raw or len(raw)>250000:raise RuntimeError('No response from '+node)
        packet=json.loads(raw)
        if packet.get('status')=='failed':
            phase=packet.get('phase','')
            import re
            if re.fullmatch('[a-z-]{1,36}',phase):
                log(node+' '+phase+' '+str([x for x in packet['lines'] if isinstance(x,int)]))
            raise RuntimeError('Guest failed on '+node)
        if packet.get('status')!=status:raise RuntimeError('Unexpected stage')
        return packet
    def check_progress(report):
        samples=report['samples']
        assert 0<samples['pageBytes']<len(showcase)//10
        if album:
            # Страница с теми же тремя фото и видео. Остальные семь страниц
            # с отдельными блоками не должны скачиваться при первом просмотре.
            assert 2*1024**2<samples['attachmentBytes']<len(showcase)//3
        else:assert samples['attachmentBytes']>len(showcase)//2
        assert 0<samples['text']<=samples['photo']<=samples['gallery']<samples['video']
        if streaming:
            assert samples['video']<samples['seek']<samples['back']
            assert samples['pageBytes']+samples['attachmentBytes']<len(showcase)
    def order(n,op,other=None,code=None):
        if auto:
            assert code is None and op not in ('offer','accept')
        msg={'op':op}
        if other:msg['peer']=cards[other]['issuer']+'/'+cards[other]['device']
        if code:msg['code']=code
        guests[n].send(msg)
    def state(n):
        order(n,'status')
        data=receive(n,'state')['state']
        assert set(data)=={'phase','paired','saved','pending','count','linking','disabled','route','secure','receipt','local','transport'}
        assert data['phase'] in ('starting','bridge','retry','listening','policy','idle','locked')
        assert data['transport'] in ('none','obfs4','snowflake','webtunnel')
        if data['phase']=='listening':assert (data['transport']!='none')==bridges
        assert all(type(v) is int for k,v in data.items() if k not in ('phase','transport'))
        return data
    def until(ok,limit=240,participants=nodes):
        end=time.monotonic()+limit
        last=None
        while time.monotonic()<end:
            states=[state(n) for n in participants]
            if states!=last:
                log(states)
                last=states
            if ok(states):return states
            time.sleep(2)
        raise TimeoutError('No confirmation')
    try:
        for n in nodes:
            via=clients['node1'].get_transport() if n=='node3' and configs[n].get('privateHost') else None
            host={'reader':'node1','third':'node2'}.get(n,n)
            client=clients[n]=ssh({**configs[host],'authTimeout':45,'bannerTimeout':60},via)
            supplied={**files,'atlas.car':showcase} if showcase and n=='node1' else files
            if playback and n=="reader":
                supplied={**files,'atlas-meta.json':json.dumps(dict(meta,playbackReader=True)).encode("ascii")}
            if movie and (n=="node1" or (n=="node3" and not mirror)):
                meta=dict(cid='bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq',size=sum(map(len,clips)),movie=alternates if n=="node3" and not encode else clips,streamHD=hd)
                supplied={**files,'atlas-meta.json':json.dumps(meta).encode("ascii")}
            if hd and n=="node2":
                # Только маркер отдельного виртуального выхода. Без видео и адреса фильма.
                supplied={**files,'atlas-meta.json':b'{"hdReader":true}'}
            stages[n]=qa['Stage'](n,client,supplied)
            publication={k:hashlib.sha256(v).hexdigest() for k,v in supplied.items()
                         if k in ('atlas.car','atlas-meta.json')}
            guests[n]=qa['GeckoGuest'](stages[n],'ubuntu-mailbox-guest.py',installed=installed,
                                       publication=publication)
        for n in nodes:
            cards[n]=receive(n,'card')['card']
            assert set(cards[n])=={'token','issuer','device'}
        assert len({c['issuer'] for c in cards.values()})==len(nodes)
        log('five independent identities' if shards or striped or failover or demand or spare else 'four independent identities' if distributed or multiple else 'three independent identities')
        # Для копий проверяем цепочку. Читатель не получает даже исходную
        # карточку автора, единственным общим контактом остаётся хранитель.
        links={n:[m for m in nodes if n!=m and (not offline or 'node2' in (n,m))] for n in nodes}
        if shards:
            result.update(secondKeeperHost="node1",thirdKeeperHost="node2")
        elif multiple:
            # Два независимых хранителя, не знающих друг друга.
            links["reader"].remove("node3")
            links["node3"].remove("reader")
            result["secondKeeperHost"]="node1"
        if striped:
            links={'node1':['node2','node3','third'],'node2':['node1','reader','node3'],
                   'node3':['node1','reader','node2'],'third':['node1'],'reader':['node2','node3']}
            if heal:
                for n in ('node2','node3'):
                    links[n].append('third')
                    links['third'].append(n)
            if balance:
                links['node1'].append('reader')
                links['reader'].append('node1')
            result.update(readerHost='node1',thirdHost='node2',readerOnlyKnowsCustodians=not balance)
        elif demand:
            links={n:['node1'] for n in nodes if n!='node1'}
            links['node1']=list(links)
            result.update(demand=True,readerHost='node1',thirdHost='node2',authorOnly=True)
        elif neighbors:
            # Базовая цепочка 1–2–3–читатель. Автор и конечный хранитель не знакомы.
            links={'node1':['node2'],'node2':['node1','node3'],'node3':['node2','reader'],'reader':['node3']}
            if failover:
                links['node1'].append('reader')
                links['reader'].append('node1')
                # Четвёртый участник станет запасным посредником. Пятый читает
                # с пустым кэшем и знает только получателя рекомендации.
                links['third']=['node3']
                links['node3'].append('third')
                result.update(backupHelperHost='node1')
            result.update(readerOnlyKnowsCustodian=True,readerHost='node2' if failover else 'node1',
                          oneHop=True,failover=failover)
        elif replace:
            # Четвёртый участник сначала знает только автора и не хранит сайты.
            links={'node1':['node2','node3','reader'],'node2':['node1'],'node3':['node1'],'reader':['node1']}
            if repair:
                for n in ('node2','node3'):
                    links[n].append('reader')
                    links['reader'].append(n)
            result.update(spareHost='node1')
        elif race:
            links={'node1':['node2','node3'],'node2':['node1','reader'],
                   'node3':['node1','reader'],'reader':['node2','node3']}
            if spare:
                links['third']=['node1','reader']
                links['node1'].append('third')
                links['reader'].append('third')
                result.update(thirdHost='node2')
            result.update(readerOnlyKnowsCustodians=True,readerHost='node1')
        elif distributed:
            links={'node1':['node2','node3'],'node2':['node1'],'node3':['node1'],'reader':[survivor]}
            links[survivor].append('reader')
            result.update(readerOnlyKnowsCustodian=True,readerHost='node1',survivor=survivor)
        counts=[len(links[n]) for n in nodes]
        for n in nodes:guests[n].send({'peers':[cards[m] for m in links[n]],'bridges':bridges,'rateMaterial':installed is not None and not showcase and not movie})
        if offline:
            assert links['node3']==['node2'] and links['node1']==['node2']
            result['readerOnlyKnowsCustodian']=True
        for n in nodes:receive(n,'ready')
        log('signed in')
        if studio_only:
            if documents:
                for n in nodes:order(n,'documents')
                for n in nodes:receive(n,'documents-checked')
                result.update(cleanDocumentCID=list(nodes),unsafeArchiveBlocked=list(nodes))
                log("document quarantine, canonical ZIP CID and unsafe path rejection verified")
            for op in ('studio','restart','studio-restored','finish'):
                for n in nodes:order(n,op)
                for n in nodes:
                    receive(n,{'restart':'ready','finish':'finished'}.get(op,'studio-checked'))
                    if op=='finish':guests[n].finish()
            result.update(locked=True,studioRestored=list(nodes),cleanImageAfterRestart=list(nodes))
            log('grid and theme restored on all clients')
            return
        if preview_cache:
            for n in nodes:order(n,'preview-cache')
            for n in nodes:receive(n,'preview-verified')
            result['previewEvictionAndIsolation']=list(nodes)
            log('automatic preview eviction and saved records verified')
        rounds=[[(n,nodes[(i+step)%len(nodes)]) for i,n in enumerate(nodes)] for step in range(1,len(nodes))]
        rounds=[[(n,m) for n,m in pairs if m in links[n]] for pairs in rounds]
        if auto:
            order('node1','auto','node2')
            assert receive('node1','done')['code'] is None
            until(lambda rows:rows[0]['linking']==1 and rows[0]['phase']=='listening'
                and all(r['paired']==0 and r['pending']==0 and r['count']==0 for r in rows)
                and rows[1]['linking']==rows[2]['linking']==0,180 if bridges else 60)
            result['oneSidedPending']=True
            log('single consent pending')
        for op in (('auto',) if auto else ('offer','accept')):
            for pairs in rounds:
                if auto:pairs=[pair for pair in pairs if pair!=('node1','node2')]
                for n,m in pairs:order(n,op,m,codes[m,n] if op=='accept' else None)
                for n,m in pairs:
                    reply=receive(n,'done')
                    if auto:assert reply['code'] is None
                    if op=='offer':
                        code=reply['code']
                        assert code.startswith('alt-anon-mailbox-intro-v2.')
                        codes[n,m]=code
                log(op+' complete')
        codes.clear()
        if auto:
            until(lambda rows:all(r['phase']=='listening' and r['paired']+r['linking']==k for r,k in zip(rows,counts)),180 if bridges else 60)
            for n in nodes:order(n,'watch')
            for n in nodes:receive(n,'watching')
        until(lambda rows:all(r['paired']==k and r['phase']=='listening' and not r['linking']
            and not r['count'] and not r['pending'] for r,k in zip(rows,counts)),300 if auto else (180 if bridges else 70))
        result['manualCodesTransferred']=0 if auto else 6
        if auto:
            for n in nodes:order(n,'same-tor')
            result['sameTorDuringLink']=[receive(n,'checked')['same'] for n in nodes]
            assert all(result['sameTorDuringLink'])
        log('all listeners ready')
        if showcase or movie or attachments or offline_files:
            def wait_cards(expected,limit=260):
                end=time.monotonic()+limit
                last=None
                while time.monotonic()<end:
                    for n in nodes:order(n,'card-status')
                    row=[receive(n,'cards')['counts'] for n in nodes]
                    if row!=last:
                        log({'enabledAndVerified':row})
                        last=row
                    if row==expected:return
                    time.sleep(2)
                raise TimeoutError('No verified cards')
            # Обновления создаются после передачи исходных карточек и привязки.
            # Ни новые карточки, ни сайт координатор получателям не передаёт.
            for n in nodes:order(n,'edit-card')
            for n in nodes:receive(n,'edited')
            log('profiles edited independently')
            until(lambda rows:all(r['phase']=='listening' and r['paired']==k for r,k in zip(rows,counts)),180)
            if distributed:
                # Единственная настройка хранителей до передачи. Ни один
                # не открывает сайт и не закрепляет конкретный CID вручную.
                # Для медиа включаем node3 последним, чтобы после отключения
                # третьего участника пришлось использовать контрольные полосы.
                initial=[n for n in nodes if n!='reader' and not ((failover or demand or spare) and n=='third')
                         and not (striped and media and n=='node3')]
                def opt_in():
                    for n in initial:
                        order(n,'striped' if striped and n=='node1' else 'healing' if heal else 'distribution')
                    for n in initial:receive(n,'configured')
                    if neighbors:
                        for n,role in [('node1','extend'),('node2','assist')]:
                            order(n,role)
                            receive(n,'checked')
                    log('opted in through UI on '+', '.join(initial))
                if not heal:opt_in()
                if rate:
                    order('node2','test-write-failure')
                    receive('node2','read-only')
                    log('empty disposable storage on node2 temporarily read-only')
            order('node1','cards','node2')
            receive('node1','done')
            wait_cards([[1,0]]+[[0,0]]*(len(nodes)-1))
            until(lambda rows:rows[0]['phase']=='listening',180)
            for pairs in rounds:
                batch=[(n,m) for n,m in pairs if (n,m)!=('node1','node2')]
                for n,m in batch:order(n,'cards',m)
                for n,m in batch:receive(n,'done')
                until(lambda rows:all(r['phase']=='listening' for r in rows),180)
            if timing:
                # Только чтение открытой панели. Координатор не обновляет данные автора.
                order('node1','receipt-open')
                receive('node1','watching')
                watch_start=time.monotonic()
                saved={}
                displayed={}
                last=-1
                while time.monotonic()-watch_start<180:
                    for holder in ('node2','node3'):order(holder,'keeper-progress')
                    for holder in ('node2','node3'):
                        incoming,placed,items,*_=receive(holder,'progress')['counts']
                        if items==1 and placed==incoming==len(showcase):
                            saved.setdefault(holder,round(time.monotonic()-watch_start,3))
                    order('node1','receipt-count')
                    current=receive('node1','display')['count']
                    assert current in (0,1,2)
                    if current!=last:
                        last=current
                        displayed.setdefault(current,round(time.monotonic()-watch_start,3))
                        log(dict(visibleCopies=current,seconds=displayed[current],saved=dict(saved)))
                    if current==2 and len(saved)==2:break
                    time.sleep(.4)
                assert len(saved)==2 and 2 in displayed
                result['receiptTiming']=dict(saved=saved,visible=displayed,
                    lagSeconds=round(max(0,displayed[2]-max(saved.values())),3),manualRefresh=False)
                log(result['receiptTiming'])
                order('node1','receipt-close')
                receipts=receive('node1','closed')['receipts']
                result['receiptTiming']['directReceipts']=receipts
                log(dict(directReceipts=receipts))
                assert receipts==2
            wait_cards([[k,k] for k in counts])
            def check_files(channel):
                count=710000 if shards else 68000
                def transfer(n,task,other="node1"):
                    guests[n].send(dict(op='offline-files',task=task,peer=cards[other]['issuer'],
                        helper="auto" if multiple else cards['node3']['device'],count=count,channel=channel and task not in ("keep","held")))
                    assert receive(n,'copy-checked')['checked']
                    log(n+' '+task)
                if multiple:
                    holders=("node3","reader","third") if shards else ("node3","reader")
                    for holder in holders:
                        transfer(holder,"volunteer")
                        for n in ("node1","node2"):transfer(n,"trust-copy",holder)
                    until(lambda rows:all(r['phase']=='listening' and r['paired']==k for r,k in zip(rows,counts)),180)
                    log("volunteers enabled after protected profile confirmation")
                transfer('node1','send','node2')
                if multiple:transfer('node1','three' if shards else 'two','node2')
                else:
                    transfer('node3','keep')
                    transfer('node1','proof','node2')
                order('node1','finish')
                receive('node1','finished')
                guests['node1'].finish()
                qa['assert_no_stage_processes'](clients['node1'],[guests['node1'].profile,stages['node1'].directory])
                log('sender closed')
                if shards:
                    for holder in holders:order(holder,'test-stripe')
                    roles={holder:receive(holder,'stripe')['lane'] for holder in holders}
                    assert sorted(roles.values())==[0,1,2]
                    result.update(stripes=roles,storedBytesPerHolder=44*98312,plaintextAbsent=True)
                    log("three different encrypted fragments, no sender")
                    order('node3','lose-stripe')
                    assert receive('node3','stripe')['lane']==roles['node3']
                    result.update(repairedWithoutSender=True,missingBlock=13)
                    log("missing block restored on node3 with original checksum")
                if multiple:
                    order("reader","finish")
                    receive("reader","finished")
                    guests["reader"].finish()
                    qa["assert_no_stage_processes"](clients["reader"],[guests["reader"].profile,stages["reader"].directory])
                    log("second keeper closed")
                    result.update(automatic=True,confirmedCopies=0 if shards else 2,secondKeeperOffline=True)
                    if shards:result.update(confirmedFragments=3)
                order('node3','restart')
                receive('node3','ready')
                transfer('node3','held')
                live=('node2','node3','third') if shards else ('node2','node3')
                until(lambda rows:all(r['phase']=='listening' for r in rows),180,live)
                transfer('node2','receive')
                for n in live:order(n,'finish')
                for n in live:receive(n,'finished');guests[n].finish()
                result.update(locked=True,retainedAfterRestart=True,sourceOffline=True,bytes=count*12+1,channel=channel)
            if offline_files and not movie:
                check_files(False)
                return
            if attachments:
                def transfer(n,other,task):
                    peer=cards[other]
                    guests[n].send(dict(op='attachments',task=task,peer=peer['issuer']+'/'+peer['device']))
                    checked=receive(n,'file-checked')['checked']
                    log(n+' '+task)
                    return checked
                assert transfer('node1','node2','send')
                assert transfer('node3','node1','outside')
                count=transfer('node2','node1','pause')
                order('node2','restart')
                receive('node2','ready')
                until(lambda rows:all(r['phase']=='listening' for r in rows),180)
                wait_cards([[k,k] for k in counts])
                assert count==transfer('node2','node1','resume')
                assert transfer('node1','node2','stop')
                assert transfer('node3','node1','send') and transfer('node1','node3','receive')
                for n in nodes:order(n,'finish')
                for n in nodes:receive(n,'finished');guests[n].finish()
                result.update(locked=True,retainedAfterRestart=True,retainedParts=count,parts=5,bytes=816001,autoResumed=True)
                return
            if movie:
                order('node1','movie-publish')
                if not mirror:order('node3','movie-publish')
                publication=receive('node1','published')
                cid=publication['cid']
                if hd:
                    result['preparation']=publication['preparation']
                    log(result['preparation'])
                if mirror:
                    log('only node1 received input files')
                    if not encode:time.sleep(70)
                    mirrorStart=time.monotonic()
                    if resume_movie:
                        guests['node3'].send({'op':'movie-interrupt','cid':cid})
                        receive('node3','interrupted')
                        log('one volume stored, index not yet shared')
                        rebootStart=time.monotonic()
                        order('node3','restart')
                        receive('node3','ready')
                        until(lambda rows:all(r['phase']=='listening' and r['paired']==2 for r in rows))
                        mirrorStart=time.monotonic()
                        guests['node3'].send({'op':'movie-resume','mouse':mouse})
                    else:
                        guests['node3'].send({'op':'movie-mirror','cid':cid,'hd':hd})
                saved=receive('node3','published')
                assert cid==saved['cid']
                if not encode:
                    assert cid==clean_root
                    result["matchedTagFreeVolumes"]=True
                    result["sameCidWithDifferentTags"]=not mirror
                result["mirrorInventoryRequests"]=saved.get("refresh",0)
                if resume_movie:
                    result['resumedAfterRestartSeconds']=round(time.monotonic()-mirrorStart,2)
                    result['reusedVolumes']=1
                    result['automaticResume']=True
                    result['openedStatusWithMouse']=mouse
                    result['includingRestartSeconds']=round(time.monotonic()-rebootStart,2)
                elif encode:
                    result['immediateMirrorSeconds']=round(time.monotonic()-mirrorStart,2)
                result['mirrorByLink']=mirror
                log('two holders pinned the same film through the UI')
                # Отдельный сценарий открывает адрес немедленно. Для проверки
                # двух хранителей даём обеим парам обменяться объявлениями томов.
                if video_hub:
                    def hub(n,task):
                        guests[n].send(dict(op='video-hub',task=task,cid=cid))
                        value=receive(n,'video-checked')['checked']
                        assert value
                        log({'video':task,'node':n,'result':value})
                        return value
                    hub('node1','publish')
                    hub('node3','listed')
                    first=hub('node2','start')
                    again=hub('node2','resume')
                    assert abs(first["pausedSeconds"]-again["fromSeconds"])<.35
                    if communities:
                        def community(n,task):
                            guests[n].send(dict(op='community',task=task,cid=cid,issuer=cards['node3' if task in ('live3','mesh3') else 'node2']['issuer'] if task in ('grant','revoke','live2','live3','mesh2','mesh3') else None))
                            assert receive(n,'community-checked')['checked']
                            log({'community':task,'node':n})
                        community('node1','announce')
                        community('node3','leave')
                        community('node2','join')
                        if channels:
                            community('node1','grant')
                            community('node2','received')
                            community('node3','outside')
                            if offline_files:
                                check_files(True)
                                return
                    order('node2','restart')
                    receive('node2','ready')
                    hub('node2','after-lock')
                    if communities:
                        community('node2','reopen')
                        if channels:
                            community('node2','restored')
                            community('node2','reply')
                            community('node1','review')
                            if group:
                                community('node1','mesh2' if keepers else 'live2')
                                community('node2','connect')
                                community('node1','mesh3' if keepers else 'live3')
                                community('node3','connect')
                                if keepers:
                                    for n in nodes[1:]:community(n,'volunteer')
                                    for n in nodes[1:]:community(n,'paired')
                                for i,n in enumerate(nodes,1):community(n,'speak'+str(i))
                                for n in nodes:community(n,'see-all')
                                order('node1','lock')
                                receive('node1','locked')
                                if keepers:community('node2','checkpoint')
                                community('node2','offline2')
                                if keepers:
                                    community('node3','direct2')
                                    community('node2','rollback')
                                    order('node2','lock')
                                    receive('node2','locked')
                                    community('node3','answer3')
                                    order('node2','login')
                                    receive('node2','ready')
                                    community('node2','direct3')
                                    community('node2','recover')
                                order('node1','login')
                                receive('node1','ready')
                                for n in nodes:community(n,'see-return')
                                if keepers:
                                    for n in nodes:community(n,'reconciled')
                            community('node1','revoke')
                            community('node2','revoked')
                            if group:
                                community('node1','after-revoke')
                                community('node3','see-final')
                                if keepers:
                                    community('node3','no-pair')
                                    result['keepers']=dict(ownerLocked=True,bidirectional=True,missedReply=True,
                                        recoveredCopies=2,reconciledOnce=True,revoked=True)
                                community('node2','revoked')
                                result['group']=dict(sentByAll=True,receivedByAll=True,queuedWhileLocked=True,
                                                     noDuplicates=True,excludedStillClosed=True)
                            result['channels']=dict(invited=True,filtered=True,thirdExcluded=True,
                                                    restored=True,approved=True,revoked=True)
                        community('node1','withdraw')
                        community('node2','removed')
                        result['community']=dict(announced=True,joinedBoth=True,leave=True,reopened=True,withdrawn=True)
                    result['movie']=dict(signedChannel=True,view=first,resumed=again,privateHistoryCleared=True)
                    for n in nodes:order(n,'finish')
                    for n in nodes:receive(n,'finished');guests[n].finish()
                    result['locked']=True
                    return
                result['readerPreWaitSeconds']=0 if cold else 70
                if returned:
                    order('node3','movie-holder-return')
                    result['mirrorPauseSeconds']=receive('node3','returned')['seconds']
                    log({'mirrorPauseSeconds':result['mirrorPauseSeconds']})
                if not cold:time.sleep(70)
                guests['node2'].send({'op':'movie-read','cid':cid,'encoded':encode,'cold':cold,'hd':hd})
                result['encodedFromOneFile']=encode
                result['movie']=receive('node2','played')['metrics']
                if not cold:assert result['movie']['dualReads']>0
                log(result['movie'])
                if hd:
                    metrics=result['movie']
                    assert 0<metrics['text']<=metrics['clicked']<metrics['started'] and metrics['fromClick']>0
                    monitor=runpy.run_path(str(root/'tests/ubuntu-workspace.py'))
                    monitor['check_auto_video'](result['movie']['playback'])
                    monitor['check_playback'](result['movie']['playback'])
                    if returned:
                        assert result["movie"]["dualReads"]>0
                        assert metrics["delivery"]["playbackPolls"]==1
                        assert 0<metrics["delivery"]["firstPairMs"]<metrics["playback"]["wall"]*1000
                for n in nodes:order(n,'finish')
                for n in nodes:receive(n,'finished');guests[n].finish()
                result['locked']=True
                return
            if distributed:
                def coverage():
                    order('node1','coverage-stats')
                    return receive('node1','stats')['values']
                def wait_coverage(expected,timeout):
                    end=time.monotonic()+timeout
                    while time.monotonic()<end:
                        if coverage()==expected:return expected
                        time.sleep(4)
                    raise TimeoutError('No verified coverage '+str(expected))
                if striped:
                    if heal:opt_in()  # Счётчики относятся к сеансу после настройки всех пар.
                    groups={}
                    deadline=time.monotonic()+420
                    delayed=media
                    while len(groups)<3:
                        if delayed and len(groups)==2:
                            order('node3','healing' if heal else 'distribution')
                            receive('node3','configured')
                            delayed=False
                            log('third pair requested by node3')
                        for n in ('node2','node3','third'):
                            if n in groups or (delayed and n=='node3'):continue
                            order(n,'part')
                            group=receive(n,'part')['group']
                            if group is not None:
                                assert group in (0,1,2) and group not in groups.values()
                                groups[n]=group
                                log(n+' received a distinct pair')
                        if time.monotonic()>deadline:raise TimeoutError('Incomplete stripes')
                        if len(groups)<3:time.sleep(4)
                    if media:assert groups["node3"]==2
                    result.update(groups=groups,bytesPerHolder=68+2*((len(showcase)+3)//4))
                    order('node1','part-coverage')
                    receive('node1','confirmed')
                    result['confirmedInAuthorUI']=6
                    log('confirmed all six parts')
                    if heal:
                        result['initialPayload']={}
                        for n in groups:
                            order(n,'traffic')
                            traffic=receive(n,'traffic')['counts']
                            assert traffic==dict(placedBytes=result['bytesPerHolder'],repairBytes=0,repaired=0),traffic
                            result['initialPayload'][n]=traffic['placedBytes']
                        order('reader','no-copy')
                        receive('reader','empty')
                        assert 'node1' not in links['reader']
                        log('all three volunteers received compact pairs only')
                    if balance:
                        assert coverage()==[3,3,0,1,1,1,1]
                        order('reader','no-copy')
                        receive('reader','empty')
                        order('node2','pair-pressure')
                        receive('node2','configured')
                        stamp=time.monotonic()
                        wait_coverage([3,2,1,1,1,1,1],210)
                        log('one pair needs relief, still three distinct groups')
                        order('reader','distribution')
                        receive('reader','configured')
                        counts=[1,1,1]
                        counts[groups['node2']]=2
                        result['pressureCoverage']=wait_coverage([4,3,1,1,*counts],310)
                        result['pressureSeconds']=round(time.monotonic()-stamp,1)
                        for n in ('node2','reader'):
                            order(n,'part')
                            assert receive(n,'part')['group']==groups['node2']
                        order('reader','traffic')
                        assert receive('reader','traffic')['counts']==dict(placedBytes=result['bytesPerHolder'],repairBytes=0,repaired=0)
                        result.update(retainedOriginal=True,duplicatedGroup=groups['node2'])
                        log('spare received only the affected pair, original retained')
                    for n in ('node1','third'):
                        order(n,'finish')
                        receive(n,'finished')
                        guests[n].finish()
                        qa['assert_no_stage_processes'](clients[n],[guests[n].profile,stages[n].directory])
                    result['stopped']=['node1','third']
                    log('author and third volunteer stopped')
                    if heal:
                        stamp=time.monotonic()
                        # До отключения автора у замены нет ни его карточки, ни места для копий.
                        order('reader','healing')
                        receive('reader','configured')
                        log('new volunteer opted in after failure')
                        while time.monotonic()-stamp<510:
                            order('reader','part')
                            restored=receive('reader','part')['group']
                            if restored is not None:break
                            time.sleep(4)
                        else:raise TimeoutError('No automatic repair')
                        assert restored==groups['third']
                        result['secondsReplacement']=round(time.monotonic()-stamp,1)
                        result['replacedGroup']=restored
                        order('reader','traffic')
                        traffic=receive('reader','traffic')['counts']
                        assert traffic==dict(placedBytes=0,repairBytes=2*result['bytesPerHolder'],repaired=1),traffic
                        result['replacementPayload']=traffic['repairBytes']
                        result['repairWithoutAuthor']=True
                        log('verified missing pair restored without publisher or cache')
                    if heal or balance:
                        expected_group=groups['third' if heal else 'node2']
                        order('node2','finish')
                        receive('node2','finished')
                        guests['node2'].finish()
                        qa['assert_no_stage_processes'](clients['node2'],[guests['node2'].profile,stages['node2'].directory])
                        result['stopped'].append('node2')
                        live=('node3','reader')
                        for n in live:order(n,'restart')
                        for n in live:receive(n,'ready')
                        for n in live:
                            order(n,'part')
                            assert receive(n,'part')['group']==(expected_group if n=='reader' else groups[n])
                        result['retainedAfterRestart']=True
                        log('only replacement and node3 remain after restart')
                        stamp=time.monotonic()
                        for n in live:
                            order(n,'address-cid')
                            receive(n,'site')
                            log(n+' rendered recovered site')
                        result['secondsBothReaders']=round(time.monotonic()-stamp,1)
                        result['renderedLocalAndRemote']=True
                        if media:result['mediaDecodedOnBoth']=True
                        for n in live:
                            order(n,'finish')
                            receive(n,'finished')
                            guests[n].finish()
                        result['locked']=True
                        return
                    live=('node2','node3','reader')
                    for n in live:order(n,'restart')
                    for n in live:receive(n,'ready')
                    for n in live[:2]:
                        order(n,'part')
                        assert receive(n,'part')['group']==groups[n]
                    result['retainedAfterRestart']=True
                    order('reader','no-copy')
                    receive('reader','empty')
                    stamp=time.monotonic()
                    order('reader','address-cid')
                    receive('reader','site')
                    result['secondsTwoOffline']=round(time.monotonic()-stamp,1)
                    result['renderedFromFour']=True
                    log('cold reader rendered site with two remote pairs')
                    order('reader','finish')
                    receive('reader','finished')
                    guests['reader'].finish()
                    order('node2','address-cid')
                    receive('node2','site')
                    result['renderedLocalAndRemote']=True
                    if media:result['mediaDecodedOnBoth']=True
                    log('volunteer rendered site with own pair and one remote pair')
                    for n in live[:2]:
                        order(n,'finish')
                        receive(n,'finished')
                        guests[n].finish()
                    result['locked']=True
                    return
                if neighbors:
                    def check_copy(n):
                        order(n,'auto-copy')
                        return receive(n,'copy')['present']
                    def stats(n):
                        order(n,'neighbor-status')
                        return receive(n,'neighbors')['values']
                    def wait_neighbor(ok,reason,limit=330):
                        end=time.monotonic()+limit
                        while time.monotonic()<end:
                            if ok():
                                log(reason)
                                return
                            time.sleep(4)
                        raise TimeoutError(reason)
                    def stop_neighbor(n):
                        order(n,'finish')
                        receive(n,'finished')
                        guests[n].finish()
                        qa['assert_no_stage_processes'](clients[n],[guests[n].profile,stages[n].directory])
                        result['stopped'].append(n)
                        log(n+' stopped')
                    result['stopped']=[]
                    wait_neighbor(lambda:check_copy('node2') and stats('node1')[:2]==[1,False],
                                  'direct keeper confirmed')
                    assert stats('node1')[4:]==[True,False,False] and stats('node2')[4:]==[False,True,False]
                    assert stats('node3')[4:]==[False,False,False]
                    assert not check_copy('node3')
                    # Дать контактам полный период обычного опроса без согласия на приём.
                    if not failover:
                        time.sleep(65)
                        assert not check_copy('node3') and stats('node1')[:2]==[1,False]
                        log('empty after a full poll period without consent')
                    result['noCopyBeforeConsent']=True
                    def measure():
                        order('node3','measure-copy')
                        return receive('node3','measured')['delta']
                    assert measure()==0
                    stamp=time.monotonic()
                    order('node3','accept-neighbor')
                    receive('node3','checked')
                    wait_neighbor(lambda:check_copy('node3'),'recommended copy saved')
                    result['copySeconds']=round(time.monotonic()-stamp,1)
                    assert stats('node3')[2:]==[0,len(showcase),False,False,True]
                    result['viaBytes']=len(showcase)
                    # Процесс печатает блоки в base64url. Это верхняя оценка
                    # переданных клиенту данных, без учёта сетевых заголовков Tor.
                    result['workerOutputBytes']=measure()
                    assert result['workerOutputBytes']>=len(showcase)*4//3
                    log({'workerOutputBytes':result['workerOutputBytes']})
                    wait_neighbor(lambda:stats('node1')[:2]==[1,True],'one direct keeper and separate indirect receipt')
                    order('node1','confirmed-neighbor')
                    receive('node1','checked')
                    result['indirectInAuthorUI']=True
                    if failover:
                        # Включаем запасного до отключения основного. После отказа не меняем
                        # ни одного разрешения, проверяем автоматический выбор и повторное
                        # подтверждение уже существующей копии без передачи архива заново.
                        order('reader','distribution')
                        receive('reader','configured')
                        order('reader','assist')
                        receive('reader','checked')
                        wait_neighbor(lambda:check_copy('reader') and stats('node1')[:2]==[2,False],
                                      'two direct keepers, no indirect claim needed')
                        assert stats('reader')[2:]==[len(showcase),0,False,True,False]
                        stop_neighbor('node2')
                        stamp=time.monotonic()
                        wait_neighbor(lambda:stats('node1')[:2]==[1,True],
                                      'remaining helper independently confirmed existing copy',510)
                        result['failoverSeconds']=round(time.monotonic()-stamp,1)
                        assert stats('node3')[2:]==[0,len(showcase),False,False,True]
                        result['extraOutputAfterCopy']=measure()-result['workerOutputBytes']
                        assert result['extraOutputAfterCopy']<len(showcase)
                        result['noRepeatTransfer']=True
                        for n in ('node1','reader'):stop_neighbor(n)
                    else:
                        for n in ('node1','node2'):stop_neighbor(n)
                    cold='third' if failover else 'reader'
                    assert links[cold]==['node3']
                    for trial in range(3 if repeat_cold else 1):
                        for n in ('node3',cold):order(n,'restart')
                        for n in ('node3',cold):receive(n,'ready')
                        assert check_copy('node3') and stats('node3')[4:]==[False,False,True]
                        result['retainedAfterRestart']=True
                        order(cold,'no-copy')
                        receive(cold,'empty')
                        stamp=time.monotonic()
                        order(cold,'address-timed')
                        report=receive(cold,'site')
                        result['offlineReadSeconds']=round(time.monotonic()-stamp,1)
                        result['offlineRenderSeconds']=report['elapsed']
                        result['offlineReused']=report['reused']
                        result['offlineSamples']=report['samples']
                        check_progress(report)
                        if repeat_cold:
                            result.setdefault('coldTrials',[]).append(report)
                            log(dict(trial=trial+1,samples=report['samples']))
                    result['remoteAfterMediatorOffline']=True
                    log('cold reader rendered photos and played video with author and helpers offline')
                    stop_neighbor(cold)
                    order('node3','address-cid')
                    receive('node3','site')
                    result['localWithAllOthersOffline']=True
                    stop_neighbor('node3')
                    result['locked']=True
                    return
                holders=('node2','node3')
                pending=set(holders)
                progress={}
                end=time.monotonic()+210
                while pending and time.monotonic()<end:
                    for n in sorted(pending):
                        order(n,'auto-copy')
                        if receive(n,'copy')['present'] is True:
                            pending.remove(n)
                            log(n+' automatically stored the publication without opening it')
                        elif race:
                            order(n,'keeper-progress')
                            point=receive(n,'progress')['counts']
                            if progress.get(n)!=point:
                                log(dict(holder=n,counts=point))
                                progress[n]=point
                    if pending:time.sleep(5)
                assert not pending
                result['automaticCopies']=list(holders)
                if rate:
                    time.sleep(1)
                    result['automaticReceipts']={}
                    for n in holders:
                        order(n,'keeper-progress')
                        incoming,placed,items,auto_on,retries,reads,checks,writes=receive(n,'progress')['counts']
                        receipt=dict(incoming=incoming,placed=placed,items=items,retries=retries,readErrors=reads,
                                     verificationErrors=checks,writeErrors=writes)
                        result['automaticReceipts'][n]=receipt
                        log(dict(holder=n,receipt=receipt))
                        assert auto_on and items==1 and placed==incoming==len(showcase)
                        assert not any((reads,checks,writes))
                        if n=='node2':assert 1<=retries<=2
                order('node1','coverage')
                receive('node1','confirmed')
                result['confirmedInAuthorUI']=2
                log('author sees two distinct custodians with matching copies')
                result['stopped']=[]
                def stop_client(n):
                    order(n,'finish')
                    receive(n,'finished')
                    guests[n].finish()
                    qa['assert_no_stage_processes'](clients[n],[guests[n].profile,stages[n].directory])
                    result['stopped'].append(n)
                    log(n+' stopped')
                if race:
                    if spare:
                        # Третья копия появляется после просьбы о разгрузке.
                        # Координатор не выдаёт профильному клиенту исходный файл.
                        order('third','distribution')
                        receive('third','configured')
                        order('node3','pressure')
                        receive('node3','configured')
                        limit=time.monotonic()+300
                        while True:
                            order('third','auto-copy')
                            if receive('third','copy')['present']:break
                            order('third','keeper-progress')
                            point=receive('third','progress')['counts']
                            if progress.get('third')!=point:
                                log(dict(holder='third',counts=point))
                                progress['third']=point
                            if time.monotonic()>limit:raise TimeoutError("No third copy")
                            time.sleep(3)
                        order('node3','release-pressure')
                        receive('node3','configured')
                        holders=(*holders,'third')
                        result['automaticCopies']=list(holders)
                        log('third custodian independently stored the publication')
                    assert links['reader']==list(holders)
                    stop_client('node1')
                    result['keeperTrials']=[]
                    modes=('playback',) if playback else ('cold','interrupted') if interrupt else ('cold','both','node2-offline')
                    for mode in modes:
                        if mode in ('cold','playback'):
                            for n in holders:order(n,'restart')
                            for n in holders:receive(n,'ready')
                            for n in holders:
                                order(n,'auto-copy')
                                assert receive(n,'copy')['present'] is True
                            result['retainedAfterRestart']=True
                        order('reader','restart')
                        receive('reader','ready')
                        order('reader','no-copy')
                        receive('reader','empty')
                        if mode!='cold':
                            # Обе карточки подтверждены. Дать завершиться предыдущему
                            # короткому соединению до проверки двух новых опросов.
                            until_ready=time.monotonic()+180
                            while True:
                                order('reader','card-status')
                                if receive('reader','cards')['counts']==[len(holders)]*2:break
                                if time.monotonic()>until_ready:raise TimeoutError('No cards after restart')
                                time.sleep(1)
                            time.sleep(7)
                            if mode=='playback':
                                # Автор уже отключён. Читатель не имеет своей копии или карточки автора.
                                # Не запускаем фоновую выборку, источники обслуживают только плеер.
                                monitor=runpy.run_path(str(root/'tests/ubuntu-workspace.py'))
                                order('reader','playback-cut')
                                receive('reader','playing')
                                start=time.monotonic()
                                log('video playing')
                                time.sleep(6)
                                order('node2','interrupt-video')
                                receive('node2','armed')
                                delta=receive('node2','interrupted')['chargedDelta']
                                cut=time.monotonic()-start
                                log(dict(cut=round(cut,3),chargedDelta=delta))
                                receive('node2','cut-confirmed')
                                result["senderLocked"]=True
                                stop_client('node2')
                                trial=receive('reader','played')
                                result['playback']=monitor["continuity"](trial["metrics"],cut)
                                result['transport']=dict(trial["stats"],chargedDelta=delta)
                                log(dict(playback=result['playback'],transport=result['transport']))
                                recovery=trial["stats"]["recovery"]
                                # Зарезервированный объём ещё не доказывает обрыв внутри ответа.
                                assert delta>=96*1024 and recovery and recovery["discardedBytes"]>0
                                assert 0<recovery["reassigned"]<=trial["stats"]["reassign"]
                                monitor["check_continuity"](result["playback"])
                                continue
                            if mode=='interrupted':
                                from keeper_sample import sample
                                ids,size,digest=sample(showcase,header.decode("ascii"))
                                order('node2','interrupt-range')
                                receive('node2','armed')
                                start=time.monotonic()
                                guests['reader'].send({'op':'adaptive-range','ids':ids})
                                written=receive('node2','interrupted')['chargedDelta']
                                cut=time.monotonic()
                                info=receive('reader','range')['info']
                                assert info.pop("digest")==digest and info["bytes"]==size
                                info.update(seconds=round(time.monotonic()-start,3),afterCut=round(time.monotonic()-cut,3),
                                            chargedDelta=written,digestMatched=True)
                                result['interrupted']=info
                                log(dict(mode=mode,interrupted=info))
                                rec=info["recovery"]
                                assert written>=1280*1024 and rec["retained"]>0 and rec["discardedBytes"]>0
                                assert rec["blocks"]==len(ids)==info["parallel"]==sum(info["split"])
                                assert rec["requested"]==len(ids)+rec["reassigned"]
                                assert 0<rec["reassigned"]==info["reassigned"]<len(ids)
                                if spare:assert rec["replacements"]==1 and len(info["split"])==3
                                receive('node2','cut-confirmed')
                                result["senderLocked"]=True
                                stop_client('node2')
                                order('reader','address-timed')
                                trial=receive('reader','site')
                                # В этой сессии счётчики уже включают отдельную выборку блоков.
                                # Проверяем трафик страницы с теми же пределами, что при первом открытии.
                                assert info["attachmentBytes"]>=size
                                for field in ("attachmentBytes","attachmentReused"):
                                    trial["samples"][field]-=info[field]
                                    assert trial["samples"][field]>=0
                                check_progress(trial)
                                result['keeperTrials'].append(dict(mode=mode,samples=trial['samples']))
                                log(dict(mode=mode,samples=trial['samples']))
                                continue
                            if mode=='node2-offline':stop_client('node2')
                        order('reader','address-timed')
                        report=receive('reader','site')
                        check_progress(report)
                        samples=report['samples']
                        log(dict(mode=mode,samples=samples))
                        result['keeperTrials'].append(dict(mode=mode,samples=samples))
                        if adaptive and mode in ('both','node2-offline'):
                            # После первого открытия известны подписанная карточка и манифест.
                            # Через SSH передаём только список CID тестового диапазона.
                            from keeper_sample import sample
                            ids,size,digest=sample(showcase,header.decode("ascii"))
                            begin=time.monotonic()
                            guests['reader'].send({'op':'adaptive-range','ids':ids})
                            info=receive('reader','range')['info']
                            assert info.pop("digest")==digest and info["bytes"]==size
                            info.update(seconds=round(time.monotonic()-begin,3),blocks=len(ids),digestMatched=True)
                            log(dict(mode=mode,adaptive=info))
                            result.setdefault('adaptive',{})[mode]=info
                            if mode=='both':
                                assert info["parallel"]==len(ids)==sum(info["split"]) and min(info["split"])>0
                            else:assert info["parallel"]==0
                        assert samples['keeperPageRequests']==1
                        if mode!='cold':
                            assert samples['keeperSearches']==1 and samples['keeperMatches']==1
                    if rate:
                        trials=[trial['samples'] for trial in result['keeperTrials']]
                        assert all(row['speedSamples']>=2 for row in trials)
                        assert not trials[-1]['speedChoices']
                        assert any(row['speedChoices'] and row['chosenKiBps']>row['alternativeKiBps'] for row in trials[:2])
                    stop_client('reader')
                    if spare:stop_client('third')
                    order('node3','address-cid')
                    receive('node3','site')
                    result['localWithAllOthersOffline']=True
                    stop_client('node3')
                    result['locked']=True
                    return
                if demand:
                    def current_goal():
                        order('node1','demand')
                        return receive('node1','target')['goal']
                    readers=('reader','third')
                    assert current_goal()==2 and coverage()==[2,2,0,1]
                    for n in readers:
                        order(n,'no-copy')
                        receive(n,'empty')
                        order(n,'restart')
                    for n in readers:receive(n,'ready')
                    stamps={}
                    for n in readers:
                        stamps[n]=time.monotonic()
                        order(n,'address-timed')
                    result['cold']={}
                    for n in readers:
                        report=receive(n,'site')
                        assert type(report['reused']) is int and report['reused'] in (0,1)
                        assert 0<report['elapsed']<=time.monotonic()-stamps[n]+1
                        check_progress(report)
                        result['cold'][n]=dict(seconds=report['elapsed'],reused=report['reused'],samples=report['samples'])
                    log(result['cold'])
                    assert current_goal()==3
                    result['demandGoal']=3
                    log('two distinct cold readers raised target to three')
                    # После чтения не меняем кэши вручную. У каждого читателя
                    # только автор в контактах, а хранение ещё не включено.
                    for n in readers:
                        order(n,'no-copy')
                        receive(n,'empty')
                        order(n,'restart')
                    for n in readers:receive(n,'ready')
                    stamp=time.monotonic()
                    for n in readers:order(n,'distribution')
                    for n in readers:receive(n,'configured')
                    result['hotCoverage']=wait_coverage([3,3,0,2],210)
                    result['scaleSeconds']=round(time.monotonic()-stamp,1)
                    limit=time.monotonic()+120
                    while True:
                        standby=[]
                        for n in readers:
                            order(n,'standby')
                            stats=receive(n,'standby')['state']
                            assert stats[2] is True and stats[1] in (0,1)
                            standby.append(stats[:2])
                        if sorted(standby)==[[0,1],[1,0]]:break
                        if time.monotonic()>=limit:raise TimeoutError('No single hot standby')
                        time.sleep(2)
                    result['oneSpare']=True
                    log('third direct copy confirmed, fourth volunteer held in reserve')
                    assert current_goal()==3
                    order('node2','pressure')
                    receive('node2','configured')
                    stamp=time.monotonic()
                    result['pressureCoverage']=wait_coverage([4,3,1,3],235)
                    result['pressureSeconds']=round(time.monotonic()-stamp,1)
                    log('extra copy after disk pressure with original still readable')
                    for n in readers:
                        order(n,'stored-after-open')
                        receive(n,'verified')
                    order('node2','release-pressure')
                    receive('node2','configured')
                    result['releasedCoverage']=wait_coverage([4,4,0,3],210)
                    for n in ('node1','node2',*readers):stop_client(n)
                    order('node3','restart')
                    receive('node3','ready')
                    order('node3','auto-copy')
                    assert receive('node3','copy')['present'] is True
                    result['retainedAfterRestart']=True
                    order('node3','address-cid')
                    receive('node3','site')
                    result['localWithAllOthersOffline']=True
                    stop_client('node3')
                    result['locked']=True
                    return
                if replace:
                    order('reader','no-copy')
                    receive('reader','empty')
                    order('reader','distribution')
                    receive('reader','configured')
                    if repair or balance:
                        end=time.monotonic()+210
                        while True:
                            order('reader','standby')
                            observed=receive('reader','standby')['state']
                            assert observed in ([0,0,True],[1,0,True])
                            if observed[0]==1:break
                            if time.monotonic()>end:raise TimeoutError('No standby')
                            time.sleep(3)
                        result['standbyEmpty']=True
                        log('standby authorized but empty with two copies online')
                        if repair:stop_client('node1')
                    if balance:
                        assert coverage()==[2,2,0,1]
                        order('node2','pressure')
                        receive('node2','configured')
                        stamp=time.monotonic()
                        log('reserve reached on node2, original copy retained')
                        stats=wait_coverage([3,2,1,2],310)
                        result.update(pressureSeconds=round(time.monotonic()-stamp,1),pressureCoverage=stats)
                        log('three verified owners including two without pressure')
                        for n in ('node2','node3','reader'):
                            order(n,'auto-copy')
                            assert receive(n,'copy')['present'] is True
                        order('node2','release-pressure')
                        receive('node2','configured')
                        stats=wait_coverage([3,3,0,2],210)
                        result.update(releasedCoverage=stats,retainedOriginal=True)
                        log('intake resumed and extra copy retained')
                    stop_client('node2')
                    stamp=time.monotonic()
                    # Реальные часы. Не перезапускаем автора и не сокращаем
                    # срок назначения. Ожидается автоматический повтор опроса.
                    while True:
                        order('reader','auto-copy')
                        if receive('reader','copy')['present'] is True:break
                        if time.monotonic()-stamp>400:raise TimeoutError('No replacement')
                        time.sleep(5)
                    if not balance:
                        result['secondsReplacement']=round(time.monotonic()-stamp,1)
                        log('third volunteer automatically filled the expired slot')
                    if repair:
                        assert result['secondsReplacement']>=160
                        order('node3','auto-copy')
                        assert receive('node3','copy')['present'] is True
                        result['repairWithoutAuthor']=True
                        log('two live copies after repair without author')
                    elif balance:
                        result['coverageRestored']=True
                        stop_client('node1')
                    else:
                        order('node1','coverage')
                        receive('node1','confirmed')
                        result['coverageRestored']=True
                        stop_client('node1')
                    stop_client('node3')
                    order('reader','restart')
                    receive('reader','ready')
                    order('reader','auto-copy')
                    assert receive('reader','copy')['present'] is True
                    result['retainedAfterRestart']=True
                    order('reader','address-cid')
                    receive('reader','site')
                    result['localWithAllOthersOffline']=True
                    stop_client('reader')
                    result['locked']=True
                    log('replacement rendered site with all original clients offline')
                    return
                for n in ('node1',next(n for n in holders if n!=survivor)):
                    stop_client(n)
                for n in (survivor,'reader'):order(n,'restart')
                for n in (survivor,'reader'):receive(n,'ready')
                order(survivor,'auto-copy')
                assert receive(survivor,'copy')['present'] is True
                result['retainedAfterRestart']=True
                order('reader','no-copy')
                receive('reader','empty')
                stamp=time.monotonic()
                order('reader','address-cid')
                receive('reader','site')
                result['secondsTwoOffline']=round(time.monotonic()-stamp,1)
                log('reader rendered site with author and one volunteer offline')
                order('reader','finish')
                receive('reader','finished')
                guests['reader'].finish()
                qa['assert_no_stage_processes'](clients['reader'],[guests['reader'].profile,stages['reader'].directory])
                order(survivor,'address-cid')
                receive(survivor,'site')
                result['localWithAllOthersOffline']=True
                order(survivor,'finish')
                receive(survivor,'finished')
                guests[survivor].finish()
                result['locked']=True
                log('last volunteer rendered local copy with all other clients stopped')
                return
            order('node1','refresh-card')
            receive('node1','edited')
            log('node1 changed its callsign and bio after all paired cards were verified')
            if offline:
                order('node2','pin','node1')
                receive('node2','changed')
                result['pinThroughUI']=True
                log('node2 set 128 MiB and pinned the verified CAR')
                order('node1','finish')
                receive('node1','finished')
                guests['node1'].finish()
                qa['assert_no_stage_processes'](clients['node1'],[guests['node1'].profile,stages['node1'].directory])
                result['authorExited']=True
                log('node1 client stopped')
                other=('node2','node3')
                for n in other:order(n,'restart')
                for n in other:receive(n,'ready')
                order('node2','pin-retained')
                receive('node2','retained')
                result['retainedAfterRestart']=True
                stamp=time.monotonic()
                order('node3','address-cid')
                receive('node3','site')
                result['secondsOfflineAddress']=round(time.monotonic()-stamp,1)
                log('node3 rendered site from cold CID with author offline')
                order('node2','pause')
                receive('node2','changed')
                order('node3','check-disabled')
                receive('node3','denied')
                result['zeroQuotaStopsSharing']=True
                order('node2','unpin')
                receive('node2','removed')
                result['copyRemoved']=True
                for n in other:order(n,'finish')
                for n in other:receive(n,'finished');guests[n].finish()
                result['locked']=True
                log('complete')
                return
            stamp=time.monotonic()
            for n in nodes:
                order(n,{'node1':'read-card','node2':'open-cid','node3':'read-publisher'}[n],
                      'node2' if n=='node1' else 'node1')
            for n in nodes:receive(n,'seen')
            result['liveUpdateAndOpenSeconds']=round(time.monotonic()-stamp,1)
            log('node2 rendered the verified site from the card with empty caches')
            for n in nodes:order(n,'restart')
            for n in nodes:receive(n,'ready')
            stamp=time.monotonic()
            order('node3','address-cid')
            receive('node3','site')
            result['secondsColdAddress']=round(time.monotonic()-stamp,1)
            result['siteFromNode1']=['node2','node3']
            log('node3 opened ipfs://CID from the native address bar after restart with empty caches')
            for n in nodes:
                order(n,'read-card' if n=='node1' else 'read-publisher','node3' if n=='node1' else 'node1')
            for n in nodes:receive(n,'seen')
            result['retainedAfterRestart']=True
            wait_cards([[2,2]]*3)
            order('node2','cards-off','node1')
            receive('node2','done')
            wait_cards([[2,2],[1,1],[2,2]])
            result['cardsDisabledLocally']=True
            for n in nodes:order(n,'finish')
            for n in nodes:receive(n,'finished');guests[n].finish()
            result['locked']=True
            log('complete')
            return
        if bridges:
            for i,n in enumerate(nodes):order(n,'verify-bridge',nodes[(i+1)%3])
            types=[receive(n,'verified')['transport'] for n in nodes]
            assert all(t in ('obfs4','snowflake','webtunnel') for t in types)
            result['confirmedHops']=types
            result['transportVisible']=True
            log('private bridge circuits verified')
        order('node2','lock');receive('node2','locked')
        order('node1','send','node2');receive('node1','done')
        until(lambda rows:rows[1]['phase']=='locked' and rows[0]['pending']==1 and rows[0]['phase']=='retry'
            and rows[0]['route']==1,120)
        result['offlineRetry']=True
        order('node1','restart');receive('node1','ready')
        until(lambda rows:rows[0]['pending']==1 and rows[0]['paired']==2,35)
        result['pendingAfterRestart']=True
        order('node2','login');receive('node2','ready')
        resume=time.monotonic()
        until(lambda rows:rows[0]['saved']==1 and rows[1]['count']==1)
        result['secondsAfterReceiverLogin']=round(time.monotonic()-resume,1)
        result['automaticDelivery']=True
        for pairs in rounds:
            batch=[(n,m) for n,m in pairs if (n,m)!=('node1','node2')]
            for n,m in batch:order(n,'send',m)
            for n,m in batch:receive(n,'done')
        until(lambda rows:all(r['saved']==2 and r['pending']==0 and r['count']==2 for r in rows))
        result['deliveries']=6
        for n in nodes:order(n,'restart')
        for n in nodes:receive(n,'ready')
        until(lambda rows:all(r['paired']==2 and r['saved']==2 and r['count']==2 for r in rows),50)
        result['retainedAfterRestart']=True
        if installed and not showcase:
            for n in nodes:order(n,'votes')
            for n in nodes:assert receive(n,'votes')['counts']==[2,0,0]
            result['twoVerifiedMaterialVotesPerOwner']=True
            log('two distinct signed material votes on each client after restart')
        until(lambda rows:all(r['phase']=='listening' for r in rows),180 if bridges else 30)
        order('node3','policy-on','node1');receive('node3','paused')
        until(lambda rows:rows[2]['phase']=='policy',50)
        order('node3','policy-off');receive('node3','resumed')
        until(lambda rows:rows[2]['phase']=='listening' and rows[2]['count']==2,180 if bridges else 85)
        if bridges:
            order('node3','verify-bridge','node1')
            result['resumedHop']=receive('node3','verified')['transport']
            assert result['resumedHop'] in ('obfs4','snowflake','webtunnel')
        result['bridgePolicyStopAndResume']=True
        if auto or remove:
            order('node1','remove' if remove else 'disable','node2');receive('node1','done')
            def disconnected(rows):
                return (rows[0]['phase']=='listening' and rows[0]['paired']==1 and rows[0]['saved']==1
                    and not rows[0]['linking'] and not rows[0]['disabled']
                    and all(r['count']==2 and r['pending']==0 for r in rows)
                    and all(r['paired']==2 for r in rows[1:]))
            # На удаление и новый вход открываются новые процессы Tor.
            # Для мостов дождаться полного окна проверки отдельной цепочки.
            until(disconnected,180 if bridges else 45)
            order('node1','restart');receive('node1','ready')
            until(disconnected,180 if bridges else 60)
            result['removedAfterRestart' if remove else 'disabledAfterRestart']=True
        for n in nodes:order(n,'finish')
        for n in nodes:receive(n,'finished');guests[n].finish()
        result['locked']=True
        log('complete')
    finally:
        clean=len(guests)==len(nodes)
        for n,g in guests.items():
            try:
                if not g.closed:
                    g.stdin.channel.shutdown_write()
                    g.stdout.channel.settimeout(35)
                    g.stdout.read()
                    g.stdout.channel.recv_exit_status()
                for retry in range(4):
                    try:
                        qa['assert_no_stage_processes'](clients[n],[g.profile,stages[n].directory])
                        g.cleanup_profile()
                        stages[n].cleanup()
                        break
                    except Exception:
                        if retry==3:raise
                        time.sleep(2)
            except Exception:
                clean=False
        for client in reversed(list(clients.values())):client.close()
        result['cleanup']=clean
        scenario=(result.get('sourceOffline') if offline_files else result.get('studioRestored')==list(nodes) if studio_only else
                  bool(result.get('movie')) if movie else result.get('retainedAfterRestart',False))
        result['accepted']=clean and result.get('locked',False) and scenario
        with output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
        if studio_only or attachments or offline_files:assert result['accepted']
        if showcase and result.get('locked'):
            assert result['accepted'] and result['renderedLocalAndRemote' if striped else 'localWithAllOthersOffline' if distributed else 'copyRemoved' if offline else 'cardsDisabledLocally']
    assert result['accepted']
if __name__=='__main__':
    manifest=None
    if '--installed-manifest' in sys.argv[3:]:
        i=sys.argv.index('--installed-manifest')
        manifest=json.loads(Path(sys.argv[i+1]).read_text(encoding='utf-8'))
        del sys.argv[i:i+2]
        assert manifest and manifest['package'] and manifest['entries']
    main(manifest)
