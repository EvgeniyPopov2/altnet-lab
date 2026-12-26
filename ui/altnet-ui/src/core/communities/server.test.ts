import {patrolAllowed} from "./server";
import {defaults,reminders} from "./alerts";
import {ticket} from "./management";
import {describe,expect,it,vi} from "vitest";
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
    id=Math.max(id,h().seq,Date.now());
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
  it("два старших модератора могут действовать одновременно, но не против друг друга",async()=>{
    const c=await club();
    c.grant(3,"writer");c.grant(2,"moderator");
    const role=c.badge("Дежурный",["post","mute","erase"]);
    c.assign(1,role);c.assign(2,role);
    c.set({type:"defense",strict:true,autonomous:true});
    expect(c.send(3)).toBe(true);
    const b=c.board(3),subject=b.epoch,stamp=b.seq,id=b.posts[0].id;
    const mute={type:"patrol" as const,act:"mute" as const,subject,id:0,end:stamp+600000};
    const erase={...mute,act:"erase" as const,id};
    for(const n of [1,2]){
      const actor=c.member(n).epoch;
      expect(patrolAllowed(b,actor,1,mute,stamp)).toBe(true);
      expect(patrolAllowed(b,actor,1,erase,stamp)).toBe(true);
      expect(patrolAllowed(b,actor,1,{...mute,subject:c.member(3-n).epoch},stamp)).toBe(false);
      expect(patrolAllowed(b,actor,1,{...erase,id:id+1},stamp)).toBe(false);
    }
    const rev=b.portal!.rev;
    expect(c.send(1,mute,1,rev)).toBe(true);
    expect(c.send(2,erase,1,rev)).toBe(true);
    expect(c.h().posts).toHaveLength(0);
    expect(c.send(3)).toBe(false);
    expect(c.h().server!.audit.slice(-2).map(a=>a.action)).toEqual(["mute","erase"]);
  });
  it("не принимает чужую команду, продление паузы и решение после отзыва",async()=>{
    const c=await club();
    c.assign(1,c.badge("Дежурный",["post","mute"]));
    c.set({type:"defense",strict:false,autonomous:true});
    const b=c.board(2),stamp=b.seq,policy=b.portal!.rev;
    const r={type:"patrol" as const,act:"mute" as const,subject:b.epoch,id:0,end:stamp+60000};
    const e={id:stamp,policy,srv:r,text:"Действие",channel:1};
    expect(allowedCopy(b,c.peer(1),e,false,stamp)).toBe(true);
    expect(allowedCopy(b,c.peer(1),e,true,stamp)).toBe(false);
    expect(allowedCopy(b,c.peer(1),{...e,channel:55},false,stamp)).toBe(false);
    expect(allowedCopy(b,c.peer(1),{...e,srv:{...r,end:stamp+3600001}},false,stamp)).toBe(false);
    expect(allowedCopy(b,c.peer(1),e,false,r.end)).toBe(false);
    expect(c.send(2,r)).toBe(false);
    expect(c.send(1,{...r,end:stamp+7200000})).toBe(false);
    c.set({type:"defense",strict:false,autonomous:false});
    expect(c.board(2).portal?.duty).toBeUndefined();
    expect(c.send(1,r,1,policy)).toBe(false);
    expect(c.send(1,r)).toBe(false);
    expect(c.send(2)).toBe(true);
  });
  it("ограничивает автономные действия кругом взаимного хранения и сроком допуска",async()=>{
    const c=await club();
    c.grant(3,"writer",false);
    c.set({type:"defense",strict:false,autonomous:true});
    expect(c.send(3)).toBe(true);
    const b=c.board(1);
    expect(b.posts[0].subject).toBeUndefined();
    expect(b.portal!.duty!.grants[0].targets).toEqual([c.member(2).epoch]);
    expect(c.board(3).portal?.duty).toBeUndefined();
    expect(c.send(1,{type:"patrol",act:"erase",subject:c.member(3).epoch,id:b.posts[0].id,end:b.seq+60000})).toBe(false);
    const d=b.portal!.duty!;
    const p={id:b.seq,policy:b.portal!.rev,text:"Сообщение",channel:1};
    expect(allowedCopy(b,c.peer(2),p,true,d.expires-1)).toBe(true);
    expect(allowedCopy(b,c.peer(2),p,true,d.expires)).toBe(false);
    d.expires++;
    expect(()=>parsePacket(b)).toThrow();
  });
  it("истёкшая команда не мешает доставить следующую запись",async()=>{
    const c=await club();
    c.assign(1,c.badge("Дежурный",["post","mute"]));
    c.set({type:"defense",strict:true,autonomous:true});
    const local=enqueueText(c.connect(1),tag,c.peer(0),1,"Позже");
    const s=streamFor(local,tag,c.peer(0),false)!;
    const message=s.pending[0];
    const old:Entry={...message,id:message.id-1,text:"Действие",srv:{
      type:"patrol",act:"mute",subject:c.member(2).epoch,id:0,end:Date.now()-1}};
    expect(readyPacket(local,{...s,pending:[old,message]})).toMatchObject({kind:"chat",entries:[message]});
  });
  it("отклоняет повторы и ставит на паузу только отправителя",async()=>{
    const c=await club();
    c.set({type:"defense",strict:true,autonomous:false});
    expect(c.send(2)).toBe(true);
    expect(c.send(2)).toBe(false);
    expect(c.h().posts).toHaveLength(1);
    expect(c.h().server!.audit.at(-1)?.action).toBe("spam");
    expect(c.board(2).portal!.until).toBe(c.h().seq+300000);
    expect(c.send(1)).toBe(true);
    checkedStore(c.inspect());
  });
  it("ссылки нельзя использовать для выдачи прав модератора и после отзыва",async()=>{
    const c=await club();
    c.grant(3,"removed",false);
    const issue={op:"issue" as const,peer:c.peer(3),role:"writer" as const,minutes:60,nonce:crypto.randomUUID()};
    expect(()=>c.edit({...issue,role:"moderator"})).toThrow();
    expect(()=>c.edit({...issue,review:true})).toThrow();
    c.edit(issue);
    const pass=c.h().passes![0];
    expect(ticket(c.h(),pass,"Клуб")).toMatchObject({name:"Клуб",role:"writer",server:true});
    c.edit({op:"cancel",seq:pass.seq});
    expect(()=>ticket(c.h(),pass,"Клуб")).toThrow();
  });
  it("напоминает только после подтверждения, учитывает тишину, перенос и отмену",async()=>{
    const c=await club();
    const start=Date.now()+3600000;
    const id=c.set({type:"event",channel:1,request:{type:"schedule",event:{...event(),start}}});
    const now=new Date(start-600000);
    const count=(options:Partial<typeof defaults>={})=>reminders(c.board(2),1,{...defaults,...options},"Маяк",now).length;
    expect(count()).toBe(0);
    expect(c.send(2,{type:"rsvp",id,version:id,going:true})).toBe(true);
    expect(count()).toBe(1);
    const minute=now.getHours()*60+now.getMinutes();
    expect(count({quiet:true,start:(minute+1439)%1440,end:(minute+1)%1440})).toBe(0);
    expect(count({reminder:5})).toBe(0);
    expect(count({reminder:0})).toBe(0);
    expect(count({mode:"none"})).toBe(0);
    const version=c.set({type:"revise",id,event:{...event(),start:start+60000}});
    expect(count()).toBe(0);
    expect(c.send(2,{type:"rsvp",id,version,going:true})).toBe(true);
    expect(count()).toBe(1);
    c.set({type:"event",channel:1,request:{type:"cancel",id,version}});
    expect(count()).toBe(0);
  });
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

