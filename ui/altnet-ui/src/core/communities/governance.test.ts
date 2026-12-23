import {describe,expect,it,vi} from "vitest";
import type {ProfileView} from "../identity/accountService";
import {channelTargets} from "./channelFiles";
import type {Control,Power} from "./governance";
import {keeperFor,hello,receiveMirror,sentMirror} from "./keepers";
import {ticket,type MemberRole} from "./management";
import {activate,applyEdit,checkedStore,emptyRooms,hosted,mergeLetter,parsePacket,receiveBatch,redeem,shareable,snapshotFor,
  type Batch,type Edit,type Peer,type Role} from "./rooms";

const tag="c123456789012345";
const person=(n:number)=>({id:String(n).repeat(64),device:String(n+1).repeat(64)});
const [root,first,second,writer,reader]=[1,2,3,4,5].map(person);
const owner:ProfileView={...root,primary:true,deviceId:root.device,revision:1,displayName:"Высота",callsign:"Исток",fingerprint:root.id,devices:[],
  contacts:[first,second,writer,reader].map((p,i)=>({...p,displayName:"Имя",callsign:"Маяк"+i,fingerprint:p.id,revision:1,
    devices:[{id:p.device,label:"ПК",key:"test",revoked:false}]}))};
function fixture(){
  let s=emptyRooms(),n=Date.now();
  const room=()=>hosted(s,tag),view=(p:Peer)=>parsePacket(snapshotFor(room(),p)) as ReturnType<typeof snapshotFor>;
  const edit=(a:Edit)=>{s=applyEdit(s,owner,tag,a);};
  edit({op:"group",group:{name:"Сбор",icon:1,about:""},create:true});
  function add(peer:Peer,role:Role,mesh=false){
    edit({op:"grant",peer,role,mesh});
    s=activate(s,peer,view(peer));
  }
  function delegate(peer:Peer,allow:Power[]){
    edit({op:"delegate",peer,allow});return view(peer).desk?.revision??0;
  }
  add(first,"moderator");add(second,"moderator");add(writer,"writer");add(reader,"reader");
  function packet(p:Peer,value:string|Control,channel=1):Batch{
    const b=view(p),id=++n;
    return {kind:"chat",tag,epoch:b.epoch,seq:id,entries:[{id,channel,policy:b.access!.revision,
      ...(typeof value==="string"?{text:value}:{control:value,text:"Действие"})}]};
  }
  function deliver(p:Peer,b:Batch){
    s=receiveBatch(s,owner,p,b);
    expect(receiveBatch(s,owner,p,b)).toBe(s);
    return view(p).declined!==b.seq;
  }
  const act=(p:Peer,v:string|Control,c=1)=>deliver(p,packet(p,v,c));
  function apply(role:MemberRole="writer"){
    edit({op:"grant",peer:reader,role:"removed"});
    edit({op:"issue",peer:reader,role,review:true,minutes:5,nonce:crypto.randomUUID()});
    const h=room(),t=ticket(h,h.passes![0]);
    const b:Batch={kind:"chat",tag,epoch:t.epoch,seq:t.seq,entries:[],claim:"alt://community/v1/value"};
    const instant={...t};delete instant.review;
    expect(redeem(s,owner,reader,b,instant)).toBe(s);
    s=redeem(s,owner,reader,b,t);
    expect(redeem(s,owner,reader,b,t)).toBe(s);
    expect(view(reader).role).toBe("removed");
    return t;
  }
  return {room,view,add,delegate,edit,packet,act,apply,deliver,read:()=>s};
}

