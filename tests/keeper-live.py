"""Дополнение к проверке шести ролей. Только для выделенных тестовых ВМ."""
import asyncio
import json
import os
from pathlib import Path
from types import FunctionType,MethodType

import contact_sync as sync
import keeper_client as keeper


class Offline:
    def link(self,cfg):
        super().link(cfg)
        for k,c in self.clients.items():
            key=bytes.fromhex(self.cfg["mailKey"]) if k==7 and self.cfg.get("rebalance") else os.urandom(32)
            c.mail=sync.Mailbox(Path.cwd()/("test-"+str(k)+".sqlite"),key)
            c.lobby.wake_delivery=lambda who:None
            c.in_tags={}
            c.tokens={}
            c.own_hash=""
            for tag,p in c.auth.items():
                p.update(auth=tag,tx=tag,rx=tag,next=0,last=0,delay=2)
                c.tokens[p["dev"]]=""
            c.network=sync.NetworkInvitations(c)
            c.meeting=sync.Meeting(c)
        return True

    async def enroll(self,k,grant):
        assert k in (1,2,5)
        c=self.clients[k]
        if grant:
            path=Path.cwd()/("setup-"+str(k))
            path.write_text(json.dumps(grant))
            keeper.link(path,self.tags[k],True)
            path.unlink()
        delegates=[tag for j,tag in enumerate(self.tags) if j!=k]
        self.local(k,k,"settings",quota=1024,permanent=True,mode=2,paused=False,
                   background=100,autonomous=True,delegates=delegates)
        await c.copies.keeper.update()
        info=json.loads(self.local(k,k,"usage"))["keeper"]
        assert info["paired"] and info["autonomous"] and info["active"]==7 and info["ready"]>=0
        return dict(role=k,active=info["active"],ready=info["ready"])

    async def learn(self,k,other):
        c=self.clients[k]
        for j in other:
            p=c.peers[self.ids[j]]
            original=c.open_peer
            dial=sync.Sync.open_peer
            c.open_peer=MethodType(FunctionType(dial.__code__,dict(dial.__globals__,PORT=self.routes[j][2])),c)
            try:await c.exchange(p)
            finally:c.open_peer=original
            assert c.mail.get(keeper.SLOT,p["dev"])["inbox"]
        if k in (6,7):
            for j in other:c.peers[self.ids[j]]["route"]=None
        return True

    async def recovered(self):
        # Открываем старый журнал получателя без свежей карточки. Только
        # исходная роль 0 и новая роль 1, пока прежний хранитель выключен.
        assert self.cfg.get("reopen") and set(self.clients)=={7}
        c=self.clients[7]
        sources={}
        for lane,j in enumerate((2,5)):
            p=c.peers[self.ids[j]]
            assert c.mail.get(keeper.SLOT,p["dev"])["inbox"]
            p["route"]=None
            [row]=json.loads(await self.get(7,j,mode="index"))
            assert row["lane"]==lane and row["lanes"]==3
            if lane:assert row["id"]==i and row["header"]==h
            else:i,h=row["id"],row["header"]
            sources[lane]=j
        return await self.download(i,h,sources,3)

    def extra(self):
        # Изолированная четвёртая роль для трёх ВМ. Ключ только этой
        # тестовой TLS-точки и база службы, без журнала и секретов профиля.
        import keeper_service as server
        import shutil
        import time
        assert self.cfg.get("rebalance") and self.n==2
        root=Path.cwd()/"fourth"
        root.mkdir(0o700)
        for f in ("tls.pem","tls.key"):shutil.copyfile(Path.cwd()/f,root/f)
        (root/"publisher").write_bytes(os.urandom(32))
        v=server.Vault(root,32,100)
        c=self.clients[0]
        cfg=dict(address=self.address,pin=c.local_pin)
        req,_=keeper.inbox_request(c.copies,cfg,self.tags,int(time.time())+600)
        v.authorize(**json.loads(json.dumps(req)))
        self.local(0,0,"settings",quota=1024,permanent=True,mode=2,paused=False,background=100)
        rows,_=keeper.snapshot(c.copies.owner)
        [(job,_)]=list(c.copies.keeper.plan(rows,cfg))
        assert job["lane"]==2
        v.begin(job)
        for pos in range(0,self.total,8):
            state=v.append(job["id"],pos,keeper.portion(c.copies.owner,job["id"],pos))
        assert state["ready"]
        v.db.close()
        return True

    async def intake(self,verify):
        c=self.clients[6]
        if not verify:
            for j in (1,5):
                p=c.peers[self.ids[j]]
                assert p["route"] is None
                capacity=await keeper.retrieve(c.copies,p,dict(mode="sixCapacity",target=self.tags[7]))
                assert json.loads(capacity)["room"]>0
                if self.cfg.get("rebalance") and j==5:
                    info=json.loads(await keeper.retrieve(c.copies,p,dict(mode="reserveCapacity",target=self.tags[7])))
                    assert info["permanent"] and info["autonomous"] and info["room"]>0
            return True
        [offer]=json.loads(self.local(6,7,"outbox"))
        sent=c.copies.outgoingBytes
        if self.cfg.get("rebalance"):
            for j in (5,1):
                task=c.copies.keeper
                task.due=0
                task.tick()
                await task.task
                data=await keeper.retrieve(c.copies,c.peers[self.ids[j]],dict(mode="proof",id=offer["id"]))
                assert data.decode()==("standby" if j==5 else offer["hashes"][1])
                assert c.copies.outgoingBytes-sent==(0 if j==5 else self.total*98312)
            return dict(primary=1,standby=5,reservePayload=0,bytes=c.copies.outgoingBytes-sent)
        expected=2*self.total*(98312 if self.cfg.get("three") else 49156)
        # Теряем подтверждение первых восьми блоков. Повторный запуск
        # штатного планировщика должен запросить именно следующую позицию.
        tag=self.tags[5]
        peer=c.peers[self.ids[5]]
        dst=c.mail.get(keeper.SLOT,peer["dev"])
        [(target,job)]=keeper.scheduled(c.copies.owner,{tag})
        assert target==tag
        original=c.read
        interrupted=False
        async def disconnect(reader,**limits):
            nonlocal interrupted
            reply=await original(reader,**limits)
            if reply.get("pos")==8:
                interrupted=True
                raise ConnectionResetError()
            return reply
        c.read=disconnect
        try:
            await keeper.push(c.copies,peer,dst,job)
        except ConnectionResetError:
            assert interrupted
        finally:c.read=original
        assert interrupted
        for _ in range(4):
            task=c.copies.keeper
            task.due=0
            task.tick()
            await task.task
            if c.copies.outgoingBytes-sent>=expected:break
        assert c.copies.outgoingBytes-sent==expected
        for j in (1,5):
            data=await keeper.retrieve(c.copies,c.peers[self.ids[j]],dict(mode="proof",id=offer["id"]))
            assert data.decode()==offer["hashes"][self.members.index(self.tags[j])]
        return dict(confirmed=[1,5],bytes=c.copies.outgoingBytes-sent,lostAckAt=8,noRetransmit=True)

    async def publish(self,k,grant):
        assert self.n==1 and k in (2,3)
        c=self.clients[k]
        path=Path.cwd()/("link-"+str(k))
        path.write_text(json.dumps(grant))
        keeper.link(path,self.tags[k],k==3)
        path.unlink()
        self.local(k,6,"settings",quota=1024,permanent=True,mode=2,paused=False,background=100)
        before=c.copies.outgoingBytes
        status=json.loads(self.local(k,k,"usage"))
        assert status["keeper"]["paired"]
        await c.copies.keeper.update()
        status=json.loads(self.local(k,k,"usage"))
        assert status["keeper"]["ready"]==1
        assert c.copies.keeper.notice(c.peers[self.ids[7]])
        assert c.copies.outgoingBytes-before==self.total*49156
        await c.copies.keeper.update()
        assert c.copies.outgoingBytes-before==self.total*49156
        return dict(role=k,bytes=c.copies.outgoingBytes-before,deduplicated=True,local=k==3)

    async def announce(self):
        c=self.clients[7]
        for j in (2,3):
            p=c.peers[self.ids[j]]
            original=c.open_peer
            dial=sync.Sync.open_peer
            c.open_peer=MethodType(FunctionType(dial.__code__,dict(dial.__globals__,PORT=self.routes[j][2])),c)
            try:await c.exchange(p)
            finally:c.open_peer=original
            assert c.mail.get(keeper.SLOT,p["dev"])
        # Читаем маршруты после повторного открытия зашифрованного журнала.
        key=c.mail.key
        c.mail.db.close()
        c.mail=sync.Mailbox(Path.cwd()/"test-7.sqlite",key)
        for j in (2,3):
            p=c.peers[self.ids[j]]
            assert c.mail.get(keeper.SLOT,p["dev"])
            p["route"]=None
        return True

    async def denied(self):
        c=self.clients[7]
        p=c.peers[self.ids[2]]
        notice=c.mail.get(keeper.SLOT,p["dev"])
        for bad in ("auth","pin"):
            try:
                addr=keeper.address(notice)
                key=keeper.scoped(p["key"],addr[1],p["dev"],c.self_device)
                if bad=="auth":key=os.urandom(32)
                else:addr=(addr[0],"0"*64,addr[2])
                await c.fetch_copy(dict(p,route=addr,key=key),None,None,attachment={"mode":"index"})
            except (ValueError,OSError,asyncio.IncompleteReadError,asyncio.TimeoutError):
                continue
            raise AssertionError("Постороннее устройство получило доступ")
        return True

    async def get(self,k,other,**req):
        selected=(2,5) if self.cfg.get("autonomous") else (2,3)
        if k!=7 or other not in selected:return await super().get(k,other,**req)
        c=self.clients[7]
        assert c.peers[self.ids[other]]["route"] is None
        api=c.copies
        command=dict(op="attachment",issuer=self.ids[other],device=self.ids[other])
        if "span" in req:req["batch"]=1
        reply=await api.command(dict(command,query=req))
        result=bytearray()
        for _ in range(500):
            item=await api.command(dict(command,ticket=reply["ticket"],offset=len(result)))
            if item.get("waiting"):
                await asyncio.sleep(.025)
                continue
            result.extend(sync.binary(item["chunk"]))
            if not item["more"]:return bytes(result)
        raise TimeoutError()
