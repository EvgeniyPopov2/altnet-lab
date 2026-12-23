import {describe,it,expect} from "vitest";
import {DatabaseSync} from "node:sqlite";
import {createHash,randomBytes} from "node:crypto";
import {x25519} from "@noble/curves/ed25519.js";
import {backgroundMailbox,editMailbox} from "../../../browser/tor-browser/native/PasswordRotation.mjs";
import {mailAction,decodeMailbox,encodeMailbox} from "../../../browser/tor-browser/native/TorMailbox.mjs";
import {emptyRooms,applyEdit,hosted,snapshotFor} from "../src/core/communities/rooms";
import {groupCommand,createAccount,roomExchange,invitation,lockAccount,openAccountData,openReputationData,sealAccountData,
  sealReputationData,unlockAccount} from "../src/core/identity/account.ts";
import {approveEnrollment,createEnrollment,finishEnrollment,renameAccount,reopenEditedAccount} from "../src/core/identity/account.ts";
import {readBook} from "../src/core/identity/accountService.ts";
import {rotateStoredPassword,editStoredAccount,openStoredTorSession} from "../../../browser/tor-browser/native/PasswordRotation.mjs";
import {createEncryptedTorTable,sealTorState,openTorReader,MAILBOX_BYTES} from "../../../browser/tor-browser/native/EncryptedTorTable.experimental.mjs";
import {identifyFullNativeAccount} from "../../../browser/tor-browser/native/AccountFullVerifier.experimental.ts";