describe("Администраторы закрытой группы",()=>{
  it("два администратора одновременно видят заявку, первое решение окончательно",()=>{
    const a=fixture(),v=a.delegate(first,["admit"]),w=a.delegate(second,["admit"]);
    const t=a.apply();
    expect(a.view(first).desk?.requests).toEqual([{id:t.seq,role:"writer",name:"Маяк3",expires:t.expires}]);
    expect(a.view(second).desk?.requests).toHaveLength(1);
    expect(JSON.stringify(a.view(first))).not.toContain(reader.id);
    expect(a.view(writer)).not.toHaveProperty("desk");
    const approve={kind:"admit",id:t.seq,revision:v,accept:true} as const;
    const stale=a.packet(second,{...approve,revision:w,accept:false});
    expect(a.act(first,approve)).toBe(true);
    expect(a.deliver(second,stale)).toBe(false);
    expect(a.view(reader).role).toBe("writer");
    expect(a.room().log!.filter(l=>l.action==="approve")).toHaveLength(1);
    expect(a.room().passes).toEqual([]);
  });
  it("не допускает назначения модератора, обхода отзыва, подмены роли и устаревших команд",()=>{
    const a=fixture(),v=a.delegate(first,["admit"]),t=a.apply("moderator");
    const cmd={kind:"admit",revision:v,id:t.seq,accept:true} as const;
    expect(a.view(first).desk!.requests).toEqual([]);
    expect(a.act(first,cmd)).toBe(false);
    expect(a.act(writer,cmd)).toBe(false);
    expect(()=>a.delegate(writer,["review"])).toThrow();
    expect(()=>parsePacket({...a.packet(first,cmd),entries:[{...a.packet(first,cmd).entries[0],control:{...cmd,role:"moderator"}}]})).toThrow();
    expect(()=>a.delegate(second,["admit","admit"])).toThrow();
    a.edit({op:"decide",decision:{kind:"admit",id:t.seq,accept:false}});
    expect(a.view(reader).role).toBe("removed");
  });
  it("проверяет срок и действительность карточки заново при одобрении",()=>{
    const a=fixture(),v=a.delegate(first,["admit"]),t=a.apply();
    const cmd={kind:"admit",id:t.seq,accept:true} as const;
    const removed={...owner,contacts:owner.contacts.filter(p=>p.id!==reader.id)};
    expect(()=>applyEdit(a.read(),removed,tag,{op:"decide",decision:cmd})).toThrow();
    a.delegate(first,[]);a.delegate(first,["admit"]);
    expect(a.act(first,{...cmd,revision:v})).toBe(false);
    const clock=vi.spyOn(Date,"now").mockReturnValue(t.expires);
    try{
      expect(a.view(first).desk!.requests).toEqual([]);
      expect(()=>a.edit({op:"decide",decision:cmd})).toThrow();
    }finally{clock.mockRestore();}
  });
  it("защищает жалобы, не раскрывает заявителя и блокирует повторные обращения",()=>{
    const a=fixture(),revision=a.delegate(first,["review"]);
    a.act(writer,"Нарушение");const id=a.room().posts[0].id;
    const report={kind:"report",reason:"fraud",id} as const;
    expect(a.act(writer,report)).toBe(false);
    const b=a.packet(reader,report);
    expect(shareable(b.entries[0])).toBe(false);
    expect(a.deliver(reader,b)).toBe(true);
    expect(a.act(reader,report)).toBe(false);
    expect(a.view(reader).receipts).toEqual([{post:id,state:"open"}]);
    const desk=a.view(first).desk!;
    expect(desk.reports[0].reason).toBe("fraud");
    expect(JSON.stringify(desk)).not.toContain(reader.id);
    expect(a.view(writer)).not.toHaveProperty("receipts");
    expect(a.view(second)).not.toHaveProperty("desk");
    const verdict={kind:"review",id:desk.reports[0].id,revision,result:"erase"} as const;
    expect(a.act(second,verdict)).toBe(false);
    expect(a.act(first,verdict)).toBe(true);
    expect(a.room().posts).toEqual([]);
    expect(a.view(reader).receipts).toEqual([{post:id,state:"erase"}]);
    expect(JSON.stringify(a.room().log)).not.toContain("Нарушение");
  });
  it("жалобы на администратора получает только владелец, закрытый канал не выдаётся",()=>{
    const a=fixture(),revision=a.delegate(first,["review","restrict"]);
    a.act(second,"Запись");
    const id=a.room().posts[0].id;
    expect(a.act(reader,{kind:"report",id,reason:"abuse"})).toBe(true);
    expect(a.view(first).desk!.reports).toEqual([]);
    const ref=a.room().reports![0].id;
    expect(a.act(first,{kind:"review",revision,id:ref,result:"dismiss"})).toBe(false);
    expect(a.act(first,{kind:"restrict",revision,id,minutes:5})).toBe(false);
    a.edit({op:"decide",decision:{kind:"review",id:ref,result:"dismiss"}});
    expect(a.view(reader).receipts![0].state).toBe("dismiss");
    a.edit({op:"channel",name:"Команда",min:"moderator"});
    a.act(second,"Закрыто",a.room().channels[1].id);
    expect(a.act(reader,{kind:"report",id:a.room().posts.at(-1)!.id,reason:"abuse"})).toBe(false);
    expect(a.view(reader).posts).toHaveLength(1);
  });
  it("не допускает обхода паузы и не выдаёт больше суток администратору",()=>{
    const a=fixture(),revision=a.delegate(first,["restrict"]);
    a.act(writer,"Запись");
    const id=a.room().posts[0].id;
    const mute={kind:"restrict",revision,id,minutes:60} as const;
    expect(()=>parsePacket(a.packet(first,{...mute,minutes:1441}))).toThrow();
    expect(a.act(first,mute)).toBe(true);
    expect(a.act(first,mute)).toBe(false);
    expect(a.act(writer,"Нельзя")).toBe(false);
    expect(channelTargets(a.read(),owner,root,tag,1).find(p=>p.id===writer.id)?.canReceive).toBe(false);
    a.edit({op:"pause",peer:writer,minutes:0});
    expect(a.act(writer,"Можно")).toBe(true);
    expect(channelTargets(a.read(),owner,root,tag,1).find(p=>p.id===writer.id)?.canReceive).toBe(true);
  });
  it("пресекает частые публикации и не учитывает дубли доставки",()=>{
    const a=fixture();
    a.edit({op:"guard",strict:true});
    for(let i=0;i<10;i++)expect(a.act(writer,"Номер "+i)).toBe(true);
    expect(a.act(writer,"Ещё")).toBe(false);
    const until=a.view(writer).access!.until;
    const clock=vi.spyOn(Date,"now").mockReturnValue(until);
    try{expect(a.act(writer,"Снова")).toBe(true);}finally{clock.mockRestore();}
    expect(a.room().posts.length).toBe(11);
    expect(a.room().log?.filter(l=>l.action==="spam")).toHaveLength(1);
    expect(checkedStore(structuredClone(a.read()))).toEqual(a.read());
  });
  it("поток отклонённых команд не вытесняет журнал, каждая получает отказ",()=>{
    const a=fixture();
    a.edit({op:"pause",peer:writer,minutes:60});
    for(let i=0;i<210;i++)expect(a.act(writer,"Нельзя")).toBe(false);
    expect(a.room().log!.filter(l=>l.action==="denied")).toHaveLength(1);
    expect(a.room().log!.some(l=>l.action==="pause")).toBe(true);
    expect(a.room().posts).toEqual([]);
    const clock=vi.spyOn(Date,"now").mockReturnValue(Date.now()+61000);
    try{expect(a.act(writer,"Нельзя")).toBe(false);}finally{clock.mockRestore();}
    expect(a.room().log!.filter(l=>l.action==="denied")).toHaveLength(2);
  });
  it("сворачивает повторы в автономной переписке, оставляет квитанцию и скрывает служебные операции",async()=>{
    const a=fixture();
    a.add(first,"moderator",true);a.add(writer,"writer",true);
    const b=a.view(first);
    let s=mergeLetter(emptyRooms(),{...root,packet:b});
    s=activate(s,root,{kind:"chat",tag,epoch:b.epoch,entries:[],seq:1});
    const start=hello(s,tag,root,writer);
    s=sentMirror(s,writer,start);
    const mirror={...start,target:b.epoch,epoch:a.view(writer).epoch,seq:start.seq+1,boxes:["a","b","c"],
      entries:["ПРИВЕТ    всем","Привет всем","привет всем"].map((text,i)=>({text,id:i+1,channel:1,policy:1}))};
    s=await receiveMirror(s,writer,mirror,async()=>{throw Error();});
    const k=keeperFor(s,tag,root,writer)!;
    expect(k.saved).toHaveLength(2);expect(k.filter?.seen).toBe(3);
    expect(k.filter!.until).toBeGreaterThan(Date.now());
    expect(shareable({id:4,text:"Действие",channel:1,control:{kind:"report",id:1,reason:"spam"}})).toBe(false);
  });
});
