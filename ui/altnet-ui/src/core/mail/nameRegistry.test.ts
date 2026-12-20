import {afterEach,describe,expect,it,vi} from "vitest";
import {fingerprint,keypair} from "../identity/accountCrypto";
import * as files from "../identity/fileTransfer";
import {accountService} from "../identity/accountService";
import {inspectNameVote,makeRoster,NAME_WINDOW,quorum,signNameVote,verifyReady,type NameVote} from "../identity/nameVote";
import {inspectRegistry,nameRegistry,registeredOwner,registryGuard,registryProgress,type Registry} from "./nameRegistry";
import type {MailBook} from "./mailbox";

async function setup(){
  const keys=await Promise.all(Array.from({length:5},()=>keypair()));
  const group=await Promise.all(keys.map(async(k,i)=>({id:String(i+1).repeat(64),device:await fingerprint(k.x),key:k.x})));
  const members=group.slice(0,4);
  const roster=await makeRoster("anon",members);
  const r:Registry={...roster,admit:[],votes:[]};
  const owner=group[4].id,name="evgeniy",until=Date.now()+NAME_WINDOW;
  const ballot=async(i:number,edit:Partial<NameVote>={})=>{
    const vote:NameVote={domain:r.domain,profile:r.profile,owner,name,device:group[i].device,witness:group[i].id,kind:"bound",until:0,...edit};
    return {vote,token:await signNameVote(vote,keys[i])};
  };
  return {r,group,keys,owner,name,until,ballot};
}
afterEach(()=>vi.restoreAllMocks());

