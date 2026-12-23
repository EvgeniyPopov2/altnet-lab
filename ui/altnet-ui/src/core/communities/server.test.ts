import {describe,expect,it} from "vitest";
import {fixture} from "./groupFixture";
import {activate,allowed,applyEdit,checkedStore,emptyRooms,enqueueText,forgetUnsent,hosted,mergeLetter,parsePacket,
  readyPacket,receiveBatch,shareable,snapshotFor,streamFor,type Edit,type Entry,type Role,type Store} from "./rooms";
import {channelTargets} from "./channelFiles";
import {allowedCopy} from "./keepers";
import {capabilities,portalWrite,writes,type Power,type ServerChange,type ServerRequest} from "./server";

const tag="c123456789012347";
const event=()=>({title:"Показ",detail:"Вместе",kind:1,start:Date.now()+3600000,duration:90});
async function club(){
  const {peer,view,stores}=await fixture(true);
  const owner={...view(0),showcase:{glyph:"wave" as const,palette:"amber" as const,bio:"",
    items:[{cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"#"+tag+" ◈1a Клуб"}]}};
  let state=emptyRooms(),id=Date.now();
  const h=()=>hosted(state,tag);
  const edit=(a:Edit)=>{state=applyEdit(state,owner,tag,a);return h().seq;};
  const set=(change:ServerChange)=>edit({op:"server",version:h().seq,change});
  const board=(n:number)=>snapshotFor(h(),peer(n));
  const member=(n:number)=>h().members.find(x=>x.id===peer(n).id)!;
  const grant=(n:number,role:Role,mesh=true)=>{
    edit({op:"grant",peer:peer(n),role,chat:true,mesh});
    if(role!=="removed")state=activate(state,peer(n),board(n));
    return member(n).epoch;
  };
  grant(1,"moderator");grant(2,"writer");grant(3,"reader");
  const badge=(name:string,allow:Power[])=>set({type:"badge",badge:{id:0,name,tone:2,allow}});
  const assign=(n:number,...roles:number[])=>set({type:"assign",epoch:member(n).epoch,roles});
  const send=(n:number,srv?:ServerRequest,channel=1,policy=h().server!.rev)=>{
    const row:Entry={id:++id,channel,policy,text:srv?"Действие":"Текст",...(srv?{srv}:{})};
    state=receiveBatch(state,owner,peer(n),{kind:"chat",tag,epoch:member(n).epoch,seq:id,entries:[row]});
    return member(n).declined!==id;
  };
  const publish=(local:Store,n=2)=>mergeLetter(local,{...peer(0),packet:board(n)});
  const connect=(n=2)=>activate(publish(emptyRooms(),n),peer(0),{kind:"chat",tag,epoch:member(n).epoch,seq:Date.now(),entries:[]});
  const inspect=()=>state;
  return {owner,view,peer,stores,h,edit,set,board,member,grant,badge,assign,send,publish,connect,inspect};
}

