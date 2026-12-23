import {describe,it,expect,vi} from "vitest";
import {ticket,lease} from "./management";
import {allowedCopy} from "./keepers";
import {collectRelay,redeem} from "./rooms";
import {hosted,applyEdit,activate,snapshotFor,mergeLetter,receiveBatch,emptyRooms,parsePacket,checkedStore,enqueueText,streamFor,readyPacket,
  type Batch,type Peer,type Role,type Edit,type Store} from "./rooms";
import {defaults,eventRows,notify,validateLocal} from "./alerts";
import {enrollGroup,groups,watchRoom} from "./groups";
import type {ProfileView} from "../identity/accountService";
import type {Move} from "./forum";

const tag="c123456789012345",peer={id:"a".repeat(64),device:"b".repeat(64)},other={id:"7".repeat(64),device:"8".repeat(64)};
const owner:ProfileView={id:"c".repeat(64),deviceId:"d".repeat(64),primary:true,callsign:"Север",displayName:"Север",
  fingerprint:"c".repeat(64),devices:[{id:"d".repeat(64),key:"test",label:"Узел",revoked:false}],revision:2,
  contacts:[peer,other].map(p=>({id:p.id,displayName:"Контакт",callsign:"Орбита",fingerprint:p.id,revision:1,devices:[{id:p.device,label:"Узел",key:"test",revoked:false}]}))};
const root={id:owner.id,device:owner.deviceId};
const group={name:"Горы",about:"",icon:1};
const poll:Move={kind:"poll",topic:0,title:"Когда",multi:false,options:["Пт","Сб"]};
function setup(role:Role="writer"){
  let s=emptyRooms();
  function edit(e:Edit){s=applyEdit(s,owner,tag,e);}
  const room=()=>hosted(s,tag);
  const board=(p=peer)=>snapshotFor(room(),p);
  edit({op:"group",group,create:true});
  for(const p of [peer,other]){
    edit({op:"grant",peer:p,role:p===peer?role:"writer"});
    s=activate(s,p,board(p));
  }
  function move(m:Move,channel=1){edit({op:"forum",channel,move:m});}
  function command(id:number,m:Move,p:Peer=peer,ch=1):Batch{
    return {kind:"chat",tag,seq:id,epoch:board(p).epoch,entries:[{channel:ch,text:"Действие",id,move:m}]};
  }
  function send(b:Batch,p=peer){s=receiveBatch(s,owner,p,b);}
  return {edit,move,command,send,room,board,read:()=>s};
}

