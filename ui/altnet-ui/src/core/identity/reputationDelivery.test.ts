import { beforeEach, describe, expect, it, vi } from "vitest";
import { AccountService } from "./accountService";
import type { AccountStore, StoredAccount } from "./accountStore";
import { base64url } from "jose";
import { digest,unpack } from "./accountCrypto";
import {approveEnrollment,createAccount,createEnrollment,finishEnrollment,openReputationData,revokeDevice,sealAccountData,sealReputationData,signReputationV2,unlockAccount} from "./account";
import * as accountCrypto from "./account";

const state = vi.hoisted(() => ({
  profile: "fast" as "fast" | "anon",
  item: null as null | {id:string; sender:string; device:string; token:string},
  requests: [] as {op:string; arg:unknown}[],
}));
vi.mock("../settings/profile", () => ({ getPrivacyProfile: () => state.profile }));
vi.mock("../rtc/contactAir", () => ({
  airRequest: (op:string,arg:unknown) => {
    state.requests.push({op,arg});
    if(op==="airReputationStatus")return Promise.resolve([]);
    if((op==="airReputationSend"||op==="airChannelSync")&&(arg as {stream?:string}).stream)
      return digest((arg as {token:string}).token).then(id=>({id}));
    if(op==="airReputationNext") return Promise.resolve(state.item);
    if(op==="airReputationSend") return Promise.resolve({id:"queued"});
    return Promise.resolve({});
  },
}));
const options={password:"fixture-reputation-password",name:"Тест",callsign:"Маяк",fastName:"Тест",
  fastCallsign:"Маяк",deviceName:"Станция"};
const target="a".repeat(64);
function memory():AccountStore & {readStored:()=>StoredAccount|null;fail:()=>void} {
  let value:StoredAccount|null=null, shouldFail=false;
  return {
    async read() {return structuredClone(value);},
    async write(expected,next,signal) {
      signal?.throwIfAborted();
      if(shouldFail) throw Error("Нет места");
      if((value?.revision??0)!==expected) throw Error("Конфликт");
      value=structuredClone(next);
    },
    readStored:()=>structuredClone(value),
    fail:()=>{shouldFail=true;},
  };
}
async function paired() {
  const author=new AccountService(memory()), store=memory(), reader=new AccountService(store);
  await author.register(options); await reader.register(options);
  const sender=author.getSnapshot().profiles!.fast;
  await reader.trustContact("fast",await author.exportCard("fast"),sender.id);
  await author.setReputation("fast","person",target,"caution","Частная заметка");
  const token=await author.exportReputation("fast","person",target);
  state.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
  state.requests=[];
  return {author,reader,store,sender,token};
}

beforeEach(()=>{state.profile="fast";state.item=null;state.requests=[];});