describe("Реестр имён",()=>{
  it("закрепляет один состав независимо от порядка, отклоняет повторный профиль и устройство",async()=>{
    const {r,group}=await setup();
    expect((await makeRoster("anon",[...r.members].reverse())).domain).toBe(r.domain);
    expect((await makeRoster("fast",r.members)).domain).not.toBe(r.domain);
    expect(quorum(r)).toBe(3);
    expect(quorum(await makeRoster("anon",group))).toBe(4);
    await expect(makeRoster("anon",group.slice(0,3))).rejects.toThrow();
    await expect(makeRoster("anon",[...r.members,{...group[4],id:group[0].id}])).rejects.toThrow();
    await expect(makeRoster("anon",[...r.members,{...group[0],id:group[4].id}])).rejects.toThrow();
    await expect(makeRoster("anon",[...r.members,{...group[4],key:group[0].key}])).rejects.toThrow();
  });
  it("при разрыве 2 + 2 ни одна сторона не подтверждает имя даже при повторе голоса",async()=>{
    const {r,ballot,group,owner,name}=await setup();
    const a=await ballot(0),b=await ballot(1),c=await ballot(2),d=await ballot(3);
    for(const votes of [[a,b,a],[c,d,d]]){
      const book=await inspectRegistry({...r,votes},"anon");
      expect(registeredOwner(book,name)).toBeUndefined();
      expect(()=>registryGuard(book,name)).toThrow();
    }
    const joined=await inspectRegistry({...r,votes:[a,b,c]},"anon");
    expect(registryGuard(joined,name,owner)).toBe(owner);
    expect(()=>registryGuard(joined,name,group[1].id)).toThrow();
  });
  it("не принимает подменённую подпись, чужой профиль, состав и неподписанные поля",async()=>{
    const {r,group,ballot,name,owner}=await setup();
    const b=await ballot(0);
    const broken=b.token.slice(0,-5)+(b.token.at(-5)==="a"?"b":"a")+b.token.slice(-4);
    await expect(inspectNameVote(r,broken)).rejects.toThrow();
    await expect(inspectNameVote(await makeRoster("fast",r.members),b.token)).rejects.toThrow();
    await expect(inspectNameVote(await makeRoster("anon",group.slice(1)),b.token)).rejects.toThrow();
    await expect(inspectNameVote(r,(await ballot(4)).token)).rejects.toThrow();
    const checked=await inspectRegistry({...r,votes:[{...b,vote:{...b.vote,owner:group[1].id,name:"other"}}]},"anon");
    expect(checked.votes[0].vote).toMatchObject({name,owner});
    await expect(ballot(0,{name:"еvgeniy"})).rejects.toThrow();
  });
  it("не засчитывает согласия как регистрацию и проверяет срок, имя, владельца и состав",async()=>{
    const {r,group,ballot,name,owner,until}=await setup();
    const votes=await Promise.all([0,1,2].map(i=>ballot(i,{kind:"ready",until})));
    const tokens=votes.map(b=>b.token);
    const pending=await inspectRegistry({...r,votes,task:{name,register:true,until}},"anon");
    expect(registryProgress(pending,owner)).toMatchObject({ready:3,bound:0,finished:false});
    expect(()=>registryGuard(pending,name)).toThrow();
    await verifyReady(r,tokens,owner,name,until);
    await expect(verifyReady(r,[tokens[0],tokens[1],tokens[1]],owner,name,until)).rejects.toThrow();
    await expect(verifyReady(r,tokens,group[0].id,name,until)).rejects.toThrow();
    await expect(verifyReady(r,tokens,owner,"other",until)).rejects.toThrow();
    vi.spyOn(Date,"now").mockReturnValue(until);
    await expect(verifyReady(r,tokens,owner,name,until)).rejects.toThrow();
    expect((await inspectRegistry(pending,"anon")).votes).toHaveLength(0);
  });
  it("отклоняет второй окончательный голос за другого владельца или другое имя",async()=>{
    const {r,group,ballot}=await setup();
    for(const conflict of [{owner:group[1].id},{name:"another"}]){
      const votes=[await ballot(0),await ballot(0,conflict)];
      await expect(inspectRegistry({...r,votes},"anon")).rejects.toThrow();
    }
  });
  it("два соперника при разрыве 2 + 2 ждут, после истечения согласий один собирает кворум",async()=>{
    const {r,keys,group,name,until}=await setup();
    const first=group[4],second={id:"6".repeat(64),device:"7".repeat(64)};
    const people=[first,second];
    const contacts=people.map(p=>({id:p.id,devices:[{id:p.device}]}));
    const reputation=people.map(p=>({id:p.id,kind:"person",mark:"trusted"}));
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:{contacts}},reputation:{anon:reputation}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"endorseName").mockImplementation(v=>signNameVote(v,keys[group.findIndex(p=>p.id===v.witness)]));
    let message="",seq=0;
    const replies:string[]=[];
    const transfer={readIntroduction:async()=>message,postIntroduction:async(s:string,_:number,guard:()=>void)=>{
      guard();replies.push(...JSON.parse(s).tokens);
    }};
    vi.spyOn(files,"fileTransfer").mockReturnValue(transfer as unknown as ReturnType<typeof files.fileTransfer>);
    const witnesses=group.slice(0,4).map(self=>{
      let book={registry:{...r,admit:people.map(p=>p.id)},settings:{blocked:[]}} as unknown as MailBook;
      return nameRegistry({profile:"anon",self,signal:new AbortController().signal,check:()=>{},snapshot:()=>book,
        update:async edit=>{book=edit(book);}});
    });
    async function ask(i:number,person:number,expiry:number,proof:string[]=[]){
      message=JSON.stringify({domain:r.domain,name,register:true,until:expiry,proof});
      const offer={id:String(++seq),delivery:{scope:"mail-registry",caption:"names-q:"+expiry+":test"}} as files.Offer;
      return witnesses[i].poll(people[person],[offer]);
    }
    for(let i=0;i<4;i++)expect(await ask(i,i<2?0:1,until)).toBe(0);
    expect(replies).toHaveLength(4);
    // Даже после восстановления связи собрать чужие согласия в свою заявку нельзя.
    const mixed=replies.splice(0,4);
    expect(await ask(0,0,until,mixed.slice(0,3))).toBe(1);
    for(let i=0;i<4;i++)expect(await ask(i,i<2?1:0,until)).toBe(0);
    expect(replies).toHaveLength(0);
    vi.spyOn(Date,"now").mockReturnValue(until);
    const fresh=until+NAME_WINDOW;
    for(let i=0;i<3;i++)expect(await ask(i,0,fresh)).toBe(0);
    const proof=replies.splice(0,3);
    await verifyReady(r,proof,first.id,name,fresh);
    for(let i=0;i<3;i++)expect(await ask(i,0,fresh,proof)).toBe(0);
    const votes=await Promise.all(replies.map(t=>inspectNameVote(r,t)));
    expect(registeredOwner({...r,votes},name)).toBe(first.id);
    replies.length=0;
    for(let i=0;i<3;i++)expect(await ask(i,1,fresh)).toBe(0);
    expect(replies).toEqual(votes.map(b=>b.token));
  });
  it("при сбое сохранения не выдаёт голос и не начинает вторую заявку",async()=>{
    const {r,keys,group,name}=await setup();
    const self=group[0];
    const me={id:self.id,deviceId:self.device,primary:true,contacts:[],devices:[{id:self.device,key:self.key}]};
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:me}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    const signer=vi.spyOn(accountService,"endorseName").mockImplementation(v=>signNameVote(v,keys[0]));
    let book={registry:r,pins:[],settings:{blocked:[]}} as unknown as MailBook;
    const api=nameRegistry({profile:"anon",self,signal:new AbortController().signal,check:()=>{},snapshot:()=>book,
      update:async edit=>{
        const next=edit(book);
        if(next.registry?.votes.length)throw Error("disk");
        book=next;
      }});
    await expect(api.request(name,true)).rejects.toThrow("disk");
    expect(book.registry?.votes).toHaveLength(0);
    await expect(api.request("another",true)).rejects.toThrow();
    expect(signer).toHaveBeenCalledTimes(1);
    await expect(api.admit(group[4].id,true)).rejects.toThrow();
  });
});
