import {afterEach,describe,expect,it,vi} from "vitest";
import {createAccount,signMailIntroduction,setMailName} from "../identity/account";
import {accountService} from "../identity/accountService";
import {random,readUnverified} from "../identity/accountCrypto";
import {createChain,openAnswer,sealAnswer,MAX_RELAYS} from "../identity/mailChain";
import {inspectIntroduction,FIND_WINDOW,type MailPeer,type Challenge} from "../identity/mailIntroduction";
import * as transfers from "../identity/fileTransfer";
import {defaults} from "./organizer";
import {mailDiscovery} from "./discovery";
import type {MailBook} from "./mailbox";

const opts={password:"Пароль одноразовый тест 753",name:"Север",callsign:"Маяк",deviceName:"Станция"};
const p=(a:string,b:string)=>({id:a.repeat(64),device:b.repeat(64)});
const first=p("a","b"),second=p("c","d"),other=p("e","f");
async function setup(limit=2){
  const {session}=await createAccount(opts);
  const nonce=random(24);
  const requester={id:session.personas.anon.id,device:session.deviceIds.anon};
  const {chain,secret,salt}=await createChain(first,nonce,limit);
  const q:Challenge={profile:"anon",requester,via:first,chain,name:"evgeniy",nonce,until:Date.now()+FIND_WINDOW};
  const proof=await signMailIntroduction(session,"ask",q);
  return {q,requester,proof,nonce,secret,chain,salt};
}
function lab(self:MailPeer,neighbors:MailPeer[]){
  const state={settings:{...defaults(),chainSearch:true,relaySearch:true},searches:[],pins:[]} as unknown as MailBook;
  const client=mailDiscovery({profile:"anon",self,signal:new AbortController().signal,check:()=>{},
    snapshot:()=>state,update:async edit=>{Object.assign(state,edit(state));}});
  const contacts=neighbors.map(({id,device})=>({id,devices:[{id:device}]}));
  const reputation=neighbors.map(({id})=>({id,kind:"person",mark:"trusted"}));
  vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:{contacts}},reputation:{anon:reputation}} as unknown as ReturnType<typeof accountService.getSnapshot>);
  vi.spyOn(accountService,"verifyMailSource").mockResolvedValue(undefined);
  const owners=vi.spyOn(accountService,"mailOwners").mockReturnValue([]);
  const out:{device:string;wire:string}[]=[];
  const data=new Map<string,string>();
  vi.spyOn(transfers,"fileTransfer").mockImplementation((_,__,device)=>({
    readIntroduction:async(o:transfers.Offer)=>data.get(o.id),
    postIntroduction:async(wire:string,_until:number,verify:()=>void)=>{verify();out.push({device,wire});}
  } as unknown as ReturnType<typeof transfers.fileTransfer>));
  async function deliver(from:MailPeer,body:unknown){
    const id=random();
    data.set(id,JSON.stringify(body));
    await client.poll(from,[{id,delivery:{scope:"mail-find",caption:"find:"+(Date.now()+60000)+":digest"}} as transfers.Offer]);
  }
  return {out,state,deliver,owners,client};
}