describe("Управление сообществом",()=>{
  it("скрывает категории, каналы, события и файлы до формирования конверта",async()=>{
    const c=await club(),role=c.badge("Ведущий",["post","files"]),low=c.badge("Ассистент",["post"]);
    c.assign(1,role);c.assign(2,low);
    const category=c.set({type:"category",category:{id:0,name:"Закрытая студия",gate:role}});
    const channel=c.edit({op:"channel",name:"Монтаж",min:"reader"});
    c.set({type:"route",route:{category,channel,gate:0,locked:false,slow:0}});
    c.edit({op:"post",channel,text:"Сценарий"});
    c.set({type:"event",channel,request:{type:"schedule",event:event()}});
    expect(c.board(1).portal?.events).toHaveLength(1);
    const b=c.board(2);
    expect(parsePacket(b)).toEqual(b);
    expect(JSON.stringify(b)).not.toMatch(/Закрытая|Сценарий|Монтаж|Показ|Ведущий/);
    expect(b.links?.[0].channels).toEqual([1]);
    expect(c.send(2,undefined,channel)).toBe(false);
    expect(channelTargets(c.inspect(),c.owner,c.peer(0),tag,channel).map(x=>x.id)).toEqual([c.peer(1).id]);
    expect(channelTargets(c.publish(emptyRooms()),c.view(2),c.peer(0),tag,channel)).toEqual([]);
    c.set({type:"order",id:role,step:1});
    expect(c.board(2).channels).toHaveLength(2);
    expect(channelTargets(c.publish(emptyRooms()),c.view(2),c.peer(0),tag,channel)[0].canSend).toBe(false);
    expect(()=>c.set({type:"forget",id:role})).toThrow();
    expect(()=>c.set({type:"uncategorize",id:category})).toThrow();
    expect(()=>c.set({type:"route",route:{category,channel:1,gate:0,locked:false,slow:0}})).toThrow();
  });
  it("объединяет права, но базовая роль ограничивает модерацию и запись",async()=>{
    const c=await club(),mod=c.badge("Ведущий",["erase","mute","events"]),author=c.badge("Автор",["post","files"]);
    c.assign(1,mod,author);c.assign(2,mod,author);c.assign(3,author);
    expect(capabilities(c.h().server!,c.member(2))).toEqual(["events","post","files"]);
    expect(c.send(3)).toBe(false);
    expect(c.send(2)).toBe(true);
    const id=c.h().posts[0].id;
    const owner=c.edit({op:"post",channel:1,text:"Основатель"});
    expect(c.send(1,{type:"erase",id:owner,reason:"Тест"})).toBe(false);
    expect(c.send(2,{type:"erase",id,reason:"Тест"})).toBe(false);
    c.grant(2,"moderator");
    expect(c.send(2)).toBe(true);
    const newer=c.h().posts.at(-1)!.id;
    expect(c.send(1,{type:"erase",id:newer,reason:"Равный"})).toBe(false);
    c.assign(2,author);
    expect(c.send(1,{type:"erase",id:newer,reason:"Ниже"})).toBe(true);
    expect(c.h().posts.some(p=>p.id===newer)).toBe(false);
    expect(c.h().server!.audit.at(-1)?.action).toBe("erase");
    c.grant(2,"removed");
    expect(c.board(2).portal).toBeUndefined();
    expect(c.board(2).channels).toEqual([]);
    c.grant(2,"reader");
    expect(c.board(2).portal!.badges).toEqual([]);
  });
  it("не отдаёт жалобы, голоса и действия модератора другим хранителям",async()=>{
    const c=await club();c.badge("Участник",["post"]);
    expect(c.send(2)).toBe(true);
    const b=c.board(1),id=b.posts[0].id;
    expect(parsePacket(b)).toEqual(b);
    const report={type:"report" as const,id,reason:"Частная жалоба"};
    const row={id:1,channel:1,srv:report,policy:b.portal!.rev,text:"Действие"};
    expect(shareable(row)).toBe(false);
    expect(allowedCopy(b,c.peer(2),row,true)).toBe(false);
    expect(c.send(3,report)).toBe(true);
    expect(c.send(3,report)).toBe(false);
    expect(JSON.stringify(c.board(1))).not.toContain("Частная жалоба");
    const ticket=c.h().server!.cases[0];
    c.set({type:"resolve",id:ticket.id,erase:true});
    expect(c.h().posts).toHaveLength(0);
    expect(c.h().server!.cases).toHaveLength(0);
  });
  it("ограничивает частоту публикаций, старые предложения и файлы у обеих сторон",async()=>{
    const c=await club();
    const rev=c.set({type:"route",route:{category:0,channel:1,gate:0,locked:false,slow:120}});
    expect(c.send(2)).toBe(true);
    expect(c.send(2)).toBe(false);
    const b=c.board(2),next=b.portal!.routes[0].next;
    expect(b.links).toEqual([]);
    expect(writes(c.h(),c.member(2),c.h().channels[0],true,next-1)).toBe(false);
    expect(portalWrite(b,1,true,next)).toBe(true);
    expect(allowed(c.h(),c.peer(2),{kind:"proposal",epoch:b.epoch,seq:1,channel:1,tag,text:"Предложение",remove:0,rev})).toBe(false);
    c.set({type:"restrict",epoch:b.epoch,minutes:60,reason:"Пауза"});
    c.grant(2,"writer",false);
    expect(c.board(2).portal!.until).toBeGreaterThan(next);
    c.set({type:"route",route:{category:0,channel:1,gate:0,locked:true,slow:0}});
    expect(c.send(1)).toBe(false);
    expect(c.send(2,undefined,1,rev)).toBe(false);
  });
  it("отклоняет старые ответы, повторное голосование и отмену чужой встречи",async()=>{
    const c=await club(),role=c.badge("Организатор",["events"]);
    c.assign(1,role);c.assign(2,role);
    expect(c.send(2,{type:"schedule",event:event()})).toBe(true);
    const id=c.h().server!.events[0].id;
    const reply={type:"rsvp" as const,id,version:id,going:true};
    expect(c.send(3,reply)).toBe(true);
    expect(c.send(3,reply)).toBe(true);
    expect(c.board(3).portal!.events[0]).toMatchObject({count:1,going:true});
    expect(c.send(1,{type:"cancel",id,version:id})).toBe(false);
    const version=c.set({type:"revise",id,event:{...event(),title:"Перенос"}});
    expect(c.send(3,reply)).toBe(false);
    expect(c.board(3).portal!.events[0].count).toBe(0);
    expect(c.send(2,{type:"cancel",id,version})).toBe(true);
    expect(c.send(3,{...reply,version})).toBe(false);
    c.set({type:"clearEvent",id});
    expect(c.board(2).portal!.events).toHaveLength(0);
    expect(c.send(2,{type:"schedule",event:{...event(),start:1}})).toBe(false);
  });
  it("изолирует устаревшие сообщения и сохраняет локальный текст при активной очереди",async()=>{
    const c=await club();
    c.badge("Пилот",["post"]);
    let local=enqueueText(c.connect(),tag,c.peer(0),1,"Первый");
    c.badge("Второй пилот",["post"]);
    local=c.publish(local);
    local=enqueueText(local,tag,c.peer(0),1,"Второй");
    const stream=()=>streamFor(local,tag,c.peer(0),false)!;
    const packet=readyPacket(local,stream())!;
    expect(packet.kind==="chat"&&packet.entries.map(e=>e.text)).toEqual(["Второй"]);
    if(packet.kind==="chat")local=activate(local,c.peer(0),packet);
    expect(stream().unsent?.[0].text).toBe("Первый");
    local=forgetUnsent(local,tag,c.peer(0),stream().unsent![0].id);
    expect(stream().unsent).toEqual([]);
    expect(checkedStore(local)).toBe(local);
  });
  it("отсекает чужой формат, отозванные версии и изменения со второго устройства",async()=>{
    const c=await club(),version=c.h().seq;
    const change={type:"look" as const,look:{tone:0,mood:0,rules:"Нормы",about:"Дом"}};
    c.set(change);
    expect(()=>c.edit({op:"server",version,change})).toThrow();
    expect(()=>applyEdit(c.inspect(),{...c.owner,primary:false},tag,{op:"server",version:c.h().seq,change})).toThrow();
    expect(()=>applyEdit(c.stores[0],c.owner,c.stores[0].hosted[0].tag,{op:"server",version:c.stores[0].hosted[0].seq,change})).toThrow();
    const b=c.board(1);
    expect(()=>parsePacket({...b,portal:{...b.portal,audit:[]}})).toThrow();
    expect(()=>parsePacket({...b,portal:{...b.portal,look:{...change.look,url:"outside"}}})).toThrow();
    expect(()=>parsePacket({...b,portal:{...b.portal,events:[{...event(),id:1,channel:999,version:1,manage:false,count:0,going:false,cancelled:false}]}})).toThrow();
  });
});