describe("Защищённая доставка оценок",()=>{
  it("не передаёт подготовленный каталог после блокировки контакта",async()=>{
    const {author,reader,sender}=await paired();
    const localStorage={getItem:()=>null,setItem:()=>{}};
    vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage,location:{protocol:"http:"}}));
    try{
      const peer=sender.id+":"+sender.deviceId;
      const owner=reader.getSnapshot().profiles!.fast.id;
      const prepared=await reader.discovery("fast",owner,{op:"prepare",peer,end:false});
      await reader.setReputation("fast","person",sender.id,"blocked");
      state.requests=[];
      await expect(prepared.send!()).rejects.toThrow();
      expect(state.requests).toEqual([]);
    }finally{
      vi.unstubAllGlobals();
      reader.lock();author.lock();
    }
  });
  it("доставляет открытый каталог через защищённую очередь и отзывает запись без подмешивания оценок",async()=>{
    const values=new Map<string,string>();
    const localStorage={getItem:(key:string)=>values.get(key)??null,setItem:(key:string,s:string)=>values.set(key,s)};
    const now=vi.spyOn(Date,"now"),start=Date.now();
    try{
      const a=new AccountService(memory()),b=new AccountService(memory());
      await a.register(options);await b.register(options);
      const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      await a.rename("fast",{name:"Автор",callsign:"Автор",showcase:{glyph:"wave",palette:"frost",bio:"Тест",items:[{cid,title:"Озеро"}]}});
      const p=a.getSnapshot().profiles!.fast,q=b.getSnapshot().profiles!.fast;
      await b.trustContact("fast",await a.exportCard("fast"),p.id);
      await a.trustContact("fast",await b.exportCard("fast"),q.id);
      const permit=async(x:AccountService,id:string,peer:string,end=false)=>{
        const setup=await x.discovery("fast",id,{op:"prepare",peer,end});
        await setup.send!();
      };
      vi.stubGlobal("window",Object.assign(new EventTarget(),{localStorage,location:{protocol:"http:"}}));
      const peer=q.id+":"+q.deviceId;
      const stale=await a.discovery("fast",p.id,{op:"prepare",peer,end:false});
      await a.discovery("fast",p.id,{op:"publish",alias:"Первый выпуск",cids:[cid]});
      await expect(stale.send!()).rejects.toThrow("Подготовьте обмен заново");
      const fresh=await a.discovery("fast",p.id,{op:"prepare",peer,end:false});
      await fresh.send!();
      await expect(fresh.send!()).rejects.toThrow("Подготовьте обмен заново");
      expect(state.requests.filter(r=>r.op==="airReputationSend")).toHaveLength(1);
      await permit(b,q.id,p.id+":"+p.deviceId);
      await a.discovery("fast",p.id,{op:"publish",alias:"Зелёный маяк",cids:[cid]});
      expect([...values.values()].join("")).not.toContain("Зелёный маяк");
      async function deliver(){
        state.requests=[];
        await a.discovery("fast",p.id,{op:"sync"});
        const arg=state.requests.find(r=>r.op==="airChannelSync")?.arg as {token:string;contact:string};
        expect(arg.contact).toBe(q.id);
        expect(arg.token).not.toContain(cid);
        state.item={id:await digest(arg.token),sender:p.id,device:p.deviceId,token:arg.token};
        expect(await b.receiveFastReputation()).toBe("accepted");
        return (await b.discovery("fast",q.id)).view.sources;
      }
      now.mockReturnValue(start+40000);
      expect((await deliver())[0].alias).toBe("Зелёный маяк");
      expect((await b.getReputationSummary("fast","content",cid)).votes).toEqual([]);
      await a.discovery("fast",p.id,{op:"publish",alias:"",cids:[]});
      now.mockReturnValue(start+80000);
      expect(await deliver()).toEqual([]);
      await permit(a,p.id,peer,true);
      expect((await a.discovery("fast",p.id)).view.links).toHaveLength(0);
      await b.discovery("fast",q.id,{op:"unlink",peer:p.id+":"+p.deviceId});
      expect((await b.discovery("fast",q.id)).view.links).toHaveLength(0);
      state.profile="anon";
      await expect(b.discovery("fast",q.id)).rejects.toThrow();
    }finally{now.mockRestore();vi.unstubAllGlobals();}
  },30000);

  it("не принимает сохранённый документ за оценку другого подтверждённого контакта",async()=>{
    const {reader,token}=await paired();
    expect(await reader.receiveFastReputation()).toBe("accepted");
    const other=new AccountService(memory());await other.register(options);
    const sender=other.getSnapshot().profiles!.fast;
    await reader.trustContact("fast",await other.exportCard("fast"),sender.id);
    state.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
    state.requests=[];
    expect(await reader.receiveFastReputation()).toBe("rejected");
    expect(state.requests.map(request=>request.op)).toEqual(["airReputationNext","airReputationDiscard"]);
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect((await reader.getReputationSummary("fast","person",target)).counts.caution).toBe(1);
  },30000);
  it("не расходует квоту на переупаковку v1 и сохраняет старую запись с прежним идентификатором",async()=>{
    const {reader,store,sender,token}=await paired();
    const prefix="alt://reputation/v1/",wrapper=unpack(prefix,token);
    const repack=(i:number)=>prefix+base64url.encode(new TextEncoder().encode(JSON.stringify(wrapper)+" ".repeat(i+1)));
    // Имитируем запись, сохранённую прежней версией; не переписываем её при чтении.
    expect(await reader.receiveFastReputation()).toBe("accepted");reader.lock();
    const stored=store.readStored()!,session=await unlockAccount(stored.vault,options.password);
    const data=JSON.parse(await openReputationData(session,stored.reputation!));
    const old=repack(0);data.receivedReputation.fast[0].token=old;data.receivedReputation.fast[0].id=await digest(old);
    await store.write(stored.revision,{...stored,revision:stored.revision+1,
      reputation:await sealReputationData(session,JSON.stringify(data))});
    await reader.unlock(options.password);
    const before=store.readStored()!.revision;
    for(let i=1;i<=35;i++) {
      const alternate=repack(i);
      state.item={id:await digest(alternate),sender:sender.id,device:sender.deviceId,token:alternate};
      state.requests=[];
      expect(await reader.receiveFastReputation()).toBe("accepted");
      expect(state.requests.at(-1)).toMatchObject({op:"airReputationAck",arg:{id:state.item.id}});
    }
    expect(store.readStored()!.revision).toBe(before);
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect(reader.getSnapshot().receivedReputation!.fast[0].id).toBe(await digest(old));
    expect((await reader.getReputationSummary("fast","person",target)).counts.caution).toBe(1);
    reader.lock();await reader.unlock(options.password);
    expect(reader.getSnapshot().receivedReputation!.fast[0].id).toBe(await digest(old));
  },60000);
  it("не подготавливает устаревшую оценку при смене во время подписи первого события",async()=>{
    const {author,reader}=await paired();
    const recipient=reader.getSnapshot().profiles!.fast.id;
    await author.trustContact("fast",await reader.exportCard("fast"),recipient);
    let entered!:()=>void,release!:()=>void;
    const waitStarted=new Promise<void>(resolve=>{entered=resolve;}),waitRelease=new Promise<void>(resolve=>{release=resolve;});
    const original=accountCrypto.signReputationV2;
    const spy=vi.spyOn(accountCrypto,"signReputationV2").mockImplementation(async(...args)=>{
      const signed=await original(...args);entered();await waitRelease;return signed;
    });
    try {
      const prepare=author.prepareFastReputation(recipient,"person",target);
      await waitStarted;
      await author.setReputation("fast","person",target,"trusted","");
      release();
      await expect(prepare).rejects.toThrow(/изменилась/);
      expect(()=>author.sendPreparedFastReputation()).toThrow();
      await author.prepareFastReputation(recipient,"person",target);
      expect(await author.sendPreparedFastReputation()).toEqual({id:"queued"});
    } finally {release();spy.mockRestore();}
  },60000);
  it("отзыв чужого устройства блокирует только историю его оценки, не работу с другими объектами",async()=>{
    const root=await createAccount(options);
    const req=await createEnrollment({password:options.password,deviceName:"Другое"});
    const approved=await approveEnrollment(root.session,req.request,req.pairingCode);
    const second=await finishEnrollment(req.pending,options.password,approved.response,root.session.personas.fast.id);
    const event=await signReputationV2(second.session,"fast",{kind:"person",id:target},"trusted",[]);
    const revoked=await revokeDevice(approved.session,"fast",second.session.deviceIds.fast);
    const store=memory();
    await store.write(0,{revision:1,vault:revoked.vault,
      book:await sealAccountData(revoked.session,JSON.stringify({anon:[],fast:[]})),
      reputation:await sealReputationData(revoked.session,JSON.stringify({ownReputationV2:{anon:[],fast:[event]}}))});
    const client=new AccountService(store);await client.unlock(options.password);
    await client.setReputation("fast","person","b".repeat(64),"caution","");
    expect(client.getSnapshot().reputation!.fast[0].id).toBe("b".repeat(64));
    await expect(client.setReputation("fast","person",target,"blocked","")).rejects.toThrow();
  },60000);
  it("обновляет и отзывает оценку без воскрешения при повторе старого пакета и после перезапуска",async()=>{
    const {author,reader,sender}=await paired();
    expect(await reader.receiveFastReputation()).toBe("accepted");
    const recipient=reader.getSnapshot().profiles!.fast.id;
    await author.trustContact("fast",await reader.exportCard("fast"),recipient);
    async function transmit(withdraw=false) {
      state.requests=[];
      await author.prepareFastReputation(recipient,"person",target,withdraw);
      await author.sendPreparedFastReputation();
      const {token}=state.requests.find(r=>r.op==="airReputationSend")!.arg as {token:string};
      state.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
      expect(await reader.receiveFastReputation()).toBe("accepted");
      return state.item;
    }
    const old=await transmit();
    expect(await reader.inspectSharedReputation("fast",old!.token)).toMatchObject({issuer:sender.id,mark:"caution"});
    await expect(author.exportReputation("fast","person",target)).rejects.toThrow(/Старый ручной формат/);
    expect((await reader.getReputationSummary("fast","person",target)).counts.caution).toBe(1);
    await author.setReputation("fast","person",target,"trusted","");
    await transmit();
    expect((await reader.getReputationSummary("fast","person",target)).counts).toEqual({trusted:1,caution:0,blocked:0});
    await transmit(true);
    expect(await reader.inspectSharedReputation("fast",state.item!.token)).toMatchObject({issuer:sender.id,mark:null,state:"revoked"});
    expect((await reader.getReputationSummary("fast","person",target)).counts).toEqual({trusted:0,caution:0,blocked:0});
    state.item=old;
    await reader.receiveFastReputation();
    expect((await reader.getReputationSummary("fast","person",target)).counts).toEqual({trusted:0,caution:0,blocked:0});
    reader.lock();await reader.unlock(options.password);
    expect((await reader.getReputationSummary("fast","person",target)).counts).toEqual({trusted:0,caution:0,blocked:0});
    const row=reader.getSnapshot().receivedReputation!.fast.at(-1)!;
    await expect(reader.removeReceivedReputation("fast",row.id)).rejects.toThrow(/историю/i);
  },60000);
  it("сохраняет до подтверждения, не раскрывает запись и не меняет сессию эфира",async()=>{
    const {reader,store,sender,token}=await paired();
    const before=reader.getSnapshot().airRevision;
    const beforeRow=store.readStored()!;
    expect(await reader.receiveFastReputation()).toBe("accepted");
    expect(store.readStored()!.vault).toBe(beforeRow.vault);
    expect(store.readStored()!.book).toBe(beforeRow.book);
    expect(store.readStored()!.reputation).not.toBe(beforeRow.reputation);
    expect(reader.getSnapshot().airRevision).toBe(before);
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect(JSON.stringify(store.readStored())).not.toContain(token);
    expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext","airReputationAck"]);
    expect(await reader.getReputationSummary("fast","person",target)).toMatchObject({
      counts:{trusted:0,caution:1,blocked:0},votes:[{issuer:sender.id,mark:"caution"}]});
    const revision=store.readStored()!.revision;
    state.requests=[];
    await reader.receiveFastReputation();
    expect(store.readStored()!.revision).toBe(revision);
    expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext","airReputationAck"]);
    reader.lock();
    expect(reader.getSnapshot().receivedReputationCount).toBeUndefined();
    await reader.unlock(options.password);
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect(reader.getSnapshot().airRevision).not.toBe(before);
  },30000);

  it("отклоняет чужую подпись и сохраняет запись при отказе диска без ACK",async()=>{
    const {reader,store}=await paired();
    state.item={...state.item!,sender:"b".repeat(64)};
    expect(await reader.receiveFastReputation()).toBe("rejected");
    expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext","airReputationDiscard"]);
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(0);
    state.requests=[];
    const valid=await paired();
    valid.store.fail();
    await expect(valid.reader.receiveFastReputation()).rejects.toThrow("Нет места");
    expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext"]);
    expect(store.readStored()).not.toBeNull();
  },30000);

  it("готовит отдельно, отправляет только при явном действии и прекращает при смене состояния",async()=>{
    const {author,reader}=await paired();
    const recipient=reader.getSnapshot().profiles!.fast.id;
    await author.trustContact("fast",await reader.exportCard("fast"),recipient);
    state.requests=[];
    await author.prepareFastReputation(recipient,"person",target);
    expect(state.requests).toEqual([]);
    const queued=author.sendPreparedFastReputation();
    expect(state.requests[0].op).toBe("airReputationSend");
    await expect(queued).resolves.toEqual({id:"queued"});
    expect(()=>author.sendPreparedFastReputation()).toThrow();
    await author.prepareFastReputation(recipient,"person",target);
    state.profile="anon";
    expect(()=>author.sendPreparedFastReputation()).toThrow();
    state.profile="fast";
    await author.prepareFastReputation(recipient,"person",target);
    author.lock();
    expect(()=>author.sendPreparedFastReputation()).toThrow();
    expect(state.requests.filter(r=>r.op==="airReputationSend")).toHaveLength(1);
  },30000);

  it("обновляет ревизию эфира при изменении контакта и карточки, а не при личной оценке",async()=>{
    const {reader,author,store}=await paired();
    const start=reader.getSnapshot().airRevision!;
    const contactBook=store.readStored()!.book;
    await reader.setReputation("fast","person",target,"trusted","");
    expect(reader.getSnapshot().airRevision).toBe(start);
    expect(store.readStored()!.book).toBe(contactBook);
    await reader.removeContact("fast",author.getSnapshot().profiles!.fast.id);
    expect(store.readStored()!.book).not.toBe(contactBook);
    const afterRemoval=reader.getSnapshot().airRevision!;
    expect(afterRemoval).toBeGreaterThan(start);
    await reader.rename("fast",{name:"Новое",callsign:"Эфир"});
    expect(reader.getSnapshot().airRevision).toBeGreaterThan(afterRemoval);
    reader.lock();
    expect(reader.getSnapshot().status).toBe("locked");
    expect(reader.getSnapshot().profiles).toBeUndefined();
  },30000);

  it("не подтверждает получение после удаления контакта во время сохранения",async()=>{
    const {reader,author}=await paired();
    let removing:Promise<void>|undefined;
    const stop=reader.subscribe(()=>{
      if(!removing && reader.getSnapshot().receivedReputationCount?.fast===1) {
        removing=reader.removeContact("fast",author.getSnapshot().profiles!.fast.id);
      }
    });
    try {
      await reader.receiveFastReputation().catch(()=>{});
      await removing;
      expect(removing).toBeDefined();
      expect(state.requests.some(r=>r.op==="airReputationAck")).toBe(false);
      expect((await reader.getReputationSummary("fast","person",target)).counts.caution).toBe(0);
    } finally { stop(); }
  },30000);

  it("оставляет подтверждённый документ в очереди при исчерпании лимита",async()=>{
    const {author,reader,sender}=await paired();
    for(let i=0;i<33;i++) {
      const id=(i+1).toString(16).padStart(64,"0");
      await author.setReputation("fast","person",id,"trusted","");
      const token=await author.exportReputation("fast","person",id);
      state.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
      state.requests=[];
      if(i<32) {
        expect(await reader.receiveFastReputation()).toBe("accepted");
        expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext","airReputationAck"]);
      } else {
        await expect(reader.receiveFastReputation()).rejects.toThrow(/лимит|оценк/i);
        expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext"]);
        expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(32);
        expect(reader.getSnapshot().reputationDeliveryError).toContain("место");
        const oldest=reader.getSnapshot().receivedReputation!.fast[0].id;
        const airRevision=reader.getSnapshot().airRevision;
        await reader.removeReceivedReputation("fast",oldest);
        expect(reader.getSnapshot().airRevision).toBe(airRevision);
        state.requests=[];
        expect(await reader.receiveFastReputation()).toBe("accepted");
        expect(state.requests.map(r=>r.op)).toEqual(["airReputationNext","airReputationAck"]);
        expect(reader.getSnapshot().reputationDeliveryError).toBeUndefined();
      }
    }
  },30000);
});