afterEach(()=>vi.restoreAllMocks());
describe("Цепочка поиска почты",()=>{
  it("скрывает путь и карточку из ответа, не принимает чужой ключ, изменённый пакет и другой профиль",async()=>{
    const {proof,chain,secret,q,nonce,salt}=await setup();
    const raw=JSON.stringify(readUnverified(proof));
    for(const word of [first.id,first.device,secret,salt,"via","contacts","plans"])expect(raw).not.toContain(word);
    await expect(inspectIntroduction(proof,"fast",second)).rejects.toThrow();
    await expect(inspectIntroduction(proof,"anon")).rejects.toThrow();
    const user=await setMailName((await createAccount(opts)).session,"anon","evgeniy");
    const answer=await signMailIntroduction(user.session,"answer",{...q,via:second});
    const sealed=await sealAnswer(chain,answer);
    expect(sealed).not.toContain(answer);
    expect(sealed).not.toContain(user.session.personas.anon.id);
    expect(await openAnswer(chain,secret,sealed)).toBe(answer);
    const wrong=await createChain(first,nonce,2);
    await expect(openAnswer(wrong.chain,wrong.secret,sealed)).rejects.toThrow();
    const parts=sealed.split(".");
    parts[3]=(parts[3][0]==="A"?"B":"A")+parts[3].slice(1);
    await expect(openAnswer(chain,secret,parts.join("."))).rejects.toThrow();
    for(const n of [0,1,2.5,MAX_RELAYS+1])await expect(createChain(first,nonce,n)).rejects.toThrow();
  });
  it("без разрешения не пересылает, выбирает ровно одного соседа и не раскрывает адресную книгу",async()=>{
    const {requester,proof,salt,nonce,chain}=await setup();
    const {state,out,deliver}=lab(first,[requester,second,other]);
    const packet={kind:"find",hops:0,proof,salt};
    state.settings.chainSearch=false;
    await deliver(requester,packet);
    state.settings.chainSearch=true;
    await deliver(requester,{...packet,salt:random(24)});
    await deliver(second,packet);
    expect(out).toHaveLength(0);
    await deliver(requester,packet);
    await deliver(requester,packet);
    expect(out).toHaveLength(1);
    expect(JSON.parse(out[0].wire)).toEqual({kind:"find",hops:1,proof});
    const via=second.device===out[0].device?second:other;
    const fake=via===second?other:second;
    const reply={kind:"return",nonce,sealed:await sealAnswer(chain,"test")};
    await deliver(fake,reply);
    expect(out).toHaveLength(1);
    state.settings.blocked=[requester.id];
    await expect(deliver(via,reply)).rejects.toThrow();
    expect(out).toHaveLength(1);
    state.settings.blocked=[];
    await deliver(via,reply);
    await deliver(via,reply);
    expect(out).toHaveLength(2);
    expect(out[1]).toEqual({device:requester.device,wire:JSON.stringify(reply)});
    expect(state.searches[0].state).toBe("closed");
  });
  it("по достижении предела отправляет только известному владельцу, не идёт дальше при конфликте",async()=>{
    const {proof}=await setup();
    const {out,deliver,owners}=lab(second,[first,other]);
    const packet={kind:"find",hops:1,proof};
    await deliver(first,packet);
    owners.mockReturnValue([first,other].map(({id})=>({id,name:"Имя",revision:1})));
    await deliver(first,packet);
    owners.mockReturnValue([{id:other.id,name:"Имя",revision:1}]);
    await deliver(first,{...packet,hops:2});
    expect(out).toHaveLength(0);
    await deliver(first,packet);
    expect(out).toEqual([{device:other.device,wire:JSON.stringify({kind:"deliver",hops:2,proof})}]);
  });
  it("проходит четыре перехода без списка соседей и требует отдельного согласия в конце",async()=>{
    const {proof,requester,salt}=await setup(4);
    const recipient=p("3","4");
    const path=[requester,first,second,other,p("1","2"),recipient];
    let packet={kind:"find",hops:0,proof,salt};
    for(let i=1;i<=4;i++){
      vi.restoreAllMocks();
      const node=lab(path[i],[path[i-1],path[i+1]]);
      if(i===4)node.owners.mockReturnValue([{...recipient,name:"Владелец",revision:1}]);
      await node.deliver(path[i-1],packet);
      expect(node.out).toHaveLength(1);
      expect(node.out[0].device).toBe(path[i+1].device);
      packet=JSON.parse(node.out[0].wire);
      expect(packet).toEqual({kind:i===4?"deliver":"find",hops:i,proof});
    }
    vi.restoreAllMocks();
    const end=lab(recipient,[path[4]]);
    end.owners.mockReturnValue([{...recipient,name:"Владелец",revision:1}]);
    await end.deliver(path[4],packet);
    expect(end.state.searches).toHaveLength(0);
    end.state.settings.acceptSearch=true;
    end.state.settings.chainSearch=false;
    await end.deliver(path[4],packet);
    expect(end.state.searches).toHaveLength(0);
    end.state.settings.chainSearch=true;
    await end.deliver(path[4],packet);
    expect(end.state.searches[0].state).toBe("incoming");
    expect(end.state.searches[0].question.via).toEqual(path[4]);
    await end.client.dismiss(end.state.searches[0].question.nonce);
    await end.deliver(path[4],packet);
    expect(end.state.searches[0].state).toBe("closed");
    expect(end.out).toHaveLength(0);
  });
  it("не даёт закрепить подставной ответ и принимает корректный после него",async()=>{
    const {requester,q,chain,secret,nonce}=await setup();
    const {state,out,deliver}=lab(requester,[first,second]);
    state.searches=[{question:q,state:"waiting",secret}];
    const user=await setMailName((await createAccount(opts)).session,"anon","evgeniy");
    const forged=await signMailIntroduction(user.session,"answer",{...q,nonce:random(24)});
    await deliver(first,{kind:"return",nonce,sealed:await sealAnswer(chain,forged)});
    const answer=await signMailIntroduction(user.session,"answer",q);
    const packet={kind:"return",nonce,sealed:await sealAnswer(chain,answer)};
    await deliver(second,packet);
    expect(state.searches[0].state).toBe("waiting");
    await deliver(first,packet);
    expect(state.searches[0].state).toBe("found");
    expect(state.searches[0].secret).toBeUndefined();
    expect(state.pins).toEqual([]);
    expect(out).toHaveLength(0);
  });
});
