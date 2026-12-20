import {afterEach,describe,expect,it,vi} from "vitest";
import {createAccount,invitation,setMailName,signMailIntroduction} from "../identity/account";
import * as transfers from "../identity/fileTransfer";
import {random} from "../identity/accountCrypto";
import {checkChallenge,FIND_LIMIT,FIND_WINDOW,inspectIntroduction,matchesChallenge,type Challenge} from "../identity/mailIntroduction";
import {accountService} from "../identity/accountService";
import {defaults} from "./organizer";
import {mailDiscovery,type Search} from "./discovery";
import type {MailBook} from "./mailbox";

const opts={password:"Пароль для проверки 749",name:"Север",callsign:"Полюс",deviceName:"Станция"};
const p=(a:string,b:string)=>({id:a.repeat(64),device:b.repeat(64)});
const question=():Challenge=>({nonce:random(24),until:Date.now()+FIND_WINDOW,profile:"anon",
  name:"evgeniy",via:p("a","b"),requester:p("c","d")});

afterEach(()=>{vi.restoreAllMocks();});
describe("Знакомство по короткому адресу",()=>{
  it("подпись охватывает профиль, владельца устройства, имя, посредника и срок",async()=>{
    const a=await setMailName((await createAccount(opts)).session,"anon","north");
    const q=question();
    q.requester={id:a.session.personas.anon.id,device:a.session.deviceIds.anon};
    const ask=await signMailIntroduction(a.session,"ask",q);
    const opened=await inspectIntroduction(ask,"anon");
    expect(opened.sender).toEqual(q.requester);
    expect(opened.persona.mailName).toBeUndefined();
    expect(opened.persona.air).toBeUndefined();
    expect(opened.q.card).not.toBe(invitation(a.session,"anon"));
    await expect(inspectIntroduction(ask,"fast")).rejects.toThrow();
    await expect(signMailIntroduction(a.session,"answer",q)).rejects.toThrow();
    await expect(signMailIntroduction(a.session,"ask",{...q,requester:q.via})).rejects.toThrow();
    const b=await setMailName((await createAccount(opts)).session,"anon",q.name);
    await expect(signMailIntroduction(b.session,"answer",{...q,name:"wrong"})).rejects.toThrow();
    const answer=await signMailIntroduction(b.session,"answer",q);
    const result=await inspectIntroduction(answer,"anon");
    expect(result.persona.mailName).toBe(q.name);
    expect(matchesChallenge(q,result.q)).toBe(true);
    for(const delta of [{profile:"fast" as const},{requester:q.via},{nonce:random(24)},{name:"guest"},
      {via:{...q.via,device:q.requester.device}},{until:q.until-1}]){
      expect(matchesChallenge(q,{...q,...delta})).toBe(false);
    }
    const chunks=answer.split(".");
    chunks[2]=ask.split(".")[2];
    await expect(inspectIntroduction(chunks.join("."),"anon")).rejects.toThrow();
    await expect(inspectIntroduction("a".repeat(FIND_LIMIT+1),"anon")).rejects.toThrow();
    vi.spyOn(Date,"now").mockReturnValue(q.until);
    await expect(inspectIntroduction(answer,"anon")).rejects.toThrow();
  });
  it("отвергает искажённые адреса, просроченные запросы и смешение маршрутов",()=>{
    const q=question();
    for(const bad of [{until:Date.now()},{until:q.until+65000},{name:"еvgeniy"},{nonce:"x"},
      {via:{...q.via,device:""}},{via:q.requester},{via:{...q.via,extra:true}}]){
      expect(()=>checkChallenge({...q,...bad},"anon")).toThrow();
    }
    expect(()=>checkChallenge(q,"fast")).toThrow();
  });
  it("игнорирует ответ на другой запрос, пропускает испорченный пакет и останавливается при конфликте",async()=>{
    const q=question();
    const a=await setMailName((await createAccount(opts)).session,"anon",q.name);
    const b=await setMailName((await createAccount(opts)).session,"anon",q.name);
    const answers=[
      await signMailIntroduction(a.session,"answer",{...q,nonce:random(24)}),
      "invalid",
      await signMailIntroduction(a.session,"answer",q),
      await signMailIntroduction(b.session,"answer",q)
    ];
    const offers=answers.map((_,i)=>({id:String(i),delivery:{scope:"mail-find",caption:"find:"+q.until+":digest"}} as transfers.Offer));
    const read=vi.fn(async(o:transfers.Offer)=>answers[Number(o.id)]);
    vi.spyOn(transfers,"fileTransfer").mockReturnValue({readIntroduction:read} as unknown as ReturnType<typeof transfers.fileTransfer>);
    let state={settings:{...defaults(),acceptSearch:true},pins:[],searches:[{question:q,state:"waiting"}]} as unknown as MailBook;
    const client=mailDiscovery({profile:"anon",self:q.requester,signal:new AbortController().signal,
      check:()=>{},snapshot:()=>state,update:async edit=>{state=edit(state);}});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:{contacts:[
      {id:q.via.id,devices:[{id:q.via.device}]}]}},reputation:{anon:[{id:q.via.id,kind:"person",mark:"trusted"}]}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"mailOwners").mockReturnValue([]);
    await client.poll(q.via,[offers[0]]);
    expect(state.searches[0].state).toBe("waiting");
    await expect(client.poll(q.via,offers.slice(1,3))).rejects.toThrow();
    expect(state.searches[0].state).toBe("found");
    expect(state.searches[0].peer?.id).toBe(a.session.personas.anon.id);
    await client.poll(q.via,[offers[3]]);
    expect(state.searches[0]).toEqual({question:q,state:"conflict"});
    await expect(client.approve(q.nonce,a.session.personas.anon.id)).rejects.toThrow();
    expect(state.pins).toEqual([]);
  });
  it("не отправляет и не принимает запрос в обход блокировок и ранее закреплённого ключа",async()=>{
    const b=await setMailName((await createAccount(opts)).session,"anon","evgeniy");
    const q=question(),peer={id:b.session.personas.anon.id,device:b.session.deviceIds.anon};
    const answer=await signMailIntroduction(b.session,"answer",q);
    const row:Search={state:"found",question:q,proof:answer,peer};
    const state={settings:defaults(),pins:[],searches:[row]} as unknown as MailBook;
    const client=mailDiscovery({profile:"anon",self:q.requester,signal:new AbortController().signal,
      check:()=>{},snapshot:()=>state,update:async()=>{throw Error("unexpected write");}});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:{contacts:[
      {id:q.via.id,devices:[{id:q.via.device}]}]}},reputation:{anon:[{id:q.via.id,kind:"person",mark:"trusted"}]}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"mailOwners").mockReturnValue([]);
    const trust=vi.spyOn(accountService,"trustContact").mockResolvedValue(undefined);
    expect(client.enabled(q.via)).toBe(false);
    state.settings.relaySearch=true;
    expect(client.enabled(q.via)).toBe(true);
    expect(client.enabled({...q.via,device:q.requester.device})).toBe(false);
    for(const id of [peer.id,q.via.id]){
      state.settings.blocked=[id];
      await expect(client.approve(q.nonce,peer.id)).rejects.toThrow();
    }
    await expect(client.ask("evgeniy@mail.alt",q.via)).rejects.toThrow();
    state.settings.blocked=[];
    state.pins=[{name:q.name,id:q.via.id}];
    await expect(client.approve(q.nonce,peer.id)).rejects.toThrow();
    expect(trust).not.toHaveBeenCalled();
  });
});