describe("Закрытая группа",()=>{
  it("читает приглашение только от нужного устройства, учитывает отказ и смену прав",()=>{
    const a=setup(),guest={...owner,id:peer.id,deviceId:peer.device,contacts:[owner]};
    let s=mergeLetter(emptyRooms(),{...root,packet:a.board()});
    const epoch=a.board().epoch;
    expect(groups(guest,s)[0].joined).toBe(false);
    expect(()=>enrollGroup(s,other,tag,epoch,true)).toThrow();
    s=enrollGroup(s,root,tag,epoch,true);
    expect(groups(guest,s)[0].joined).toBe(true);
    s=enrollGroup(s,root,tag,epoch,false);
    expect(groups(guest,s)).toEqual([]);
    expect(()=>enrollGroup(s,root,tag,epoch,true)).toThrow();
    a.edit({op:"grant",peer,role:"reader"});
    expect(groups(guest,mergeLetter(s,{...root,packet:a.board()}))[0].joined).toBe(false);
    expect(()=>a.edit({op:"disband"})).toThrow();
  });
  it("привязывает голос к отправителю, разрешает изменение и отзыв, не выдаёт реестр",()=>{
    const a=setup();a.move(poll);
    const id=a.room().forum!.polls[0].id;
    const vote=(choices:number[]):Move=>({kind:"vote",id,choices});
    const first=a.command(1,vote([0]));
    a.send(first);a.send(first);
    expect(a.board().forum!.polls[0]).toMatchObject({total:1,mine:[0],counts:[1,0]});
    expect(a.board(other).forum!.polls[0].mine).toEqual([]);
    expect(JSON.stringify(a.board(other))).not.toContain(peer.id);
    a.send(a.command(2,vote([1])));a.send(a.command(3,vote([0,1])));
    expect(a.board().declined).toBe(3);
    expect(a.board().forum!.polls[0].counts).toEqual([0,1]);
    a.send(a.command(4,vote([])));
    expect(a.board().forum!.polls[0].total).toBe(0);
    a.move({kind:"close",id});a.send(a.command(5,vote([1])));
    expect(a.board().declined).toBe(5);
    expect(a.board().forum!.polls[0].total).toBe(0);
    expect(()=>parsePacket({...a.board(),book:a.room().book})).toThrow();
    expect(()=>parsePacket({...first,entries:[{...first.entries[0],move:{...vote([1]),by:other.id}}]})).toThrow();
  });
  it("разделяет каналы, отвергает поддельное управление, закрытие и удаление темы",()=>{
    const a=setup();a.edit({op:"channel",name:"Только модераторы",min:"moderator"});
    const secret=a.room().channels[1].id;
    a.move({...poll,title:"Только модераторы"},secret);
    expect(JSON.stringify(a.board())).not.toContain("Только модераторы");
    a.move({kind:"topic",name:"Афиша",icon:0,id:0});
    const id=a.room().forum!.topics[0].id;
    a.send(a.command(10,{kind:"delete",id}));expect(a.board().declined).toBe(10);
    a.move({...poll,topic:id});a.edit({op:"post",channel:1,text:"Фильм",topic:id});
    a.move({kind:"lock",id,value:true});
    const b=a.command(11,{...poll,topic:id});b.entries.push({id:12,text:"Новая запись",channel:1});b.seq=12;
    a.send(b);
    expect(a.board()).toMatchObject({declined:11,chat:12});
    expect(a.board().posts.at(-1)?.text).toBe("Новая запись");
    expect(a.board().posts.at(-1)?.self).toBe(true);
    expect(a.board(other).posts.at(-1)?.self).toBeUndefined();
    a.move({kind:"delete",id});
    expect(a.board().forum).toBeUndefined();expect(a.board().posts).toHaveLength(1);
    expect(()=>parsePacket({...a.board(),posts:[{...a.board().posts[0],topic:id}]})).toThrow();
  });
  it("не отмечает другую задачу после сдвига, согласует независимые отметки",()=>{
    const a=setup();
    a.move({kind:"tasks",topic:0,title:"Планы",items:["Один","Два","Три"]});
    const list=()=>a.board().forum!.lists[0];
    const {id,rev}=list();
    const tick=(index:number):Move=>({kind:"tick",id,index,rev,done:true});
    a.send(a.command(1,tick(0)));
    a.send(a.command(1,tick(1),other),other);
    expect(list().items.map(i=>i.done)).toEqual([true,true,false]);
    a.move({kind:"item",id,index:0,label:"",rev:list().rev});
    a.send(a.command(2,tick(1)));expect(a.board().declined).toBe(2);
    expect(list().items[1]).toMatchObject({label:"Три",done:false});
  });
  it("запрещает запись читателю, обрабатывает выход и не принимает старую очередь",()=>{
    const a=setup("reader"),b=a.command(1,poll),before=a.read();
    a.send(b);expect(a.read()).toBe(before);
    a.send({...b,entries:[],quit:true});
    expect(a.board()).toMatchObject({role:"removed",channels:[],posts:[]});
    a.send(b);expect(a.room().forum).toBeUndefined();
  });
  it("разрешает удаление только модератору в правильном канале",()=>{
    const a=setup("moderator");
    a.edit({op:"post",text:"Спам",channel:1});
    const m:Move={kind:"erase",id:a.room().posts[0].id};
    a.send(a.command(1,m,other),other);
    expect(a.board(other).declined).toBe(1);
    a.edit({op:"channel",name:"Тест",min:"reader"});
    a.send(a.command(2,m,peer,a.room().channels[1].id));
    expect(a.board().declined).toBe(2);
    expect(a.room().posts.length).toBe(1);
    a.send(a.command(3,m));expect(a.room().posts).toEqual([]);
  });
  it("удалённый канал не блокирует очередь остальных каналов",()=>{
    const a=setup();
    a.edit({op:"channel",name:"Тест",min:"reader"});
    const packet=a.board(),channel=packet.channels[1].id;
    let s=mergeLetter(emptyRooms(),{...root,packet});
    s=activate(s,root,{kind:"chat",tag,entries:[],epoch:packet.epoch,seq:1});
    s=enqueueText(s,tag,root,channel,"Не переносить");
    s=enqueueText(s,tag,root,1,"Доставить");
    a.edit({op:"drop",channel});
    s=mergeLetter(s,{...root,packet:a.board()});
    const batch=readyPacket(s,streamFor(s,tag,root,false)!) as Batch;
    expect(batch.entries.map(e=>e.text)).toEqual(["Доставить"]);
  });
  it("снимает старый доступ после потери контакта без новой выдачи",()=>{
    const a=setup(),disconnected={...owner,contacts:[]};
    const s=applyEdit(a.read(),disconnected,tag,{op:"grant",peer,role:"removed"});
    expect(hosted(s,tag).members.find(m=>m.id===peer.id)?.role).toBe("removed");
    expect(()=>applyEdit(s,disconnected,tag,{op:"grant",peer,role:"writer"})).toThrow();
  });
  it("передаёт операции без повторов и отклоняет списки участников в сетевых данных",()=>{
    const a=setup("moderator"),packet=a.board();
    let s:Store=mergeLetter(emptyRooms(),{...root,packet});
    s=activate(s,root,{kind:"chat",tag,entries:[],epoch:packet.epoch,seq:1});
    s=enqueueText(s,tag,root,1,"",0,{kind:"topic",name:"План",id:0,icon:0});
    const b=readyPacket(s,streamFor(s,tag,root,false)!) as Batch;
    a.send(b);a.send(b);expect(a.board().forum!.topics).toHaveLength(1);
    s=mergeLetter(s,{...root,packet:a.board()});expect(s.streams![0].pending).toHaveLength(0);
    expect(()=>parsePacket({...a.board(),members:a.room().members})).toThrow();
    expect(()=>checkedStore({...s,watches:[{} as never]})).toThrow();
  });
});
describe("Управление и автономная работа",()=>{
  it("допуск выдаётся один раз указанному устройству и только в срок",()=>{
    const a=setup();
    a.edit({op:"grant",peer,role:"removed"});
    const issue=()=>a.edit({op:"issue",peer,role:"writer",minutes:5,nonce:crypto.randomUUID()});
    const pass=()=>ticket(a.room(),a.room().passes![0]);
    const claim=(epoch:number):Batch=>({kind:"chat",claim:"alt://community/v1/x",tag,epoch,seq:epoch+1,entries:[]});
    issue();const t=pass();
    expect(redeem(a.read(),owner,other,claim(t.seq),t)).toBe(a.read());
    expect(redeem(a.read(),owner,peer,claim(t.seq),{...t,role:"moderator"})).toBe(a.read());
    a.edit({op:"cancel",seq:t.seq});
    expect(redeem(a.read(),owner,peer,claim(t.seq),t)).toBe(a.read());
    issue();const later=pass();
    issue();const last=pass();
    expect(redeem(a.read(),owner,peer,claim(later.seq),later)).toBe(a.read());
    const clock=vi.spyOn(Date,"now").mockReturnValue(last.expires);
    try{expect(redeem(a.read(),owner,peer,claim(last.seq),last)).toBe(a.read());}
    finally{clock.mockRestore();}
    const accepted=redeem(a.read(),owner,peer,claim(last.seq),last);
    expect(hosted(accepted,tag).passes).toEqual([]);
    expect(redeem(accepted,owner,peer,claim(last.seq),last)).toBe(accepted);
    expect(hosted(accepted,tag).members.find(m=>m.id===peer.id)?.role).toBe("writer");
  });
  it("новая версия ролей отклоняет старую очередь и не повышает автора до модератора",()=>{
    const a=setup();
    expect(()=>a.edit({op:"policy",role:"writer",allow:["post","erase"]})).toThrow();
    expect(()=>a.edit({op:"policy",role:"reader",allow:["post"]})).toThrow();
    const stale=a.command(1,poll);
    a.edit({op:"policy",role:"writer",allow:["post"]});
    a.send(stale);
    expect(a.board().declined).toBe(1);
    const fresh=a.command(2,poll),policy=a.board().access!.revision;
    fresh.seq=3;fresh.entries[0].policy=policy;
    fresh.entries.push({id:3,channel:1,text:"Запись",policy});
    a.send(fresh);
    expect(a.board().declined).toBe(2);
    expect(a.board().forum).toBeUndefined();
    expect(a.board().posts.map(p=>p.text)).toEqual(["Запись"]);
    expect(()=>parsePacket({...a.board(),access:{...a.board().access,allow:["erase"]}})).toThrow();
  });
  it("не даёт управлять старым опросом после отзыва права создания",()=>{
    const a=setup();
    a.send(a.command(1,poll));
    const id=a.board().forum!.polls[0].id;
    a.edit({op:"policy",role:"writer",allow:["vote","tasks"]});
    for(const [seq,kind] of [[2,"close"],[3,"delete"]] as const){
      const command=a.command(seq,{kind,id});
      command.entries[0].policy=a.board().access!.revision;
      a.send(command);
      expect(a.board().declined).toBe(seq);
      expect(a.board().forum!.polls[0].closed).toBe(false);
    }
  });
  it("допускает для читателя только включённую функцию и видит его голос один раз",()=>{
    const a=setup("reader");
    a.move(poll);a.edit({op:"policy",role:"reader",allow:["vote"]});
    const b=a.board(),p=b.forum!.polls[0],vote=a.command(1,{kind:"vote",id:p.id,choices:[1]});
    vote.seq=2;vote.entries[0].policy=b.access!.revision;
    vote.entries.push({id:2,channel:1,text:"Не публиковать",policy:b.access!.revision});
    a.send(vote);a.send(vote);
    expect(a.board().forum!.polls[0].counts).toEqual([0,1]);
    expect(a.room().posts).toEqual([]);
  });
  it("запрет применяется у владельца, снимается по времени, журнал не содержит текста",()=>{
    const a=setup();
    a.edit({op:"pause",peer,minutes:5});
    const b=a.board(),policy=b.access!.revision;
    const message=(id:number):Batch=>({kind:"chat",tag,epoch:b.epoch,seq:id,entries:[{id,channel:1,text:"Частная запись",policy}]});
    a.send(message(1));expect(a.board().declined).toBe(1);
    const clock=vi.spyOn(Date,"now").mockReturnValue(b.access!.until);
    try{a.send(message(2));expect(a.room().posts).toHaveLength(1);}
    finally{clock.mockRestore();}
    expect(a.room().log!.some(l=>l.action==="denied")).toBe(true);
    expect(JSON.stringify(a.room().log)).not.toContain("Частная запись");
    expect(a.board()).not.toHaveProperty("log");
    expect(()=>parsePacket({...a.board(),passes:[]})).toThrow();
    for(let i=0;i<205;i++)a.edit({op:"pause",peer,minutes:i%2});
    expect(a.room().log).toHaveLength(200);
  });
  it("автономное разрешение ограничено сроком, ролью, общими каналами и видом действия",()=>{
    const a=setup("moderator");
    for(const p of [peer,other])a.edit({op:"grant",peer:p,role:p===peer?"moderator":"writer",mesh:true});
    a.edit({op:"channel",name:"Редакция",min:"moderator"});
    const b=a.board(),e={id:1,text:"Тест",channel:1};
    expect(allowedCopy(b,other,e,true,b.seq+lease-1)).toBe(true);
    expect(allowedCopy(b,other,e,true,b.seq+lease)).toBe(false);
    expect(allowedCopy(b,other,{...e,channel:b.channels[1].id},true)).toBe(false);
    expect(allowedCopy(b,other,{...e,move:{kind:"vote",id:2,choices:[1]}},true)).toBe(false);
    expect(allowedCopy(b,other,{...e,move:{kind:"topic",name:"Тема",id:0,icon:0}},false)).toBe(false);
    expect(allowedCopy(b,other,{...e,move:{kind:"topic",name:"Тема",id:0,icon:0}},true)).toBe(true);
  });
  it("курьер не может передать отзыв, заменить автора или вложить ещё один маршрут",async()=>{
    const a=setup();
    for(const p of [peer,other])a.edit({op:"grant",peer:p,role:"writer",mesh:true});
    const h=a.room(),s=activate(activate(a.read(),peer,snapshotFor(h,peer)),other,snapshotFor(h,other));
    const b:Batch={kind:"chat",tag,epoch:a.board().epoch,seq:3,entries:[],relay:{author:other,parcel:{after:0,upto:2,token:"alt://community/v1/x"}}};
    const msg={...a.command(2,poll,other),after:0};
    expect(await collectRelay(s,owner,peer,b,async()=>b)).toBe(s);
    expect(await collectRelay(s,owner,peer,b,async()=>({...msg,quit:true,entries:[]}))).toBe(s);
    expect(await collectRelay(s,owner,peer,b,async()=>({...msg,epoch:b.epoch}))).toBe(s);
    const ok=await collectRelay(s,owner,peer,b,async(author)=>{expect(author).toEqual(other);return msg;});
    expect(hosted(ok,tag).forum!.polls).toHaveLength(1);
    expect(await collectRelay(ok,owner,peer,b,async()=>msg)).toBe(ok);
    const second:Batch={...b,seq:4,relay:{author:other,parcel:{...b.relay!.parcel,after:2,upto:3}}};
    const next={...a.command(3,poll,other),after:2};
    const read=vi.fn(async()=>next);
    expect(await collectRelay(s,owner,peer,second,read)).toBe(s);
    expect(read).not.toHaveBeenCalled();
    const delivered=await collectRelay(ok,owner,peer,second,read);
    expect(hosted(delivered,tag).forum!.polls).toHaveLength(2);
    expect(await collectRelay(delivered,owner,peer,second,read)).toBe(delivered);
    expect(read).toHaveBeenCalledTimes(1);
    const gone=applyEdit(s,owner,tag,{op:"grant",peer:other,role:"removed"});
    expect(await collectRelay(gone,owner,peer,b,async()=>msg)).toBe(gone);
  });
});
describe("Локальные уведомления",()=>{
  const day=new Date(2026,1,1,12),midnight=new Date(2026,1,1,0);
  const e={seq:10,text:"@Север, пора",topic:10,by:"Имя",card:false};
  it("учитывает упоминания, границы слов, тихие часы и отдельные темы",()=>{
    const s={...defaults,mode:"mentions" as const,quiet:true,keywords:"встреча, фильм"};
    expect(notify(s,e,"Север",day)).toBe(true);
    expect(notify(s,e,"Север",midnight)).toBe(false);
    expect(notify(s,{...e,text:"@Северный"},"Север",day)).toBe(false);
    expect(notify(s,{...e,text:"Новый ФИЛЬМ"},"Север",day)).toBe(true);
    expect(notify({...s,topics:[10]},e,"Север",day)).toBe(false);
    expect(notify({...s,mute:+day+1},e,"Север",day)).toBe(false);
    expect(notify({...s,cards:false},{...e,card:true},"Север",day)).toBe(false);
  });
  it("не передаёт настройки в подписанную версию и не откатывает прочитанное",()=>{
    const a=setup();a.edit({op:"post",text:"Своё",channel:1});
    const key={tag,id:owner.id,channel:1};
    const s=watchRoom(watchRoom(a.read(),key,99,{...defaults,keywords:"частное"}),key,12);
    expect(s.watches![0].seen).toBe(99);
    expect(eventRows(hosted(s,tag),1)).toHaveLength(0);
    expect(JSON.stringify(snapshotFor(hosted(s,tag),peer))).not.toContain("частное");
    expect(()=>validateLocal([{...s.watches![0],settings:{...defaults,mode:"broken" as never}}],[])).toThrow();
  });
});
