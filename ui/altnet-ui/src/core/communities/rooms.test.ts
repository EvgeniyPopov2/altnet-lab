import {arrive,attendance,emptyPresence,forViewer,winning} from "./audience";
import {lease,live,position} from "./cinema";
import {channelTargets} from "./channelFiles";
import {describe,expect,it} from "vitest";
import {createAccount,lockAccount,roomExchange} from "../identity/account";
import {validReputationDelivery} from "../identity/reputationInbox";
import type {ProfileView} from "../identity/accountService";
import {activate,enqueueText,readyPacket,receiveBatch,streamFor,applyEdit,checkedStore,emptyRooms,hosted,mergeLetter,parsePacket,snapshotFor,type Proposal,type Role} from "./rooms";

const tag="c123456789012345",peer={id:"a".repeat(64),device:"b".repeat(64)};
const owner:ProfileView={id:"c".repeat(64),deviceId:"d".repeat(64),primary:true,callsign:"Север",displayName:"Север",
  fingerprint:"c".repeat(64),devices:[],revision:2,contacts:[{id:peer.id,displayName:"Контакт",callsign:"Орбита",
    fingerprint:peer.id,revision:1,devices:[{id:peer.device,label:"Телефон",key:"test",revoked:false}]}],
  showcase:{bio:"",palette:"frost",glyph:"comet",items:[{title:"#"+tag+" ◈1a Свет",
    cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"}]}};
function setup(role:Role){
  let s=applyEdit(emptyRooms(),owner,tag,{op:"grant",peer,role});
  s=applyEdit(s,owner,tag,{op:"channel",name:"Редакция",min:"moderator"});
  const channel=hosted(s,tag).channels[1].id;
  s=applyEdit(s,owner,tag,{op:"post",channel,text:"Секрет"});
  return applyEdit(s,owner,tag,{op:"post",channel:1,text:"Концерт"});
}
const proposal=(epoch:number):Proposal=>({kind:"proposal",epoch,seq:123,tag,channel:1,text:"Суббота",remove:0});
describe("Каналы по приглашению",()=>{
  it("допускает 256 проверенных участников к распределённому показу без выдачи списка",()=>{
    const names=Array.from({length:256},(_,i)=>(i+1).toString(16).padStart(64,"0"));
    const contacts=names.map(id=>({...owner.contacts[0],id,fingerprint:id,
      devices:[{...owner.contacts[0].devices[0],id:"e"+id.slice(1)}]}));
    const host={...owner,contacts};
    let s=emptyRooms();
    for(const c of contacts){
      const guest={id:c.id,device:c.devices[0].id};
      s=applyEdit(s,host,tag,{op:"grant",peer:guest,role:"reader",chat:true});
      s=activate(s,guest,snapshotFor(hosted(s,tag),guest));
    }
    const invited=hosted(s,tag).members.map(g=>g.epoch);
    const screen={op:"screen" as const,cid:"",channel:1,party:{closed:true,choices:[],invited},
      broadcast:{title:"Студия",source:"camera" as const,format:"720p30" as const}};
    expect(()=>applyEdit(s,host,tag,screen)).toThrow();
    const next=applyEdit(s,host,tag,{...screen,broadcast:{...screen.broadcast,distributed:true}});
    const h=hosted(next,tag);
    expect(h.cinema?.audience?.invited?.length).toBe(256);
    for(const g of h.members){
      const packet=snapshotFor(h,g);
      expect(packet.cinema?.broadcast?.distributed).toBe(true);
      expect(packet.cinema?.audience?.invited).toBeUndefined();
    }
  });
  it("подписывает описание эфира без адреса источника и скрывает приглашения и отозванные сеансы",()=>{
    let s=applyEdit(setup("reader"),owner,tag,{op:"grant",peer,role:"reader",chat:true});
    const epoch=hosted(s,tag).members[0].epoch;
    s=activate(s,peer,snapshotFor(hosted(s,tag),peer));
    const broadcast={title:"Студия",source:"screen" as const,format:"720p30" as const};
    const screen={op:"screen" as const,cid:"",channel:1,broadcast,party:{closed:true,invited:[epoch],choices:[]}};
    expect(()=>applyEdit(s,owner,tag,{...screen,cid:owner.showcase!.items[0].cid})).toThrow();
    expect(()=>applyEdit(s,owner,tag,{...screen,party:undefined})).toThrow();
    expect(()=>applyEdit(s,owner,tag,{...screen,party:{...screen.party,invited:[epoch+1]}})).toThrow();
    const forged={...broadcast,url:"https://other.invalid"};
    expect(()=>applyEdit(s,owner,tag,{...screen,broadcast:forged})).toThrow();
    const next=applyEdit(s,owner,tag,{...screen,broadcast:{...broadcast,distributed:true}});
    const preview=snapshotFor(hosted(next,tag),peer);
    expect(preview.cinema?.broadcast?.distributed).toBe(true);
    expect(()=>parsePacket({...preview,cinema:{...preview.cinema,broadcast:{...broadcast,distributed:false}}})).toThrow();
    s=applyEdit(s,owner,tag,screen);
    const h=hosted(s,tag),packet=snapshotFor(h,peer);
    expect(packet.cinema?.broadcast).toEqual(broadcast);
    expect(packet.cinema?.audience?.invited).toBeUndefined();
    expect(()=>parsePacket({...packet,cinema:{...packet.cinema,broadcast:{...broadcast,source:"remote"}}})).toThrow();
    expect(()=>parsePacket({...packet,cinema:{...packet.cinema,broadcast:{...broadcast,format:"8k"}}})).toThrow();
    s=applyEdit(s,owner,tag,{op:"grant",peer,role:"removed"});
    expect(snapshotFor(hosted(s,tag),peer).cinema).toBeUndefined();
  });
  it("передаёт часы только участникам канала с автодоставкой и отвергает подмену сеанса",()=>{
    let s=applyEdit(setup("reader"),owner,tag,{op:"grant",peer,role:"reader",chat:true});
    const screen={op:"screen" as const,cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",channel:1};
    expect(()=>applyEdit(s,owner,tag,screen)).toThrow();
    s=activate(s,peer,snapshotFor(hosted(s,tag),peer));
    expect(()=>applyEdit(s,{...owner,primary:false},tag,screen)).toThrow();
    expect(()=>applyEdit(s,owner,tag,{...screen,channel:hosted(s,tag).channels[1].id})).toThrow();
    expect(()=>applyEdit(s,owner,tag,{...screen,cid:"https://other.invalid"})).toThrow();
    s=applyEdit(s,owner,tag,screen);
    const h=hosted(s,tag),session=h.cinema!.session;
    expect(()=>applyEdit(s,owner,tag,screen)).toThrow();
    expect(snapshotFor({...h,members:h.members.map(g=>({...g,chat:undefined}))},peer).cinema).toBeUndefined();
    const clock={op:"clock" as const,session,clock:{ms:12500,rate:1.5,running:true}};
    expect(()=>applyEdit(s,owner,tag,{...clock,session:session+1})).toThrow();
    s=applyEdit(s,owner,tag,clock);
    const b=snapshotFor(hosted(checkedStore(s),tag),peer),film=b.cinema!;
    expect(parsePacket(b)).toEqual(b);
    expect(position(film,50,film.stamp+2000)).toEqual(15.5);
    expect(position({...film,running:false},50,film.stamp+2000)).toEqual(12.5);
    expect(live(film,film.stamp+lease)).toBe(false);
    for(const delta of [{ms:-1},{channel:17},{rate:99},{session:b.seq+1},{stamp:0},{url:"http://example.org"}])
      expect(()=>parsePacket({...b,cinema:{...film,...delta}})).toThrow();
    const lost=applyEdit(s,owner,tag,{op:"grant",peer,role:"removed"});
    expect(snapshotFor(hosted(lost,tag),peer).cinema).toBeUndefined();
    s=applyEdit(s,owner,tag,{op:"finish",session});
    expect(hosted(s,tag).cinema).toBeUndefined();
    expect(()=>applyEdit(s,owner,tag,clock)).toThrow();
  });
  it("выдаёт доступ к файлам только в открытых каналах и разделяет повторные приглашения",()=>{
    const root={id:owner.id,device:owner.deviceId};
    const s=setup("reader"),h=hosted(s,tag);
    const [target]=channelTargets(s,owner,root,tag,1);
    expect(target).toMatchObject({...peer,canSend:true,canReceive:false});
    expect(channelTargets(s,owner,root,tag,h.channels[1].id)).toEqual([]);
    const participant:ProfileView={...owner,id:peer.id,deviceId:peer.device,primary:false,
      contacts:[{...owner,devices:[{id:root.device,label:"ПК",revoked:false,key:"test"}]}]};
    const received=mergeLetter(emptyRooms(),{...root,packet:snapshotFor(h,peer)});
    const [back]=channelTargets(received,participant,root,tag,1);
    expect(back).toMatchObject({scope:target.scope,canReceive:true,canSend:false});
    const removed=applyEdit(s,owner,tag,{op:"grant",peer,role:"removed"});
    expect(channelTargets(removed,owner,root,tag,1)).toEqual([]);
    const restored=applyEdit(removed,owner,tag,{op:"grant",peer,role:"writer"});
    expect(channelTargets(restored,owner,root,tag,1)[0].scope).not.toBe(target.scope);
  });
  it("фильтрует сообщения перед подписью и проверяет минимальную роль",()=>{
    const s=setup("reader"),h=hosted(s,tag),b=snapshotFor(h,peer);
    expect(b.channels).toHaveLength(1);
    expect(b.posts.map(p=>p.text)).toEqual(["Концерт"]);
    expect(JSON.stringify(b)).not.toContain(peer.id);
    expect(()=>parsePacket({...b,channels:h.channels})).toThrow();
    expect(()=>parsePacket({...b,posts:h.posts})).toThrow();
    expect(()=>parsePacket({...b,role:"constructor"})).toThrow();
    expect(()=>parsePacket({...b,channels:[{...b.channels[0],min:"removed"}]})).toThrow();
    expect(()=>snapshotFor(h,{...peer,device:"e".repeat(64)})).toThrow();
    expect(mergeLetter(s,{...peer,packet:proposal(b.epoch)})).toBe(s);
  });
  it("не даёт писать в скрытый канал, удалять чужое или повторять одобренное",()=>{
    const s=setup("writer"),h=hosted(s,tag),p=proposal(h.members[0].epoch);
    expect(mergeLetter(s,{...peer,packet:{...p,channel:h.channels[1].id}})).toBe(s);
    expect(mergeLetter(s,{...peer,packet:{...p,text:"",remove:h.posts[1].id}})).toBe(s);
    const queued=mergeLetter(s,{...peer,packet:p});
    expect(hosted(queued,tag).posts).toHaveLength(2);
    const approved=applyEdit(queued,owner,tag,{op:"review",allow:true,peer,seq:p.seq});
    expect(hosted(approved,tag).posts.at(-1)).toMatchObject({author:"Орбита",text:p.text});
    expect(mergeLetter(approved,{...peer,packet:p})).toBe(approved);
    expect(approved.inbox).toEqual([]);
  });
  it("проверяет запрос модератора, отзыв, смену роли, старые версии и повторную выдачу",()=>{
    const s=setup("moderator"),h=hosted(s,tag),old=snapshotFor(h,peer);
    const p={...proposal(old.epoch),text:"",remove:h.posts[1].id};
    const request=mergeLetter(s,{...peer,packet:p});
    const edit={op:"review",peer,allow:true,seq:p.seq} as const;
    expect(hosted(applyEdit(request,owner,tag,edit),tag).posts).toHaveLength(1);
    const revoked=applyEdit(request,owner,tag,{op:"grant",peer,role:"removed"});
    expect(()=>applyEdit(revoked,owner,tag,edit)).toThrow();
    const update=snapshotFor(hosted(revoked,tag),peer);
    expect(update).toMatchObject({channels:[],posts:[],role:"removed"});
    const back=applyEdit(revoked,owner,tag,{op:"grant",peer,role:"moderator"});
    expect(mergeLetter(back,{...peer,packet:p})).toBe(back);
    const guest=mergeLetter(emptyRooms(),{...peer,packet:update});
    expect(mergeLetter(guest,{...peer,packet:old})).toBe(guest);
    expect(mergeLetter(guest,{...peer,device:"f".repeat(64),packet:{...old,seq:update.seq+1,epoch:update.epoch}})).toBe(guest);
    expect(()=>checkedStore({...s,inbox:[...guest.inbox,...guest.inbox]})).toThrow();
  });
  it("отклоняет управляющие символы, переполнение и изменение с дополнительного устройства",()=>{
    const s=setup("reader");
    for(const text of ["x".repeat(801),"a\u202eb","\n"])
      expect(()=>applyEdit(s,owner,tag,{op:"post",text,channel:1})).toThrow();
    expect(()=>applyEdit(s,{...owner,primary:false},tag,{op:"grant",peer,role:"writer"})).toThrow();
    expect(()=>applyEdit(s,owner,tag,{op:"drop",channel:1})).toThrow();
    expect(()=>applyEdit(s,owner,tag,{op:"drop",channel:hosted(s,tag).channels[1].id})).toThrow();
  });
  it("автоматически передаёт переписку через владельца, объединяет очередь и исключает повтор",()=>{
    let server=setup("reader");
    server=applyEdit(server,owner,tag,{op:"grant",peer,role:"writer",chat:true});
    const board=snapshotFor(hosted(server,tag),peer);
    expect(board.chat).toBe(0);
    const parent={id:owner.id,device:owner.deviceId};
    let client=mergeLetter(emptyRooms(),{...parent,packet:board});
    expect(()=>enqueueText(client,tag,parent,1,"Мимо согласия")).toThrow();
    client=activate(client,parent,{kind:"chat",tag,epoch:board.epoch,seq:1,entries:[]});
    client=enqueueText(client,tag,parent,1,"Привет");
    const a=readyPacket(client,streamFor(client,tag,parent,false)!)!;
    client=enqueueText(client,tag,parent,1,"Как дела?");
    const b=readyPacket(client,streamFor(client,tag,parent,false)!)!;
    if(a.kind!=="chat"||b.kind!=="chat")throw Error();
    expect(b.entries).toHaveLength(2);
    expect(receiveBatch(server,owner,peer,b)).toBe(server);
    server=activate(server,peer,board);
    expect(receiveBatch(server,owner,peer,{...b,entries:[{...b.entries[0],channel:hosted(server,tag).channels[1].id}]})).toBe(server);
    const accepted=receiveBatch(server,owner,peer,b);
    expect(receiveBatch(accepted,owner,peer,a)).toBe(accepted);
    expect(receiveBatch(accepted,owner,peer,b)).toBe(accepted);
    expect(hosted(accepted,tag).posts.slice(-2).map(p=>p.author)).toEqual(["Орбита","Орбита"]);
    const echoed=readyPacket(accepted,streamFor(accepted,tag,peer,true)!)!;
    if(echoed.kind!=="board")throw Error();
    expect(echoed.posts.map(p=>p.text)).toEqual(["Концерт","Привет","Как дела?"]);
    client=mergeLetter(client,{...parent,packet:echoed});
    expect(streamFor(client,tag,parent,false)?.pending).toEqual([]);
    expect(readyPacket(client,streamFor(client,tag,parent,false)!)).toBeUndefined();
    const removed=applyEdit(accepted,owner,tag,{op:"grant",peer,role:"removed"});
    expect(removed.streams).toEqual([]);
    expect(receiveBatch(removed,owner,peer,b)).toBe(removed);
    client=mergeLetter(client,{...parent,packet:snapshotFor(hosted(removed,tag),peer)});
    expect(client.streams).toEqual([]);
    expect(()=>enqueueText(client,tag,parent,1,"Позже")).toThrow();
  });
  it("сохраняет историю у владельца и ограничивает размер зашифрованного окна",()=>{
    let server=setup("writer");
    for(let i=0;i<70;i++)server=applyEdit(server,owner,tag,{op:"post",channel:1,text:"я".repeat(780)+i});
    const h=hosted(server,tag),packet=snapshotFor(h,peer);
    expect(h.posts.length).toBe(72);
    expect(packet.posts.length).toBeLessThan(64);
    expect(packet.posts.at(-1)?.text.endsWith("69")).toBe(true);
    expect(parsePacket(packet)).toEqual(packet);
  });
  it("связывает подпись и шифрование с направлением, профилем и устройствами",async()=>{
    const [a,b,c]=await Promise.all(["Север","Сигнал","Орион"].map(async name=>
      (await createAccount({name,callsign:name,password:"Standalone test passphrase 2026",deviceName:"Стенд"})).session));
    const board=snapshotFor(hosted(setup("writer"),tag),peer);
    try{
      for(const profile of ["anon","fast"] as const){
        const sender=a.personas[profile],dest=b.personas[profile],device=a.deviceIds[profile];
        const token=await roomExchange(a,profile,dest,b.deviceIds[profile],true,board) as string;
        expect(token).toMatch(/^alt:\/\/community\/v1\//);
        expect(token).not.toContain(tag);
        const row={sender:sender.id,device,id:peer.id,token};
        expect(validReputationDelivery(row)).toBe(false);
        expect(validReputationDelivery(row,true)).toBe(true);
        expect(await roomExchange(b,profile,sender,device,false,token)).toEqual(board);
        expect(await roomExchange(a,profile,dest,b.deviceIds[profile],true,token)).toEqual(board);
        await expect(roomExchange(b,profile,sender,device,true,token)).rejects.toThrow();
        await expect(roomExchange(c,profile,sender,device,false,token)).rejects.toThrow();
        await expect(roomExchange(b,profile==="fast"?"anon":"fast",sender,device,false,token)).rejects.toThrow();
        await expect(roomExchange(b,profile,sender,device,false,token.slice(0,-5)+"abcde")).rejects.toThrow();
        await expect(roomExchange(b,profile,{...sender,devices:sender.devices.map(d=>({...d,revoked:true}))},device,false,token)).rejects.toThrow();
      }
    }finally{[a,b,c].forEach(lockAccount);}
  },30000);
});

describe("Участие в кинозале",()=>{
  const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
  const choices=[{title:"Лёд",cid},{title:"Снег",cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe"}];
  function room(closed=false){
    let s=applyEdit(setup("reader"),owner,tag,{op:"grant",peer,role:"reader",chat:true});
    const board=snapshotFor(hosted(s,tag),peer),epoch=board.epoch;
    s=activate(s,peer,board);
    s=applyEdit(s,owner,tag,{op:"screen",channel:1,cid,party:{closed,invited:closed?[epoch]:[],choices}});
    const session=hosted(s,tag).cinema!.session,seq=Date.now();
    const pulse={...emptyPresence,session,seq,emote:2,when:seq,vote:0,air:true};
    const packet={kind:"chat" as const,seq,tag,epoch,entries:[],pulse};
    return {s,packet,session,epoch};
  }
  it("читатель не может приписать себе чужие права, голос или сообщение",()=>{
    const {s,packet,epoch,session}=room();
    const pulse=packet.pulse;
    for(const bad of [{...pulse,mic:true},{...pulse,name:"Другой"},{...pulse,emote:6},{...pulse,vote:4},null])
      expect(()=>parsePacket({...packet,pulse:bad})).toThrow();
    expect(receiveBatch(s,owner,peer,{...packet,entries:[{id:packet.seq,text:"Нет",channel:1}]})).toBe(s);
    expect(receiveBatch(s,owner,peer,{...packet,epoch:epoch+1})).toBe(s);
    expect(receiveBatch(s,owner,peer,{...packet,pulse:{...pulse,session:session+1}})).toBe(s);
    const joined=receiveBatch(s,owner,peer,packet);
    expect(receiveBatch(joined,owner,peer,{...packet,pulse:{...pulse,vote:1}})).toBe(joined);
    const h=hosted(joined,tag).cinema!.audience!;
    expect(h.seats.find(t=>t.epoch===epoch)).toMatchObject({name:"Орбита",mic:false,camera:false,air:peer.id});
    const edit=applyEdit(joined,owner,tag,{op:"allow",session,epoch,mic:true,camera:false});
    expect(hosted(edit,tag).cinema!.audience!.seats.find(t=>t.epoch===epoch)?.mic).toBe(true);
    const seq=packet.seq+1;
    const left=receiveBatch(edit,owner,peer,{...packet,seq,pulse:{...pulse,seq,here:false}});
    expect(hosted(left,tag).cinema!.audience!.seats).toHaveLength(1);
    expect(receiveBatch(left,owner,peer,packet)).toBe(left);
  });
  it("скрывает приглашения и старый доступ после повторной выдачи прав",()=>{
    const {s,packet,epoch,session}=room(true);
    const joined=receiveBatch(s,owner,peer,packet),h=hosted(joined,tag);
    const board=snapshotFor(h,peer);
    expect(board.cinema?.audience?.invited).toBeUndefined();
    expect(board.cinema?.audience?.seats.find(t=>t.epoch===epoch)).toMatchObject({mic:true,camera:true});
    expect(()=>applyEdit(joined,owner,tag,{op:"allow",session,epoch,mic:false,camera:false})).toThrow();
    expect(()=>parsePacket({...board,cinema:{...board.cinema,audience:null}})).toThrow();
    const revoked=applyEdit(joined,owner,tag,{op:"grant",peer,role:"writer",chat:true});
    expect(snapshotFor(hosted(revoked,tag),peer).cinema).toBeUndefined();
    expect(receiveBatch(revoked,owner,peer,packet)).toBe(revoked);
    expect(hosted(revoked,tag).cinema!.audience!.seats).toHaveLength(1);
  });
  it("учитывает только активных, скрывает чужой выбор, требует согласия на обмен карточками",()=>{
    const {s,packet,epoch}=room();
    const now=Date.now(),h=hosted(receiveBatch(s,owner,peer,packet),tag).cinema!.audience!;
    const tied=arrive(h,1,"Луна","d".repeat(64),{...emptyPresence,vote:1},now);
    expect(winning(tied)).toBeUndefined();
    expect(forViewer(tied,1).seats.every(s=>!s.air)).toBe(true);
    expect(forViewer(tied,1).seats.find(t=>t.epoch===epoch)?.vote).toBe(-1);
    expect(forViewer(tied,3).seats).toHaveLength(1);
    const decided=arrive(tied,1,"Луна","d".repeat(64),{...emptyPresence,vote:0},now+5);
    expect(winning(decided)?.title).toBe("Лёд");
    expect(decided.counts).toEqual([2,0]);
    const expired=arrive(decided,0,"Север","",emptyPresence,now+attendance+10);
    expect(expired.counts).toEqual([0,0]);
    expect(expired.seats).toHaveLength(1);
  });
});
