"""Приёмка автоматического обмена собственных устройств через Tor в трёх ВМ."""
from pathlib import Path
import argparse,json,runpy,time,hashlib
tests=Path(__file__).resolve().parent
lab=runpy.run_path(str(tests/'verify-mailbox-3vm.py'))
qa=lab['qa']
nodes=lab['nodes']

def main(dist,out,installed_manifest=None,linked=False,sections=False,day=False,day_pair=False):
    if day_pair and (not day or linked or installed_manifest):
        raise ValueError("--day-pair requires --day and a candidate build")
    nodes=lab['nodes'][1:] if day_pair else lab['nodes']
    assert __debug__ and not out.exists() and out.parent.resolve()==dist.parent.resolve()==qa['QA'].resolve()
    installed=json.loads(installed_manifest.read_text(encoding='utf-8')) if installed_manifest else None
    if linked:assert installed
    files=lab['build'](dist.resolve(),installed=installed is not None)
    lab['devices'](files)
    h=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](h['MESH'])==h['MESH_SHA']
    cfg=json.loads(h['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    ssh=runpy.run_path(str(h['MESH']))['PinnedSSH']
    checks={}
    report=dict(nodes=nodes,testOnly=True,userProfile=False,installed=installed is not None,accepted=False,
      installedBuild=installed['package'] if installed is not None else None,
      sha256={k:hashlib.sha256(v).hexdigest() for k,v in files.items()},events=[],checks=checks)
    start=time.monotonic()
    def log(value):
        t=round(time.monotonic()-start,1)
        report['events'].append(dict(seconds=t,event=value))
        print(t,value,flush=True)
    clients={};guests={};stages={}
    def receive(n,status):
        # Отказ самой ВМ не должен держать остальные сеансы до общего таймаута стенда.
        guests[n].stdout.channel.settimeout(240 if status in ('visited','ready','request') else 120)
        raw=guests[n].stdout.readline()
        assert raw and len(raw)<220000
        reply=json.loads(raw)
        if reply.get('status')=='failed':
            log([n,reply['phase'],reply['step'],reply['kind'],reply['lines']])
        assert reply.get('status')==status,n+' '+status
        return reply
    def action(n,op,other=None):
        guests[n].send(dict(op=op,peer=devices.get(other)))
        return receive(n,'ready' if op=='restart' else 'done')
    def until(ns,predicate,timeout=320):
        end=time.monotonic()+timeout
        last=None
        while time.monotonic()<end:
            for n in ns:guests[n].send({'op':'check'})
            rows=[receive(n,'state')['state'] for n in ns]
            if rows!=last:
                log([(r['phase'],r['connected'],r['confirmed'],r['errors'],r['marks'],r['custom'],r['contact'],r['vote']) for r in rows])
                last=rows
            if predicate(rows):return
            time.sleep(3)
        raise TimeoutError('No confirmed delivery')
    try:
        for n in nodes:
            via=clients['node1'].get_transport() if n=='node3' and 'node1' in clients and cfg[n].get('privateHost') else None
            client=clients[n]=ssh({**cfg[n],'authTimeout':70,'bannerTimeout':65},via)
            client.get_transport().set_keepalive(15)
            stages[n]=qa['Stage'](n,client,files)
            guests[n]=qa['GeckoGuest'](stages[n],'ubuntu-mailbox-guest.py',installed=installed)
        a,b=nodes[:2]
        req=[receive(n,'request')['request'] for n in nodes]
        guests[a].send({'requests':req[1:],'linked':linked})
        own=receive(a,'saved')
        devices={a:own['device']}
        for i,n in enumerate(nodes[1:]):
            guests[n].send(dict(index=i+2,linked=linked,response=own['replies'][i],id=own['id']))
            devices[n]=receive(n,'saved')['device']
        assert len(set(devices.values()))==len(nodes)
        for n in nodes:receive(n,'ready')
        checks['enrolled']=True;log('two isolated profiles' if day_pair else 'three isolated profiles')
        for n in nodes[1:]:guests[n].send(dict(op='on',peer=devices[a]))
        for n in nodes[1:]:receive(n,'done')
        until(nodes,lambda rows:all(r['marks']==[i+1] and r['enabled']==int(i!=0) and r['vote']==r['contact']==(i==1) for i,r in enumerate(rows)),40)
        checks['consentBothSides']=True
        for n in nodes[1:]:action(a,'on',n)
        if not day_pair:c=nodes[2]
        if linked:
            action(b,'on',c);action(c,'on',b)
        log('armed')
        if day:
            for n in nodes:guests[n].send(dict(op='day'))
            report['day']={n:receive(n,'journey')['result'] for n in nodes}
            expected=['guide','playlist','duplicate','cancelDelete','skipBadTrack','mail',
                      'blockedInternal','cancelVisit','returnToMail','space','bridge']
            assert all(row['actions']==expected and row['clicks']>=23 for row in report['day'].values())
            checks['dayOnTwoDevices' if day_pair else 'dayOnThreeDevices']=True
            log('journeys complete')
        if sections:
            runpy.run_path(str(tests/"platform_gate.py"))["ready"]("tor")
            for i,n in enumerate(nodes):
                guests[n].send(dict(op='sections',offset=i*4))
            visits={n:receive(n,'visited')['rows'] for n in nodes}
            for rows in visits.values():
                names=[name for name,ms in rows]
                assert len(names)==48 and len(set(names))==12 and all(names.count(s)==4 for s in set(names))
            report['visits']=visits
            checks['sectionsDuringSync']=True
            log('sections complete')
        def synced(rows):
            return all(r['phase']=='listening' and r['marks']==list(range(1,len(nodes)+1)) and r['contact'] and r['vote'] and r['confirmed']==r['enabled']>0 and not r['review'] for r in rows)
        until(nodes,synced)
        if day_pair:
            checks['twoWayPair']=True
            action(b,'restart')
            until(nodes,synced)
            guests[b].send(dict(op='day',reopen=True))
            report['reopen']=receive(b,'journey')['result']
            assert 'restore' in report['reopen']['actions']
            checks['localPlaylistAfterRestart']=True
            for n in nodes:guests[n].send({'op':'finish'})
            for n in nodes:receive(n,'finished');guests[n].finish()
            checks['allClosed']=True
            return
        checks['twoWayThreeDevices']=True
        def verify_replica(restart=False):
            wanted=[{1,2,3}]*3
            for _ in range(24):
                for n in nodes:guests[n].send(dict(op='replica'))
                data=[receive(n,'replica')['info'] for n in nodes]
                log(data)
                if all(r['ok'] and r['login'] and r['peers']>=len(expect)-1 and (restart or r['alert']) and r['amber']
                       and r['linked']==2 and r['partCount']==5 and r['shelf'] and r['accent'] and expect.issubset(r['received']) and expect.issubset(r['mail']) and expect.issubset(r['checked']) for r,expect in zip(data,wanted)):
                    if restart and not all(r['alert'] for r in data[:2]):
                        time.sleep(5)
                        continue
                    for n in nodes:guests[n].send(dict(op='dismiss'))
                    for n in nodes:receive(n,'done')
                    return
                time.sleep(5)
            raise AssertionError('device history missing')
        if linked:
            verify_replica()
            checks['chatMailDraftAccentAndAlert']=True
            checks['twoSignedVideoReferencesPerDeviceNoBody']=True
        if installed:
            for n in nodes:guests[n].send(dict(op='showcase'))
            for n in nodes:receive(n,'done')
            checks['signedShowcaseOnAllDevices']=True
            log('signed contact, badge, bio and CID on three devices')
        action(c,'lock')
        checks['lockStoppedWorker']=True
        action(b,'mark')
        # Во время блокировки третьего устройства оно не может подтвердить новый пакет.
        if linked:
            until([a,b],lambda rows:all(r['phase']=='listening' and r['confirmed']>=1 and r['custom']
                                        and not r['errors'] and not r['review'] for r in rows))
        else:
            until([a,b],lambda rows:synced(rows) and all(r['custom'] for r in rows))
        checks['remainingPairWorks']=True
        action(c,'restart')
        until(nodes,lambda rows:synced(rows) and all(r['custom'] for r in rows))
        checks['catchUpAfterRestart']=True
        if day:
            guests[c].send(dict(op='day',reopen=True))
            report['reopen']=receive(c,'journey')['result']
            assert 'restore' in report['reopen']['actions']
            checks['localPlaylistAfterRestart']=True
        if linked:
            verify_replica(True)
            checks['replicaAfterRestart']=True
            checks['animatedLibraryBeforeAndAfterRestart']=True
            checks['allChannelPostsAndFileContentsAfterRestart']=True
        if installed:
            action(c,'showcase')
            checks['showcaseAfterRestart']=True
        for n in nodes:guests[n].send(dict(op='verify'))
        for n in nodes:receive(n,'done')
        checks['contactAndVerifiedVoteOnAllThree']=True
        action(a,'off',c)
        action(a,'restart')
        until([a,b],lambda rows:synced(rows) and rows[0]['enabled']==1 and all(r['custom'] for r in rows))
        checks['disabledAfterRestart']=True
        if linked:
            # The last restart can put a new sign-in notification over the lock button.
            # Acknowledge it with a real click before checking the final lock in every guest.
            for n in nodes:guests[n].send(dict(op='dismiss'))
            for n in nodes:receive(n,'done')
        for n in nodes:guests[n].send({'op':'finish'})
        for n in nodes:receive(n,'finished');guests[n].finish()
        checks['allClosed']=True
    finally:
        clean=len(guests)==len(nodes)
        for n,g in guests.items():
            try:
                if not g.closed:
                    g.stdin.channel.shutdown_write();g.stdout.channel.settimeout(60)
                    g.stdout.read();g.stdout.channel.recv_exit_status()
                for retry in range(4):
                    try:
                        qa['assert_no_stage_processes'](clients[n],[g.profile,stages[n].directory])
                        g.cleanup_profile();stages[n].cleanup()
                        break
                    except Exception:
                        if retry==3:raise
                        time.sleep(2)
            except Exception:
                clean=False
        for client in reversed(list(clients.values())):client.close()
        report['cleanup']=clean
        report['accepted']=clean and checks.get('allClosed',False)
        log(dict(checks=checks,cleanup=clean))
        with out.open('x',encoding='utf-8') as f:json.dump(report,f,indent=2)
        if checks.get('allClosed'):assert clean
    assert report['accepted']

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('dist',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--installed-manifest',type=Path)
    parser.add_argument('--linked',action='store_true')
    parser.add_argument('--day-pair',action='store_true',help="Отдельный прогон на node2 и node3")
    parser.add_argument('--day',action='store_true')
    parser.add_argument('--sections',action='store_true')
    main(**vars(parser.parse_args()))