const original="test-account-alpha-01",replacement="test-account-beta-02";
const answers={current:original,new:replacement,confirm:replacement};
const testBytes=new TextEncoder().encode("test-only-onion-secret");
async function fixture(test,hasSecret=true) {
  const sql=new DatabaseSync(":memory:");
  const own=await createAccount({password:original,name:"Север",callsign:"Линия",deviceName:"Лаборатория"});
  const friend=await createAccount({password:original,name:"Юг",callsign:"Маяк",deviceName:"Контакт"});
  try {
    sql.exec(`CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT);
      CREATE TABLE tor_secret_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,opaque TEXT);
      CREATE TABLE tor_anchor_v1(slot INTEGER PRIMARY KEY,counter INTEGER,digest TEXT)`);
    const book=JSON.stringify({anon:[{token:invitation(friend.session,"anon"),removed:false}],fast:[]});
    const reputation=JSON.stringify({reputation:{anon:[{kind:"person",id:friend.session.personas.anon.id,mark:"trusted",label:"Юг"}],fast:[]}});
    sql.prepare("INSERT INTO account_v1 VALUES(1,1,?,?,?)").run(
      own.vault,await sealAccountData(own.session,book),hasSecret?await sealReputationData(own.session,reputation):null);
    const raw={
      readAccount:()=>sql.prepare("SELECT revision,vault,book,reputation FROM account_v1").get(),
      readSecret:()=>sql.prepare("SELECT revision,vault,opaque FROM tor_secret_v1").get()??null,
      readAnchor:()=>sql.prepare("SELECT counter,digest FROM tor_anchor_v1").get()??null,
      writeSecret:r=>sql.prepare("INSERT INTO tor_secret_v1 VALUES(1,?,?,?)").run(r.revision,r.vault,r.opaque),
      writeAnchor:r=>sql.prepare("INSERT INTO tor_anchor_v1 VALUES(1,?,?)").run(r.counter,r.digest),
      transaction:f=>{sql.exec("BEGIN IMMEDIATE");try{const value=f();sql.exec("COMMIT");return value;}catch(e){sql.exec("ROLLBACK");throw e;}},
    };
    const table=createEncryptedTorTable({db:raw,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
    if(hasSecret)await table.store(await table.unlock(original),original,testBytes);
    const db={
      tableExists:name=>!!sql.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?").get(name),
      executeSimpleSQL:text=>sql.exec(text),
      createStatement(text){
        const q=sql.prepare(text);let rows;
        return {params:{},execute(){db.affectedRows=Number(q.run(this.params).changes);db.after?.(text);},
          executeStep(){rows??=q.all();this.row=rows.shift();return !!this.row;},finalize(){}};
      },
    };
    const state=()=>[raw.readAccount(),raw.readSecret(),raw.readAnchor()];
    const rotate=(extra={})=>rotateStoredPassword({db,expected:1,ask:stage=>answers[stage],
      guard:()=>{},failedRollback:()=>{throw Error("rollback failed");},...extra});
    const edit=(data,extra={})=>editStoredAccount({db,expected:raw.readAccount().revision,guard:()=>{},ask:()=>original,
      failedRollback:()=>{throw Error("rollback failed");},profile:"anon",action:JSON.stringify({profile:"anon",...data}),
      identityChanged:()=>{},...extra});
    await test({rotate,db,sql,table,book,reputation,own,state,friend,edit});
  }finally{lockAccount(own.session);lockAccount(friend.session);sql.close();}
}

async function verifySecret(table,password=original) {
  const bytes=await table.read(await table.unlock(password),password);
  try {expect(bytes).toEqual(testBytes);} finally {bytes.fill(0);}
}
function endpoint(){
  const pub=randomBytes(32),v=Buffer.of(3),key=randomBytes(32);
  const checksum=createHash("sha3-256").update(".onion checksum").update(pub).update(v).digest().subarray(0,2);
  const bits=[...Buffer.concat([pub,checksum,v])].map(b=>b.toString(2).padStart(8,"0")).join("");
  return {host:bits.match(/.{5}/g).map(x=>"abcdefghijklmnopqrstuvwxyz234567"[parseInt(x,2)]).join("")+".onion",
    cert:randomBytes(210).toString("base64url"),key:"only-test",tls:"only-test",auth:{
      privateKey:key.toString("base64url"),publicKey:Buffer.from(x25519.getPublicKey(key)).toString("base64url")}};
}
describe("Почтовый ящик Tor",()=>{
  it("сохраняет книгу маршрутов свыше 64 КиБ после расширения и смены пароля",async()=>{
    await fixture(async ({sql,table,rotate,state})=>{
      const [row,secret,anchor]=state(),identity=await identifyFullNativeAccount(row.vault,original);
      const old=await openTorReader(row,secret,anchor,identity,original);
      const peers=Array.from({length:64},(_,i)=>({issuer:i.toString(16).padStart(64,"0"),
        device:"a".repeat(64),jobs:[],offer:"A".repeat(8200),remote:"B".repeat(8200)}));
      const data=encodeMailbox({v:2,peers,entries:[]});
      expect(data.length).toBeGreaterThan(65536);
      const saved=await old.prepare(row,data);
      old.close();saved.reader.close();
      sql.prepare("UPDATE tor_secret_v1 SET opaque=?").run(saved.secret.opaque);
      sql.prepare("UPDATE tor_anchor_v1 SET counter=?,digest=?").run(saved.anchor.counter,saved.anchor.digest);
      expect(await rotate()).toBe("changed");
      expect(await table.unlock(original)).toBeNull();
      const reopened=await table.read(await table.unlock(replacement),replacement);
      try{expect(decodeMailbox(reopened).peers).toEqual(peers);}finally{reopened.fill(0);}
    });
  },30000);
  it("ограничивает размер зашифрованной книги и по-прежнему проверяет отдельный код",async()=>{
    const row={revision:1,vault:"local-test"},id="fixture";
    const bytes=new Uint8Array(MAILBOX_BYTES);
    const saved=await sealTorState(row,id,original,bytes);
    const reader=await openTorReader(row,saved.secret,saved.anchor,id,original);
    expect((await reader.read()).byteLength).toBe(MAILBOX_BYTES);
    await expect(reader.prepare(row,new Uint8Array(MAILBOX_BYTES+1))).rejects.toThrow();
    reader.close();
    expect(()=>encodeMailbox({v:2,entries:["x".repeat(MAILBOX_BYTES)],peers:[]})).toThrow();
    expect(()=>mailAction(JSON.stringify({profile:"anon",op:"accept",issuer:"a".repeat(64),
      device:"b".repeat(64),code:"alt-anon-mailbox-intro-v2."+"x".repeat(65536)}))).toThrow();
  },30000);
  it("собственная пара требует подтверждения, откатывает ошибку диска и теряет маршрут после отзыва",async()=>{
    await fixture(async({own,sql,reputation,state,db,edit,friend})=>{
      const req=await createEnrollment({password:original,deviceName:"Станция"});
      const primary=await approveEnrollment(own.session,req.request,req.pairingCode);
      const other=await finishEnrollment(req.pending,original,primary.response,own.session.personas.fast.id);
      const issuer=primary.session.personas.anon.id,device=other.session.deviceIds.anon;
      let session;
      try{
        sql.prepare("UPDATE account_v1 SET vault=?,reputation=?").run(primary.vault,await sealReputationData(primary.session,reputation));
        const resume=v=>{session=v;};
        const enable=(fields={},password=original)=>editMailbox({db,expected:state()[0].revision,
          guard:()=>{},failedRollback:()=>{throw Error("rollback");},ask:()=>password,resume,
          action:JSON.stringify({profile:"anon",op:"deviceOn",issuer,device,...fields})});
        const before=state();
        expect(await enable({},null)).toBe("cancelled");
        expect(await enable({profile:"fast"})).toBe("invalid");
        expect(await enable({device:friend.session.deviceIds.anon})).toBe("invalid");
        expect(await enable({issuer:friend.session.personas.anon.id})).toBe("invalid");
        expect(await enable({url:"unexpected"})).toBe("invalid");
        expect(state()).toEqual(before);
        expect(await enable()).toBe("unchanged");
        const box=backgroundMailbox(session);
        const snapshot=await box.routes(()=>{});
        expect(snapshot.replicaScope).toBe(box.replicaScope);
        expect(snapshot.routes).toHaveLength(1);
        expect(snapshot.routes[0].deviceSync).toBe(true);
        const initial=state();
        const tick=(token=null,known=null)=>box.device(0,token,known,()=>{},()=>{throw Error("rollback");});
        await expect(tick("alt-device-sync-v2.invalid")).rejects.toThrow();
        expect(state()).toEqual(initial);
        db.after=text=>{if(text.startsWith("UPDATE tor_anchor_v1"))throw Error("disk");};
        await expect(tick()).rejects.toThrow("disk");
        expect(state()).toEqual(initial);
        db.after=undefined;
        const next=await tick();
        expect(next.packet).toMatch(/^alt-device-sync-v2\./);
        expect(state()[0].revision).toBe(initial[0].revision+1);
        expect(state()[1].revision).toBe(state()[0].revision);
        expect(state()[2].counter).toBe(initial[2].counter+1);
        const stored=state();
        expect((await tick(null,next.version)).packet).toBeNull();
        expect(state()).toEqual(stored);
        await session.close();
        await expect(tick()).rejects.toThrow();
        expect(await edit({op:"revoke",id:device},{resume})).toBe("changed");
        expect((await backgroundMailbox(session).routes(()=>{})).routes).toEqual([]);
        await session.close();
        expect(await enable()).toBe("invalid");
      }finally{await session?.close();lockAccount(primary.session);lockAccount(other.session);}
    },false);
  },30000);
  it("при блокировке контакта отменяет незавершённую встречу и не возобновляет её при снятии отметки",async()=>{
    await fixture(async({own,friend,sql,reputation,db,state,edit})=>{
      sql.prepare("UPDATE account_v1 SET reputation=?").run(await sealReputationData(own.session,reputation));
      const issuer=friend.session.personas.anon.id,device=friend.session.deviceIds.anon;
      let session;
      const resume=v=>{session=v;};
      const allow=ask=>editMailbox({db,expected:state()[0].revision,guard:()=>{},failedRollback:()=>{throw Error();},
        ask,generate:endpoint,resume,action:JSON.stringify({profile:"anon",op:"auto",issuer,device})});
      const before=state();
      expect(await allow(()=>null)).toBe("cancelled");
      expect(state()).toEqual(before);
      expect(await allow(()=>original)).toBe("unchanged");
      const snapshot=()=>backgroundMailbox(session).routes(()=>{});
      expect((await snapshot()).routes[0].meet).toBeDefined();
      await session.close();
      const mark={op:"mark",kind:"person",id:issuer,label:"Юг"};
      expect(await edit({...mark,mark:"blocked"},{resume})).toBe("changed");
      const blocked=await snapshot();
      expect(blocked.routes).toEqual([]);
      expect(blocked.peers[0].meeting).toBeUndefined();
      expect(blocked.peers[0].offer).toBeUndefined();
      expect(blocked.peers[0].local).toBeUndefined();
      await session.close();
      expect(await allow(()=>original)).toBe("invalid");
      expect(await edit({...mark,mark:null},{resume})).toBe("changed");
      expect((await snapshot()).routes).toEqual([]);
      await session.close();
    },false);
  },30000);
  it("отвергает произвольный адрес, чужой профиль, поля сверх разрешённых и лишние команды",()=>{
    const base={op:"offer",profile:"anon",issuer:"a".repeat(64),device:"b".repeat(64)};
    for(const invalid of [{host:"localhost"},{profile:"fast"},{op:"export"},{device:""},{op:"accept",code:"url"}])
      expect(()=>mailAction(JSON.stringify({...base,...invalid}))).toThrow();
  });
  async function prepareContactPair(a,b,extra){
      for(const [self,peer] of [[a,b],[b,a]]){
        const contacts={anon:[peer,extra].filter(Boolean).map(p=>({token:invitation(p.own.session,"anon"),removed:false})),fast:[]};
        const marks={reputation:{anon:[{kind:"person",id:"a".repeat(64),mark:"trusted",label:"Только мне"}],fast:[]}};
        self.sql.prepare("UPDATE account_v1 SET book=?,reputation=?").run(
          await sealAccountData(self.own.session,JSON.stringify(contacts)),await sealReputationData(self.own.session,JSON.stringify(marks)));
        self.peer={issuer:peer.own.session.personas.anon.id,device:peer.own.session.deviceIds.anon};
        self.action=async(op,opts={})=>{
          if(self.vault)await self.vault.close();
          return editMailbox({db:self.db,expected:self.state()[0].revision,
            guard:()=>{},failedRollback:()=>{throw Error();},ask:()=>original,generate:endpoint,
            action:JSON.stringify({profile:"anon",op,...self.peer,...opts}),resume:v=>{self.vault=v;}});
        };
        self.routes=()=>backgroundMailbox(self.vault).routes(()=>{});
        self.receive=(event,guard=()=>{})=>backgroundMailbox(self.vault).apply(event,guard,()=>{throw Error();});
      }
  }
  it("разрешает хранение через Tor только для пары и каналов из последней версии владельца",async()=>{
    await fixture(async owner=>fixture(async a=>fixture(async b=>{
      const tag="c123456789012345",cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      const changed=await renameAccount(owner.own.session,{name:"Карта",callsign:"Комета",profile:"anon",
        showcase:{glyph:"comet",palette:"frost",bio:"Атлас",items:[{cid,title:"#"+tag+" ◈1a Свет"}]}});
      owner.sql.prepare("UPDATE account_v1 SET vault=?").run(changed.vault);
      lockAccount(owner.own.session);
      owner.own.session=changed.session;
      for(const [peer,other] of [[owner,b],[b,owner]]){
        await prepareContactPair(a,peer,other);
        const first=await a.action("offer"),reply=await peer.action("offer");
        await a.action("accept",{code:reply});
        await peer.action("accept",{code:first});
        expect(await a.action("cardsOn")).toBe("unchanged");
      }
      const root={id:changed.session.personas.anon.id,device:changed.session.deviceIds.anon};
      const link={id:a.peer.issuer,device:a.peer.device,epoch:2,channels:[1],chat:0};
      const board=(seq,links)=>roomExchange(changed.session,"anon",a.own.session.personas.anon,a.own.session.deviceIds.anon,true,{
        kind:"board",seq,epoch:1,role:"writer",tag,chat:0,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],links,
      });
      const packet=(seq,extra={})=>roomExchange(a.own.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"mirror",root,tag,seq,epoch:1,target:2,ack:0,entries:[],boxes:[],ask:0,after:0,answer:0,copies:[],more:false,...extra,
      });
      const event=(token,type="channel",index=1)=>({type,index,token,hash:createHash("sha256").update(token).digest("hex")});
      const start=await packet(10);
      const queue=chat=>a.action("queue",{kind:"community",id:tag,packet:start,chat});
      expect(await queue("on")).toBe("invalid");
      expect(await queue("mirror")).toBe("invalid");
      await a.action("cardsOn");
      await a.receive(event(await board(3,[link]),"incoming",0));
      expect(await queue("mirror")).toBe("unchanged");
      await a.receive({type:"saved",index:1,hash:event(start).hash});
      const data={entries:[{id:1,channel:1,text:"Свет"}],boxes:["box"]};
      await expect(a.receive(event(await packet(11,{target:3})))).rejects.toThrow();
      await expect(a.receive(event(await packet(11,{...data,entries:[{...data.entries[0],channel:2}]})))).rejects.toThrow();
      expect(await a.receive(event(await packet(11,data)))).toBe("channel");
      expect((await a.routes()).routes.flatMap(r=>r.jobs)).toHaveLength(1);
      await a.receive(event(await board(4,[]),"incoming",0));
      expect((await a.routes()).routes.flatMap(r=>r.jobs)).toEqual([]);
      await expect(a.receive(event(await packet(12,data)))).rejects.toThrow();

      // В закрытой группе хранилище видит только разрешённую часть.
      // Все остальные операции получит владелец во внутреннем конверте.
      const permit={revision:5,allow:["post","vote"],until:0};
      const snapshot=seq=>roomExchange(changed.session,"anon",a.own.session.personas.anon,a.own.session.deviceIds.anon,true,{
        kind:"board",seq,epoch:1,role:"writer",tag,chat:0,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],
        group:{name:"Горы",icon:1,about:""},links:[{...link,access:permit}],access:permit,expires:seq+48*3600000,
      });
      const now=Date.now();
      await a.receive(event(await snapshot(now-49*3600000),"incoming",0));
      expect(await queue("mirror")).toBe("invalid");
      // Стенд закрывает старый сеанс перед ручной операцией. После отказа снова открываем его явно.
      expect(backgroundMailbox(a.vault)).toBeUndefined();
      expect(await a.action("cardsOn")).toBe("unchanged");
      await a.receive(event(await snapshot(now),"incoming",0));
      expect(await queue("mirror")).toBe("unchanged");
      await a.receive({type:"saved",index:1,hash:event(start).hash});
      const vote={id:6,channel:1,text:"Действие",policy:5,move:{kind:"vote",id:1,choices:[0]}};
      const token=await roomExchange(a.own.session,"anon",changed.session.personas.anon,root.device,true,{
        kind:"chat",tag,epoch:1,seq:6,entries:[vote],after:0,
      });
      const parcel={after:0,upto:6,token};
      await expect(a.receive(event(await packet(13,{...data,parcel})))).rejects.toThrow();
      await expect(packet(13,{entries:[vote],boxes:["box"],parcel})).rejects.toThrow();
      const sealed=await packet(13,{parcel});
      expect(await a.receive(event(sealed))).toBe("channel");
      expect((await a.routes()).routes.flatMap(r=>r.jobs).map(j=>j.token)).toEqual([sealed]);
      await a.receive(event(await board(now+1,[]),"incoming",0));
      expect((await a.routes()).routes.flatMap(r=>r.jobs)).toEqual([]);
      // Сервер получает только конверт назначенного участника. После
      // отзыва автономного допуска Tor должен убрать и ранее созданную задачу.
      const serverBoard=(seq,duty)=>roomExchange(changed.session,"anon",a.own.session.personas.anon,a.own.session.deviceIds.anon,true,{
        kind:"board",seq,role:"writer",tag,epoch:1,chat:0,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],links:[link],
        portal:{rev:now,look:{about:"",rules:"",tone:0,mood:0},until:0,allow:["post"],categories:[],badges:[],targets:[],events:[],
          routes:[{channel:1,category:0,post:true,files:false,slow:0,next:0}],
          ...(duty?{duty:{expires:seq+48*3600000,grants:[{actor:2,mute:true,erase:false,targets:[1]}]}}:{})}
      });
      const author={id:link.id,device:link.device};
      const makeChat=body=>roomExchange(a.own.session,"anon",changed.session.personas.anon,root.device,true,{
        kind:"chat",tag,epoch:1,seq:now+5,entries:[],...body,
      });
      await a.receive(event(await serverBoard(now+2,true),"incoming",0));
      const hello=await makeChat({seq:now+3});
      expect(await a.action("queue",{issuer:root.id,device:root.device,kind:"community",id:tag,packet:hello,chat:"on"})).toBe("unchanged");
      await a.receive({type:"saved",index:0,hash:event(hello).hash});
      const decision={id:now+4,channel:1,text:"Действие",policy:now,
        srv:{type:"patrol",act:"mute",subject:1,id:0,end:now+60000}};
      const signed=await roomExchange(b.own.session,"anon",changed.session.personas.anon,root.device,true,{
        kind:"chat",tag,epoch:2,seq:decision.id,entries:[decision],after:0,
      });
      const relay=who=>makeChat({relay:{author:who,parcel:{after:0,upto:decision.id,token:signed}}});
      await expect(a.receive(event(await relay(root),"channel",0))).rejects.toThrow();
      const valid=await relay(author);
      expect(await a.receive(event(valid,"channel",0))).toBe("channel");
      expect((await a.routes()).routes.flatMap(r=>r.jobs).map(j=>j.token)).toContain(valid);
      await a.receive(event(await serverBoard(now+6,false),"incoming",0));
      expect((await a.routes()).routes.flatMap(r=>r.jobs).map(j=>j.token)).not.toContain(valid);
      await expect(a.receive(event(await relay(author),"channel",0))).rejects.toThrow();
      for(const guest of [a,b,owner])await guest.vault.close();
    },false),false),false);
  },60000);
  it("Tor сверяет каждое действие читателя с последней версией прав и встречи",async()=>{
    await fixture(async a=>fixture(async b=>{
      const tag="c123456789012345",cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      const changed=await renameAccount(a.own.session,{name:"Карта",callsign:"Комета",profile:"anon",
        showcase:{glyph:"comet",palette:"frost",bio:"Атлас",items:[{cid,title:"#"+tag+" ◈1a Свет"}]}});
      a.sql.prepare("UPDATE account_v1 SET vault=?").run(changed.vault);
      lockAccount(a.own.session);a.own.session=changed.session;
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});await b.action("accept",{code:codeA});
      for(const x of [a,b])expect(await x.action("cardsOn")).toBe("unchanged");
      const now=Date.now();
      const board=(seq,rev,version)=>roomExchange(a.own.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"board",seq,role:"reader",tag,epoch:1,chat:0,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],
        portal:{rev,look:{about:"",rules:"",tone:0,mood:0},until:0,allow:[],categories:[],badges:[],targets:[],
          routes:[{channel:1,category:0,post:false,files:false,slow:0,next:0}],
          events:[{id:2,version,channel:1,title:"Сбор",detail:"",kind:0,start:now+60000,duration:20,going:false,count:0,manage:false,cancelled:false}]}});
      const packet=(seq,policy,version)=>roomExchange(b.own.session,"anon",a.own.session.personas.anon,b.peer.device,true,{
        kind:"chat",tag,epoch:1,seq,entries:seq===1?[]:[{id:seq,channel:1,policy,
          ...(version?{text:"Действие",srv:{type:"rsvp",id:2,version,going:true}}:{text:"Публикация"})}]});
      const incoming=(token,type="incoming")=>({type,index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      await b.receive(incoming(await board(3,3,2)));
      const hello=await packet(1);
      expect(await b.action("queue",{kind:"community",id:tag,packet:hello,chat:"on"})).toBe("unchanged");
      await b.receive({type:"saved",index:0,hash:incoming(hello).hash});
      await expect(b.receive(incoming(await packet(4,3),"channel"))).rejects.toThrow();
      const response=await packet(5,3,2);
      expect(await b.receive(incoming(response,"channel"))).toBe("channel");
      await b.receive({type:"saved",index:0,hash:incoming(response).hash});
      await b.receive(incoming(await board(6,6,6)));
      await expect(b.receive(incoming(await packet(7,3,6),"channel"))).rejects.toThrow();
      await expect(b.receive(incoming(await packet(8,6,2),"channel"))).rejects.toThrow();
      expect(await b.receive(incoming(await packet(9,6,6),"channel"))).toBe("channel");
      await a.vault.close();await b.vault.close();
    },false),false);
  },60000);
  it("закрытая группа Tor требует подписанного приглашения и согласия на автодоставку",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});await b.action("accept",{code:codeA});
      for(const x of [a,b])expect(await x.action("cardsOn")).toBe("unchanged");
      const tag="c123456789012345",group={name:"Горы",icon:1,about:""};
      const board=(seq,role="writer")=>roomExchange(a.own.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"board",seq,epoch:role==="writer"?1:seq,role,tag,group,posts:[],channels:role==="removed"?[]:[{name:"Общий",id:1,min:"reader"}],
        ...(role==="removed"?{}:{chat:0}),
      });
      const packet=(seq,quit=false)=>roomExchange(b.own.session,"anon",a.own.session.personas.anon,b.peer.device,true,{
        kind:"chat",tag,seq,epoch:1,...(quit?{quit:true}:{}),
        entries:seq===1||quit?[]:[{id:seq,text:"Действие",channel:1,move:{kind:"vote",id:1,choices:[0]}}],
      });
      const event=(token,type="incoming")=>({type,index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const queue=(x,token,on=true)=>x.action("queue",{kind:"community",id:tag,packet:token,...(on?{chat:"on"}:{})});
      const now=Date.now();
      const sealed=await roomExchange(a.own.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"ticket",seq:now,epoch:now,tag,name:"Горы",role:"writer",expires:now+60000,nonce:crypto.randomUUID(),
      });
      const attempt=epoch=>roomExchange(b.own.session,"anon",a.own.session.personas.anon,b.peer.device,true,{
        kind:"chat",tag,seq:now+1,epoch,entries:[],claim:sealed,
      });
      const request=await attempt(now);
      expect(await queue(b,request)).toBe("invalid");
      expect(await queue(b,await attempt(now+1),false)).toBe("invalid");
      expect(await queue(b,request,false)).toBe("unchanged");
      expect((await b.routes()).routes[0].jobs[0].token).toBe(request);
      const greeting=await packet(1),invite=await board(1);
      expect(await queue(b,greeting)).toBe("invalid");
      expect(await queue(a,invite)).toBe("unchanged");
      expect((await a.routes()).routes[0].jobs[0].token).toBe(invite);
      await b.action("cardsOn");
      expect(await b.receive(event(invite))).toEqual({letters:[invite]});
      await expect(b.receive(event(greeting,"channel"))).rejects.toThrow();
      expect(await queue(b,greeting)).toBe("unchanged");
      await b.receive({type:"saved",index:0,hash:event(greeting).hash});
      const vote=await packet(2);
      expect(await b.receive(event(vote,"channel"))).toBe("channel");
      expect((await b.routes()).routes[0].jobs[0].token).toBe(vote);
      await expect(b.receive(event(await packet(3,true),"channel"))).rejects.toThrow();
      expect(await queue(b,await packet(3,true),false)).toBe("unchanged");
      await b.receive(event(await board(4,"removed")));
      expect((await b.routes()).routes[0].jobs).toEqual([]);
      expect(await queue(b,vote)).toBe("invalid");
      await b.action("cardsOn");
      const reader=await roomExchange(a.own.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"board",seq:now,epoch:now,role:"reader",tag,group,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],
        access:{revision:1,allow:[],until:0},chat:0,expires:now+48*3600000,
      });
      await b.receive(event(reader));
      const sendAsReader=(seq,entries)=>roomExchange(b.own.session,"anon",a.own.session.personas.anon,b.peer.device,true,{
        kind:"chat",tag,seq,epoch:now,entries,
      });
      const grant=await sendAsReader(now+1,[]);
      expect(await queue(b,grant)).toBe("unchanged");
      await b.receive({type:"saved",index:0,hash:event(grant).hash});
      const entry={id:now+2,text:"Действие",policy:1,channel:1};
      const submit=async e=>b.receive(event(await sendAsReader(entry.id,[{...entry,...e}]),"channel"));
      await expect(submit({text:"Не разрешено"})).rejects.toThrow();
      await expect(submit({control:{kind:"admit",id:1,revision:1,accept:true}})).rejects.toThrow();
      expect(await submit({control:{kind:"report",id:1,reason:"spam"}})).toBe("channel");
      await a.vault.close();await b.vault?.close();
    },false),false);
  },60000);
  it("подтверждает часть резерва в Tor только по активному разрешению и точной версии",async()=>{
    await fixture(async a=>fixture(async b=>fixture(async extra=>{
      await prepareContactPair(a,b,extra);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});await b.action("accept",{code:codeA});
      for(const x of [a,b])await x.action("cardsOn");
      const tag="c123456789012345",group={name:"Резерв",icon:1,about:""};
      const person=x=>x.own.session.personas.anon;
      const peer=x=>({id:person(x).id,device:x.own.session.deviceIds.anon});
      const view=x=>({...person(x),deviceId:peer(x).device,primary:true,contacts:[a,b,extra].filter(n=>n!==x).map(person)});
      let state=applyEdit(emptyRooms(),view(a),tag,{op:"group",group,create:true});
      const command=async cmd=>{
        state=(await groupCommand(a.own.session,"anon",view(a),state,{...cmd,tag,version:hosted(state,tag).seq},
          p=>[b,extra].map(person).find(c=>c.id===p.id))).state;
      };
      for(const member of [b,extra])state=applyEdit(state,view(a),tag,{op:"grant",peer:peer(member),role:"moderator"});
      await command({op:"council",members:[peer(extra),peer(b)]});
      const seal=(x,y,p)=>roomExchange(x.own.session,"anon",person(y),peer(y).device,true,p);
      const event=(token,type="incoming")=>({type,index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const enable=async (x,packet)=>{
        expect(await x.action("queue",{kind:"community",id:tag,packet,chat:"on"})).toBe("unchanged");
        await x.receive({type:"saved",index:0,hash:event(packet).hash});
      };
      const before=snapshotFor(hosted(state,tag),peer(b));
      const first=await seal(a,b,before);
      await enable(a,first);await b.receive(event(first));
      await command({op:"archive"});
      const board=snapshotFor(hosted(state,tag),peer(b));
      expect(board.part.unlock).toBeTruthy();
      const token=await seal(a,b,board);
      expect(await a.receive(event(token,"channel"))).toBe("channel");
      await b.receive(event(token));
      const chat={kind:"chat",tag,epoch:board.epoch,seq:Date.now(),entries:[]};
      const ack=async end=>event(await seal(b,a,{...chat,seq:chat.seq+1,stored:{hash:board.stamp.hash,end}}),"channel");
      const answer=await ack(board.part.data.length);
      await expect(b.receive(answer)).rejects.toThrow();
      await enable(b,await seal(b,a,chat));
      await expect(b.receive(await ack(board.part.data.length-1))).rejects.toThrow();
      expect(await b.receive(answer)).toBe("channel");
      await a.vault.close();await b.vault.close();
    },false),false),false);
  },60000);
  it("подпись совета требует явной отправки и не вытесняет сообщения группы из очереди Tor",async()=>{
    await fixture(async a=>fixture(async b=>fixture(async extra=>{
      await prepareContactPair(a,b,extra);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});await b.action("accept",{code:codeA});
      for(const x of [a,b])await x.action("cardsOn");
      const tag="c123456789012345",group={name:"Совет",icon:1,about:""};
      const person=x=>x.own.session.personas.anon;
      const peer=x=>({id:person(x).id,device:x.own.session.deviceIds.anon});
      const view=x=>({...person(x),deviceId:peer(x).device,primary:true,contacts:[a,b,extra].filter(n=>n!==x).map(person)});
      const act=(x,state,cmd)=>groupCommand(x.own.session,"anon",view(x),state,cmd,p=>[a,b,extra].map(person).find(c=>c.id===p.id));
      let state=applyEdit(emptyRooms(),view(a),tag,{op:"group",group,create:true});
      for(const member of [b,extra])state=applyEdit(state,view(a),tag,{op:"grant",peer:peer(member),role:"moderator"});
      state=(await act(a,state,{op:"council",tag,version:hosted(state,tag).seq,members:[peer(b),peer(extra)]})).state;
      state=applyEdit(state,view(a),tag,{op:"guard",strict:true});
      const board=snapshotFor(hosted(state,tag),peer(b));
      const seal=(x,y,p)=>roomExchange(x.own.session,"anon",person(y),peer(y).device,true,p);
      const incoming=token=>({type:"incoming",index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const envelope=await seal(a,b,board);
      await b.receive(incoming(envelope));
      const {receiveBoard}=await import("../src/core/communities/succession");
      const {enrollGroup}=await import("../src/core/communities/groups");
      const s=enrollGroup(await receiveBoard(emptyRooms(),"anon",view(b),peer(a),board),peer(a),tag,board.epoch,true);
      const choice=await act(b,s,{op:"voteCouncil",root:peer(a),tag,version:board.seq,decision:board.council.seat.motion.id,yes:true});
      const packet=await seal(b,a,choice.ballot),chat=await seal(b,a,{kind:"chat",tag,epoch:board.epoch,seq:Date.now(),entries:[]});
      const send=(packet,auto)=>b.action("queue",{kind:"community",id:tag,packet,...(auto?{chat:"on"}:{})});
      expect(await send(chat,true)).toBe("unchanged");
      expect(await send(packet,true)).toBe("invalid");
      expect(await send(packet,false)).toBe("unchanged");
      expect((await b.routes()).routes[0].jobs.map(j=>j.token)).toEqual([chat,packet]);
      expect(await a.receive(incoming(packet))).toEqual({letters:[packet]});
      await a.vault.close();await b.vault.close();
    },false),false),false);
  },60000);
  it("передача группы через Tor требует отдельного действия даже при работающей автодоставке",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});await b.action("accept",{code:codeA});
      for(const x of [a,b])await x.action("cardsOn");
      const tag="c123456789012345",group={name:"Горы",icon:1,about:""};
      const s=a.own.session,other=b.own.session.personas.anon;
      const owner={...s.personas.anon,deviceId:s.deviceIds.anon,primary:true,contacts:[other]};
      const peer={id:other.id,device:a.peer.device};
      let state=applyEdit(emptyRooms(),owner,tag,{op:"group",group,create:true});
      state=applyEdit(state,owner,tag,{op:"grant",peer,role:"moderator"});
      const board=()=>roomExchange(s,"anon",other,peer.device,true,snapshotFor(hosted(state,tag),peer));
      const event=(token,type="incoming")=>({type,index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const send=(packet,auto)=>a.action("queue",{kind:"community",id:tag,packet,...(auto?{chat:"on"}:{})});
      const normal=await board();
      expect(await send(normal,true)).toBe("unchanged");
      await a.receive({type:"saved",index:0,hash:event(normal).hash});
      state=(await groupCommand(s,"anon",owner,state,{op:"handoff",tag,target:peer,mode:"shift",version:hosted(state,tag).seq},()=>other)).state;
      const transfer=await board();
      await expect(a.receive(event(transfer,"channel"))).rejects.toThrow();
      expect(await send(transfer,true)).toBe("invalid");
      expect(await send(transfer,false)).toBe("unchanged");
      expect(await b.receive(event(transfer))).toEqual({letters:[transfer]});
      await a.vault.close();await b.vault.close();
    },false),false);
  },60000);
  it("отделяет каталог от переписки и требует согласия на каждом устройстве Tor",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});
      await b.action("accept",{code:codeA});
      for(const x of [a,b])await x.action("cardsOn");
      const tag="c123456789012345",seq=Date.now();
      const token=(x,y,n)=>roomExchange(x.own.session,"anon",y.own.session.personas.anon,x.peer.device,true,{
        kind:"discovery",tag,seq:seq+n,epoch:1,hello:n===0,end:n===2,ads:[],
      },true);
      const event=(token,type="incoming")=>({type,index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const start=await token(a,b,0),next=await token(a,b,1);
      const set=(x,packet,chat="directory")=>x.action("queue",{kind:"community",id:tag,packet,chat});
      expect(await set(a,start,"on")).toBe("invalid");
      expect(await set(a,start)).toBe("unchanged");
      await expect(a.receive(event(next,"channel"))).rejects.toThrow();
      expect(await b.receive(event(start))).not.toEqual({letters:[start]});
      expect(await set(b,await token(b,a,0))).toBe("unchanged");
      await a.receive({type:"saved",index:0,hash:event(start).hash});
      expect(await a.receive(event(next,"channel"))).toBe("channel");
      expect(await b.receive(event(next))).toEqual({letters:[next]});
      const stop=await token(a,b,2);
      await expect(a.receive(event(stop,"channel"))).rejects.toThrow();
      expect(await set(a,stop,"directoryStop")).toBe("unchanged");
      await expect(a.receive(event(await token(a,b,3),"channel"))).rejects.toThrow();
      expect(await b.receive(event(stop))).toEqual({letters:[stop]});
      await a.vault.close();await b.vault.close();
    },false),false);
  },60000);
  it("разрешает именную доставку только по согласованному маршруту и сохраняет отзыв при повторе",async()=>{
    await fixture(async a=>fixture(async b=>{
      const tag="c123456789012345",cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      const changed=await renameAccount(a.own.session,{name:"Карта",callsign:"Комета",profile:"anon",
        showcase:{glyph:"comet",palette:"frost",bio:"Атлас",items:[{cid,title:"#"+tag+" ◈1a Свет"}]}});
      a.sql.prepare("UPDATE account_v1 SET vault=?").run(changed.vault);
      lockAccount(a.own.session);
      a.own.session=changed.session;
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});
      await b.action("accept",{code:codeA});
      const packet=seq=>roomExchange(changed.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"board",seq,epoch:seq,role:seq===1?"reader":"removed",tag,posts:[],
        channels:seq===1?[{name:"Общий",id:1,min:"reader"}]:[],
      });
      const first=await packet(1),last=await packet(2);
      const send=token=>a.action("queue",{kind:"community",id:tag,packet:token});
      const event=token=>({type:"incoming",index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      expect(await send(first)).toBe("invalid");
      expect(await a.action("cardsOn")).toBe("unchanged");
      expect(await send(first)).toBe("unchanged");
      expect((await a.routes()).routes[0].jobs).toEqual([{hash:event(first).hash,token:first}]);
      await expect(b.receive(event(first))).rejects.toThrow();
      expect(await b.action("cardsOn")).toBe("unchanged");
      await expect(b.receive(event(first+"x"))).rejects.toThrow();
      const before=b.state()[0];
      expect(await b.receive(event(first))).toEqual({letters:[first]});
      expect(await send(last)).toBe("unchanged");
      expect((await a.routes()).routes[0].jobs).toEqual([{hash:event(last).hash,token:last}]);
      expect(await b.receive(event(last))).toEqual({letters:[last]});
      expect(await b.receive(event(first))).toEqual({letters:[last]});
      expect(b.state()[0]).toEqual(before);
      expect(JSON.stringify(b.state())).not.toContain(last);
      await a.receive({type:"saved",index:0,hash:event(last).hash});
      expect((await a.routes()).routes[0].jobs).toEqual([]);
      const liveBoard=(seq,role="writer",epoch=3)=>roomExchange(changed.session,"anon",b.own.session.personas.anon,a.peer.device,true,{
        kind:"board",seq,epoch,role,tag,chat:0,posts:[],channels:[{name:"Общий",id:1,min:"reader"}],
      });
      const auto=token=>({...event(token),type:"channel"});
      const start=await liveBoard(3);
      await expect(a.receive(auto(start))).rejects.toThrow();
      expect(await send(start)).toBe("invalid");
      expect(await a.action("queue",{kind:"community",id:tag,packet:start,chat:"on"})).toBe("unchanged");
      const next=await liveBoard(4);
      await expect(a.receive(auto(next))).rejects.toThrow();
      await a.receive({type:"saved",index:0,hash:event(start).hash});
      await expect(a.receive(auto(await liveBoard(4,"moderator")))).rejects.toThrow();
      await expect(a.receive(auto(await liveBoard(4,"writer",4)))).rejects.toThrow();
      expect(await a.receive(auto(next))).toBe("channel");
      expect(await a.receive(auto(next))).toBe("duplicate");
      expect((await a.routes()).routes[0].jobs[0].token).toBe(next);
      await b.receive(event(next));
      const batch=(seq,channel)=>roomExchange(b.own.session,"anon",changed.session.personas.anon,b.peer.device,true,{
        kind:"chat",tag,seq,epoch:3,entries:channel?[{id:seq,text:"Чат",channel}]:[],
      });
      const hello=await batch(10);
      expect(await b.action("queue",{kind:"community",id:tag,packet:hello,chat:"on"})).toBe("unchanged");
      await b.receive({type:"saved",index:0,hash:event(hello).hash});
      await expect(b.receive(auto(await batch(11,2)))).rejects.toThrow();
      expect(await b.receive(auto(await batch(11,1)))).toBe("channel");
      expect(await b.action("cardsOff")).toBe("unchanged");
      expect((await b.routes()).peers[0].letters).toBeUndefined();
      await a.vault.close();await b.vault.close();
    },false),false);
  },60000);
  it("автообновление карточки сохраняет владельца и отметки, исключает откат, подмену и повторную запись",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      await a.action("accept",{code:codeB});
      await b.action("accept",{code:codeA});
      const packet=token=>({type:"showcase",index:0,token,hash:createHash("sha256").update(token).digest("hex")});
      const old=packet(invitation(a.own.session,"anon"));
      await expect(b.receive(old)).rejects.toThrow();
      expect((await b.routes()).routes[0].showcase).toBeUndefined();
      expect(await b.action("cardsOn")).toBe("unchanged");
      expect((await b.routes()).routes[0].showcase.token).toBe(invitation(b.own.session,"anon"));
      const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      const next=await renameAccount(a.own.session,{name:"Карта",callsign:"Комета",profile:"anon",
        showcase:{glyph:"comet",palette:"frost",bio:"Атлас",items:[{cid,title:"Карта"}]}});
      const event=packet(invitation(next.session,"anon")),before=b.state();
      for(const bad of [packet(invitation(b.friend.session,"anon")),packet(invitation(next.session,"fast")),
        packet(event.token+"x"),{...event,hash:old.hash},{...event,index:1}]){
        await expect(b.receive(bad)).rejects.toThrow();
      }
      b.db.after=text=>{if(text.startsWith("UPDATE tor_anchor"))throw Error("disk");};
      await expect(b.receive(event)).rejects.toThrow("disk");
      b.db.after=null;
      expect(b.state()).toEqual(before);
      expect(await b.receive(event)).toMatchObject({changed:true,cids:[cid]});
      const saved=b.state(),row=saved[0];
      expect(row).toMatchObject({revision:before[0].revision+1,vault:before[0].vault,reputation:before[0].reputation});
      expect((await readBook(b.own.session,row)).book.anon[0].token).toBe(event.token);
      expect(await b.receive(event)).toMatchObject({changed:false,cids:[cid]});
      await expect(b.receive(old)).rejects.toThrow();
      expect(b.state()).toEqual(saved);
      expect(await b.action("cardsOff")).toBe("unchanged");
      await expect(b.receive(event)).rejects.toThrow();
      expect((await b.routes()).routes[0].showcase).toBeUndefined();
      await a.vault.close();await b.vault.close();lockAccount(next.session);
    },false),false);
  },60000);
  it("повтор подписанной оценки после новой привязки завершает встречу даже при потере introAck",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      async function link(){
        for(const side of [a,b]){
          expect(await side.action("auto")).toBe("unchanged");
          side.meet=(await side.routes()).routes[0].meet;
        }
        const [host,peer]=a.meet.listen?[a,b]:[b,a];
        for(const [side,{meet:{offer:token}}] of [[host,peer],[peer,host]]){
          const hash=createHash("sha256").update(token).digest("hex");
          expect(await side.receive({type:"intro",index:0,token,hash})).toBe("linked");
        }
        expect((await host.routes()).routes[0].meet.listen).toBe(true);
        return [host,peer];
      }
      const [host,peer]=await link();
      expect(await peer.action("queue",{kind:"person",id:"a".repeat(64),mark:"trusted"})).toBe("changed");
      const [job]=(await peer.routes()).routes[0].jobs;
      const event={type:"incoming",index:0,...job};
      expect(await host.receive(event)).toBe(true);
      expect((await host.routes()).routes[0].meet).toBeUndefined();
      for(const side of [a,b])expect(await side.action("disable")).toBe("unchanged");
      expect((await link())[0]).toBe(host);
      const before=host.state();
      host.db.after=sql=>{if(sql.startsWith("UPDATE tor_anchor"))throw Error("disk");};
      await expect(host.receive(event)).rejects.toThrow("disk");
      host.db.after=null;
      expect(host.state()).toEqual(before);
      expect((await host.routes()).routes[0].meet.listen).toBe(true);
      expect(await host.receive(event)).toBe(false);
      await host.vault.close();
      host.vault=await openStoredTorSession({db:host.db,expected:host.state()[0].revision,password:original,guard:()=>{}});
      expect((await host.routes()).routes[0].meet).toBeUndefined();
      const saved=host.state();
      expect(saved[0]).toEqual(before[0]);
      expect(await host.receive(event)).toBe(false);
      expect(host.state()).toEqual(saved);
      await host.vault.close();await peer.vault.close();
    },false),false);
  },60000);
  it("подтверждает только зафиксированные данные, повтор, блокировку, перезапуск, отзыв и отключение",async()=>{
    await fixture(async a=>fixture(async b=>{
      await prepareContactPair(a,b);
      const codeA=await a.action("offer"),codeB=await b.action("offer");
      expect(codeA).toMatch(/^alt-anon-mailbox-intro-v2\./);
      expect(await a.action("accept",{code:codeA})).toBe("invalid");
      expect(await a.action("accept",{code:codeB})).toBe("unchanged");
      expect(await b.action("accept",{code:codeA})).toBe("unchanged");
      const subject={kind:"person",id:"a".repeat(64)};
      expect(await a.action("queue",{...subject,mark:"trusted"})).toBe("changed");
      const [job]=(await a.routes()).routes[0].jobs;
      const delivery={type:"incoming",index:0,...job};
      const before=b.state();
      await expect(b.receive({...delivery,hash:"b".repeat(64)})).rejects.toThrow();
      b.db.after=sql=>{if(sql.startsWith("UPDATE tor_anchor"))throw Error("disk");};
      await expect(b.receive(delivery)).rejects.toThrow("disk");
      b.db.after=null;
      expect(b.state()).toEqual(before);
      expect(await b.receive(delivery)).toBe(true);
      const saved=b.state();
      expect(await b.receive(delivery)).toBe(false);
      expect(b.state()).toEqual(saved);
      expect(JSON.stringify(saved)).not.toContain(job.token);
      expect(JSON.stringify(saved)).not.toContain(codeB);
      await a.vault.close();
      expect(backgroundMailbox(a.vault)).toBeUndefined();
      a.vault=await openStoredTorSession({db:a.db,expected:2,password:original,guard:()=>{}});
      expect((await a.routes()).routes[0].jobs).toEqual([job]);
      await a.receive({type:"saved",index:0,hash:job.hash});
      expect((await a.routes()).routes[0].jobs).toHaveLength(0);
      await a.vault.close();
      expect(await a.edit({op:"mark",...subject,mark:null,label:""})).toBe("changed");
      expect(await a.action("queue",{...subject,mark:null})).toBe("unchanged");
      const [withdraw]=(await a.routes()).routes[0].jobs;
      expect(await b.receive({...delivery,...withdraw})).toBe(true);
      expect((await readBook(b.own.session,b.state()[0])).book.receivedReputation.anon.length).toBe(2);
      expect(await b.action("disable")).toBe("unchanged");
      expect((await b.routes()).routes).toHaveLength(0);
      await expect(b.receive(delivery)).rejects.toThrow();
      const newB=await b.action("offer");
      expect(newB).not.toEqual(codeB);
      expect(await b.action("accept",{code:codeA})).toBe("invalid");
      const newA=await a.action("renew");
      expect(newA).not.toEqual(codeA);
      expect(await b.action("accept",{code:newA})).toBe("unchanged");
      expect(await a.action("accept",{code:newB})).toBe("unchanged");
      expect((await a.routes()).routes[0].jobs).toHaveLength(0);
      for(const side of [a,b]){
        expect(await side.action("disable")).toBe("unchanged");
        expect(await side.action("auto")).toBe("unchanged");
        const snapshot=await side.routes();
        expect(snapshot.routes[0].jobs).toEqual([]);
        expect(snapshot.routes[0].host).toBeUndefined();
        side.meet=snapshot.routes[0].meet;
        expect(JSON.stringify(side.state())).not.toContain(side.meet.key);
      }
      expect(a.meet.listen).not.toBe(b.meet.listen);
      for(const name of ["key","auth","client","server"])expect(a.meet[name]).toEqual(b.meet[name]);
      const hash=code=>createHash("sha256").update(code).digest("hex");
      const intro=token=>({type:"intro",index:0,token,hash:hash(token)});
      const [host,peer]=a.meet.listen?[a,b]:[b,a];
      const old=peer===a?newA:newB;
      const beforeLink=host.state();
      await expect(host.receive(intro(old))).rejects.toThrow();
      await expect(host.receive(intro(host.meet.offer))).rejects.toThrow();
      await expect(host.receive(delivery)).rejects.toThrow();
      await expect(host.receive({...intro(peer.meet.offer),hash:hash(old)})).rejects.toThrow();
      host.db.after=sql=>{if(sql.startsWith("UPDATE tor_anchor"))throw Error("disk");};
      await expect(host.receive(intro(peer.meet.offer))).rejects.toThrow("disk");
      host.db.after=null;
      expect(host.state()).toEqual(beforeLink);
      expect(await host.receive(intro(peer.meet.offer))).toBe("linked");
      const recorded=host.state();
      expect(await host.receive(intro(peer.meet.offer))).toBe(false);
      expect(host.state()).toEqual(recorded);
      expect(await peer.receive(intro(host.meet.offer))).toBe("linked");
      const receipt={type:"introAck",index:0,hash:hash(host.meet.offer)};
      await expect(host.receive({...receipt,hash:hash(old)})).rejects.toThrow();
      expect(await host.receive(receipt)).toBe("linked");
      for(const side of [a,b]){
        const {routes}=await side.routes();
        expect(routes[0].meet).toBeUndefined();
        expect(routes[0].host).toMatch(/\.onion$/);
        await expect(side.receive(intro(side.meet.offer))).rejects.toThrow();
      }
      await a.vault.close();
      expect(await a.edit({op:"remove",id:a.peer.issuer},{resume:v=>{a.vault=v;}})).toBe("changed");
      const disconnected=await a.routes();
      expect(disconnected.routes).toHaveLength(0);
      expect(disconnected.peers[0].local).toBeUndefined();
      expect(disconnected.peers[0].remote).toBeUndefined();
      expect(disconnected.peers[0].floor).toBe(3);
      await expect(a.receive(intro(b.meet.offer))).rejects.toThrow();
      await a.vault.close();await b.vault.close();
    },false),false);
  },60000);
});
describe("Открытие хранилища Tor при входе",()=>{
  it("закрывает сеанс и отклоняет операции с изменённой записью",async()=>{
    await fixture(async({db,sql,state,table})=>{
      const before=state(),login=()=>openStoredTorSession({db,expected:1,guard:()=>{},password:original});
      const first=await login();
      expect(Object.keys(first).sort()).toEqual(["check","close","revision","verifyContact"]);
      const replicaScope=backgroundMailbox(first).replicaScope;
      expect(replicaScope).toMatch(/^[a-f0-9]{64}$/);
      first.check();
      const pending=first.verifyContact("b".repeat(64),"c".repeat(64));
      const rejected=expect(pending).rejects.toThrow();
      await first.close();
      await rejected;
      expect(backgroundMailbox(first)).toBeUndefined();
      expect(()=>first.check()).toThrow();
      expect(()=>first.verifyContact("b".repeat(64),"c".repeat(64))).toThrow();
      expect(state()).toEqual(before);
      await verifySecret(table);
      const second=await login();
      expect(backgroundMailbox(second).replicaScope).toBe(replicaScope);
      sql.exec("UPDATE account_v1 SET reputation=book");
      expect(()=>second.check()).toThrow();
      await second.close();
      await expect(login()).rejects.toThrow();
    });
  },15000);
  it("не принимает неверный пароль, старую ревизию, подмену счётчика, неполную пару и отмену входа",async()=>{
    await fixture(async({db,sql,state})=>{
      const before=state(),login=(options={})=>openStoredTorSession({db,expected:1,guard:()=>{},password:original,...options});
      await expect(login({password:replacement})).rejects.toThrow();
      await expect(login({expected:2})).rejects.toThrow();
      let step=0;
      await expect(login({guard:()=>{if(++step===4)throw Error("cancel");}})).rejects.toThrow("cancel");
      expect(state()).toEqual(before);
      sql.exec("UPDATE tor_anchor_v1 SET counter=counter+1");
      await expect(login()).rejects.toThrow();
      sql.exec("DELETE FROM tor_anchor_v1");
      await expect(login()).rejects.toThrow();
    });
  },15000);
  it("перепривязывает чтение к новой версии при явной правке без передачи ключей в ответе",async()=>{
    await fixture(async({db,edit})=>{
      const first=await openStoredTorSession({db,expected:1,guard:()=>{},password:original});
      await first.close();
      let current;
      expect(await edit({op:"rename",name:"Тест",callsign:"Порт"},{resume:value=>{current=value;}})).toBe("changed");
      expect(current.revision).toBe(2);
      current.check();
      await current.close();
      expect(()=>current.check()).toThrow();
    });
  },15000);
});
describe("Разрешённые действия при сохранённом секрете Tor",()=>{
  it("подтверждает оформление текущей карточки и отклоняет посторонние поля",async()=>{
    await fixture(async({own,edit,state})=>{
      const view={glyph:"comet",palette:"frost",bio:"Обсерватория",items:[]};
      const command={op:"rename",profile:"anon",name:"Тест",callsign:"Порт"};
      const start=state()[0];
      expect(await edit({...command,showcase:JSON.stringify({...view,key:"unexpected"})})).toBe("invalid");
      expect(state()[0]).toEqual(start);
      expect(await edit({...command,showcase:JSON.stringify(view)})).toBe("changed");
      const next=await reopenEditedAccount(own.session,state()[0].vault);
      expect(next.personas.anon.showcase).toEqual(view);
      expect(invitation(next,"fast")).toBe(invitation(own.session,"fast"));
      lockAccount(next);
    });
  },15000);
  it("правит обе карточки, сохраняет идентификаторы, старый пароль, книгу и журнал",async()=>{
    await fixture(async({own,edit,state,table,rotate})=>{
      let session=own.session;
      const before=state();
      for (const profile of ["anon","fast"]) {
        expect(await edit({op:"rename",profile,name:"Зима",callsign:"Волна"},{profile})).toBe("changed");
        const [row,secret,anchor]=state();
        expect(row.book).toBe(before[0].book);
        expect(row.reputation).toBe(before[0].reputation);
        expect(anchor.counter).toBe(before[2].counter+row.revision-1);
        expect(secret.revision).toBe(row.revision);
        const next=await reopenEditedAccount(session,row.vault);
        expect(next.deviceIds).toEqual(own.session.deviceIds);
        expect(next.personas[profile].name).toBe("Зима");
        if(profile==="anon")expect(invitation(next,"fast")).toBe(invitation(session,"fast"));
        lockAccount(session);session=next;
        await verifySecret(table);
      }
      expect(await rotate({expected:3})).toBe("changed");
      await expect(reopenEditedAccount(session,state()[0].vault)).rejects.toThrow();
      lockAccount(session);
      await verifySecret(table,replacement);
    });
  },30000);
  it("отзывает доверие, требует повторную сверку, обновляет карточку и защищает от возврата старой версии",async()=>{
    await fixture(async({edit,own,friend,state,table})=>{
      const id=friend.session.personas.anon.id, token=invitation(friend.session,"anon"),initial=state()[0];
      expect(await edit({op:"remove",id})).toBe("changed");
      expect((await readBook(own.session,state()[0])).book.anon[0].removed).toBe(true);
      expect(await edit({op:"update",token})).toBe("invalid");
      expect(await edit({op:"trust",token,fingerprint:"0".repeat(64)})).toBe("invalid");
      expect(await edit({op:"trust",token,fingerprint:id})).toBe("changed");
      expect(await edit({op:"trust",token,fingerprint:id})).toBe("unchanged");
      const later=await renameAccount(friend.session,{profile:"anon",name:"Порт",callsign:"Риф"});
      try {expect(await edit({op:"update",token:invitation(later.session,"anon")})).toBe("changed");}
      finally {lockAccount(later.session);}
      expect(await edit({op:"update",token})).toBe("invalid");
      const row=state()[0];
      expect(row.reputation).toBe(initial.reputation);
      expect(row.vault).toBe(initial.vault);
      expect(row.revision).toBe(4);
      expect((await readBook(own.session,row)).cards.anon[0].name).toBe("Порт");
      for(const mark of ["caution",null]) {
        expect(await edit({op:"mark",id,kind:"person",mark,label:"Порт"})).toBe("changed");
        expect(state()[0].book).toBe(row.book);
        expect((await readBook(own.session,state()[0])).book.reputation.anon[0]?.mark).toBe(mark??undefined);
      }
      await verifySecret(table);
    });
  },30000);
  it("передаёт контакты и оценки только сопряжённому устройству и не возвращает отозванный ключ",async()=>{
    await fixture(async({edit,state,own,table})=>{
      const {pending,request,pairingCode}=await createEnrollment({password:original,deviceName:"Дополнительное"});
      const approval={op:"approve",request,pairingCode};
      const response=await edit(approval);
      const linked=await finishEnrollment(pending,original,response,own.session.personas.fast.id);
      try {
        expect(JSON.parse(linked.transferredBook).anon).toHaveLength(1);
        expect(JSON.parse(linked.transferredBook).reputation.anon[0].mark).toBe("trusted");
        const id=linked.session.deviceIds.anon;
        expect(await edit({op:"revoke",id})).toBe("changed");
        expect(await edit(approval)).toBe("invalid");
        expect(await edit({op:"revoke",id:own.session.deviceIds.anon})).toBe("invalid");
        expect(await edit({op:"bind",profile:"fast"},{profile:"fast",certificate:async()=>"b".repeat(64)})).toBe("changed");
        const verified=await unlockAccount(state()[0].vault,original);
        try {
          expect(verified.personas.anon.devices.find(x=>x.id===id).revoked).toBe(true);
          expect(verified.personas.fast.devices.find(x=>x.id===verified.deviceIds.fast).certSha256).toBe("b".repeat(64));
          expect(state()[0].revision).toBe(4);
        } finally {lockAccount(verified);}
        await verifySecret(table);
      } finally {lockAccount(linked.session);}
    });
  },30000);
  it("отклоняет чужой профиль и подмену, отменяет запрос и откатывает прерванную запись",async()=>{
    await fixture(async({edit,state,db,table,friend})=>{
      const before=state(), command={op:"remove",id:friend.session.personas.anon.id};
      let prompts=0;
      for(const body of [{...command,vault:"x"},{...command,profile:"fast"},{op:"put"},{op:"bind",certificate:"bad"}])
        expect(await edit(body,{ask:()=>{prompts++;}})).toBe("invalid");
      expect(prompts).toBe(0);
      expect(await edit(command,{ask:()=>null})).toBe("cancelled");
      expect(await edit(command,{ask:()=>replacement})).toBe("unavailable");
      await expect(edit(command,{expected:0})).rejects.toThrow();
      let locked=false;
      db.after=sql=>{if(sql.startsWith("UPDATE tor_secret_v1"))locked=true;};
      await expect(edit(command,{guard:()=>{if(locked)throw Error("locked");}})).rejects.toThrow("locked");
      expect(state()).toEqual(before);
      await verifySecret(table);
    });
  },15000);
});
describe("Смена пароля без передачи ключей в панель",()=>{
  it.each([true,false])("сохраняет обе карточки, контакты и отметки, секрет %s",async present=>{
    await fixture(async({rotate,state,table,own,book,reputation})=>{
      const before=state();
      expect(await rotate()).toBe("changed");
      const [row,secret,anchor]=state();
      expect(row.revision).toBe(2);
      expect(row.book).toBe(before[0].book);
      expect(row.reputation).toBe(before[0].reputation);
      await expect(unlockAccount(row.vault,original)).rejects.toThrow();
      const after=await unlockAccount(row.vault,replacement);
      try{
        expect(after.deviceIds).toEqual(own.session.deviceIds);
        for(const profile of ["anon","fast"])expect(invitation(after,profile)).toBe(invitation(own.session,profile));
        expect(await openAccountData(after,row.book)).toBe(book);
        if(present){
          expect(await openReputationData(after,row.reputation)).toBe(reputation);
          expect(secret.opaque).not.toBe(before[1].opaque);
          expect(secret.revision).toBe(2);
          expect(anchor.counter).toBe(before[2].counter+1);
          const bytes=await table.read(await table.unlock(replacement),replacement);
          try{expect(bytes).toEqual(testBytes);}finally{bytes.fill(0);}
        }else expect([secret,anchor]).toEqual([null,null]);
      }finally{lockAccount(after);}
    },present);
  },30000);
  it("отвергает отмену, устаревшую ревизию, неправильный пароль и неполное хранилище",async()=>{
    await fixture(async({rotate,state,sql})=>{
      const before=state();
      await expect(rotate({expected:2})).rejects.toThrow();
      for(const [patch,status] of [[{current:null},"cancelled"],[{current:replacement},"unavailable"],
        [{new:null},"cancelled"],[{new:original},"invalid"],[{new:"short"},"invalid"],
        [{confirm:null},"cancelled"],[{confirm:original},"mismatch"]]){
        expect(await rotate({ask:k=>({...answers,...patch})[k]})).toBe(status);
        expect(state()).toEqual(before);
      }
      sql.exec("DELETE FROM tor_anchor_v1");
      await expect(rotate()).rejects.toThrow();
      expect(state()[0]).toEqual(before[0]);
    });
  },30000);
  it("полностью отменяет запись при ошибке диска или блокировке между операциями",async()=>{
    await fixture(async({rotate,state,sql,db,table})=>{
      const before=state();
      for(const tableName of ["account_v1","tor_secret_v1","tor_anchor_v1"]){
        let cancelled=false;
        db.after=text=>{if(text.startsWith("UPDATE "+tableName))cancelled=true;};
        await expect(rotate({guard:()=>{if(cancelled)throw Error("locked");}})).rejects.toThrow("locked");
        expect(cancelled).toBe(true);
        expect(state()).toEqual(before);
        expect(sql.isTransaction).toBe(false);
      }
      db.after=()=>{throw Error("disk full");};
      await expect(rotate()).rejects.toThrow("disk full");
      expect(state()).toEqual(before);
      const bytes=await table.read(await table.unlock(original),original);
      try{expect(bytes).toEqual(testBytes);}finally{bytes.fill(0);}
    });
  },45000);
  it("учитывает блокировку во время диалога и не возвращает чужую версию контактов",async()=>{
    await fixture(async({rotate,state,sql})=>{
      const before=state();
      let locked=false;
      await expect(rotate({ask:k=>{locked=true;return answers[k];},guard:()=>{if(locked)throw Error("locked");}})).rejects.toThrow("locked");
      expect(state()).toEqual(before);
      await expect(rotate({ask:k=>{
        if(k==="confirm")sql.exec("UPDATE account_v1 SET book='changed'");
        return answers[k];
      }})).rejects.toThrow();
      expect(state()).toEqual([{...before[0],book:"changed"},before[1],before[2]]);
    });
  },30000);
});