describe("Закрытые показы по расписанию",()=>{
  const films=[
    {title:"Маяк",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"},
    {title:"Север",cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe"}
  ];
  async function show(){
    const c=await club(),spec=event();
    const create={type:"plan" as const,event:spec,channel:1,invited:[c.member(2).epoch,c.member(3).epoch],films};
    const id=c.set(create),ref={id,version:id};
    const vote=(n:number,choice:number)=>c.send(n,{...ref,type:"cinemaVote",choice});
    const rsvp=(n:number,going=true)=>c.send(n,{...ref,type:"rsvp",going});
    const view=(n:number)=>c.board(n).portal!.events[0];
    const start={op:"screen" as const,channel:1,planned:ref,cid:films[0].cid};
    return {...c,create,ref,vote,rsvp,view,start,spec};
  }
  it("скрывает приглашение даже от модератора, проверяет голос и формат пакета",async()=>{
    const c=await show();
    expect(c.view(1)).toBeUndefined();
    expect(c.vote(1,2)||c.rsvp(1)).toBe(false);
    expect(c.vote(3,2)).toBe(true);
    expect(c.vote(3,2)).toBe(true);
    expect(c.view(3).programme).toEqual({films,votes:[0,1],mine:2});
    expect(c.view(2).programme?.mine).toBe(0);
    expect(c.vote(3,1)).toBe(true);
    expect(c.view(2).programme!.votes).toEqual([1,0]);
    expect(c.vote(3,0)).toBe(true);
    expect(c.view(2).programme!.votes).toEqual([0,0]);
    expect(c.vote(3,3)).toBe(false);
    const b=c.board(2);parsePacket(b);
    const p=b.portal!.events[0].programme!;
    for(const bad of [{invited:[]},{mine:1},{votes:[34,0]},{films:[films[0],films[0]]},{votes:[2]}]){
      expect(()=>parsePacket({...b,portal:{...b.portal,events:[{...c.view(2),programme:{...p,...bad}}]}})).toThrow();
    }
  });
  it("не принимает произвольный URL, двойной допуск, чужой канал и устаревшие правки",async()=>{
    const c=await show();
    for(const bad of [{invited:[]},{invited:[1]},{channel:123},{films:[]},{films:[films[1],films[1]]},
      {invited:[c.member(3).epoch,c.member(3).epoch]},{films:[{title:"Сайт",cid:"https://example.org"}]}]){
      expect(()=>c.set({...c.create,...bad})).toThrow();
    }
    expect(()=>c.set({type:"revise",id:c.ref.id,event:event()})).toThrow();
    expect(c.send(2,{type:"cinemaVote",id:c.ref.id,version:c.ref.id+1,choice:1})).toBe(false);
  });
  it("отзыв роли убирает голос и участие, повторный доступ не возвращает приглашение",async()=>{
    const c=await show();
    expect(c.vote(3,1)&&c.rsvp(3)).toBe(true);
    c.grant(3,"removed");c.grant(3,"reader");
    expect(c.view(3)).toBeUndefined();expect(c.rsvp(3)).toBe(false);
    expect(c.view(2).count).toBe(1);expect(c.view(2).programme!.votes).toEqual([0,0]);
    c.grant(2,"removed");
    expect(c.h().server!.events[0].cancelled).toBe(true);
  });
  it("напоминает участнику перед показом и в начале, соблюдает тишину и отмену встречи",async()=>{
    const c=await show(),when=c.spec.start;
    const at=(t:number,p={})=>reminders(c.board(2),1,{...defaults,...p},"",new Date(when+t));
    expect(at(-1000)).toHaveLength(0);
    expect(c.rsvp(2)).toBe(true);
    expect(at(-900001)).toHaveLength(0);
    for(const time of [-900000,0,119999]){
      expect(at(time)).toHaveLength(1);
      for(const p of [{mute:when+150000},{reminder:0},{mode:"none"},{cards:false},{banner:false,sound:false}])
        expect(at(time,p)).toHaveLength(0);
    }
    expect(at(120000)).toHaveLength(0);
    expect(c.rsvp(2,false)).toBe(true);expect(at(0)).toHaveLength(0);
    expect(c.rsvp(2)).toBe(true);
    c.set({type:"event",channel:1,request:{type:"cancel",...c.ref}});
    expect(at(0)).toHaveLength(0);expect(c.vote(2,2)).toBe(false);
  });
  it("фиксирует победителя в момент старта и блокирует подмену доступа и повторный запуск",async()=>{
    const c=await show();
    expect(c.vote(3,2)&&c.vote(2,1)).toBe(true);
    expect(()=>c.edit(c.start)).toThrow();
    const now=vi.spyOn(Date,"now").mockReturnValue(c.spec.start);
    try{
      expect(c.vote(2,2)).toBe(false);
      expect(()=>c.edit({...c.start,cid:films[1].cid})).toThrow();
      expect(()=>c.edit({...c.start,party:{closed:false,invited:[],choices:[]}})).toThrow();
      const session=c.edit(c.start);
      expect(c.board(1).cinema).toBeUndefined();
      expect(c.board(3).cinema!.session).toBe(session);
      expect(c.board(2).cinema!.audience!.closed).toBe(true);
      c.edit({op:"finish",session});
      expect(()=>c.edit(c.start)).toThrow();
    }finally{now.mockRestore();}
  });
});
