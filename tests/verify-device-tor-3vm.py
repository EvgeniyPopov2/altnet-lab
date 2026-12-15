"""Приёмка автоматического обмена собственных устройств через Tor в трёх ВМ."""
from pathlib import Path
import argparse,json,runpy,time,hashlib
tests=Path(__file__).resolve().parent
lab=runpy.run_path(str(tests/'verify-mailbox-3vm.py'))
qa=lab['qa']
nodes=lab['nodes']

def main(dist,out,installed_manifest=None):
    assert __debug__ and not out.exists() and out.parent.resolve()==dist.parent.resolve()==qa['QA'].resolve()
    installed=json.loads(installed_manifest.read_text(encoding='utf-8')) if installed_manifest else None
    files=lab['build'](dist.resolve(),installed=installed is not None)
    lab['devices'](files)
    h=runpy.run_path(str(qa['WORK']/'air-reserve-history/install_release.py'))
    assert qa['sha'](h['MESH'])==h['MESH_SHA']
    cfg=json.loads(h['CONNECTIONS'].read_text(encoding='utf-8-sig'))
    ssh=runpy.run_path(str(h['MESH']))['PinnedSSH']
    checks={}
    report=dict(testOnly=True,userProfile=False,installed=installed is not None,accepted=False,
      installedBuild=installed['package'] if installed is not None else None,
      sha256={k:hashlib.sha256(v).hexdigest() for k,v in files.items()},events=[],checks=checks)
    start=time.monotonic()
    def log(value):
        t=round(time.monotonic()-start,1)
        report['events'].append(dict(seconds=t,event=value))
        print(t,value,flush=True)
    clients={};guests={};stages={}
    def receive(n,status):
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
            via=clients['node1'].get_transport() if n=='node3' and cfg[n].get('privateHost') else None
            client=clients[n]=ssh({**cfg[n],'authTimeout':70,'bannerTimeout':65},via)
            client.get_transport().set_keepalive(15)
            stages[n]=qa['Stage'](n,client,files)
            guests[n]=qa['GeckoGuest'](stages[n],'ubuntu-mailbox-guest.py',installed=installed)
        a,b,c=nodes
        req=[receive(n,'request')['request'] for n in nodes]
        guests[a].send({'requests':req[1:]})
        own=receive(a,'saved')
        devices={a:own['device']}
        for i,n in enumerate([b,c]):
            guests[n].send(dict(index=i+2,response=own['replies'][i],id=own['id']))
            devices[n]=receive(n,'saved')['device']
        assert len(set(devices.values()))==3
        for n in nodes:receive(n,'ready')
        checks['enrolled']=True;log('three isolated profiles')
        for n in [b,c]:guests[n].send(dict(op='on',peer=devices[a]))
        for n in [b,c]:receive(n,'done')
        until(nodes,lambda rows:all(r['marks']==[i+1] and r['enabled']==int(i!=0) and r['vote']==r['contact']==(i==1) for i,r in enumerate(rows)),40)
        checks['consentBothSides']=True
        action(a,'on',b);action(a,'on',c)
        log('armed')
        def synced(rows):
            return all(r['phase']=='listening' and r['marks']==[1,2,3] and r['contact'] and r['vote'] and r['confirmed']==r['enabled']>0 and not r['review'] for r in rows)
        until(nodes,synced)
        checks['twoWayThreeDevices']=True
        if installed:
            for n in nodes:guests[n].send(dict(op='showcase'))
            for n in nodes:receive(n,'done')
            checks['signedShowcaseOnAllDevices']=True
            log('signed contact, badge, bio and CID on three devices')
        action(c,'lock')
        checks['lockStoppedWorker']=True
        action(b,'mark')
        until([a,b],lambda rows:synced(rows) and all(r['custom'] for r in rows))
        checks['remainingPairWorks']=True
        action(c,'restart')
        until(nodes,lambda rows:synced(rows) and all(r['custom'] for r in rows))
        checks['catchUpAfterRestart']=True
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
        for n in nodes:guests[n].send({'op':'finish'})
        for n in nodes:receive(n,'finished');guests[n].finish()
        checks['allClosed']=True
    finally:
        clean=len(guests)==3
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
    assert report['accepted']

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('dist',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--installed-manifest',type=Path)
    main(**vars(parser.parse_args()))
