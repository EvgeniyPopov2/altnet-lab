import {describe,expect,it} from "vitest";
import {createAccount,lockAccount,roomExchange} from "../identity/account";
import {validReputationDelivery} from "../identity/reputationInbox";
import type {ProfileView} from "../identity/accountService";
import {applyEdit,checkedStore,emptyRooms,hosted,mergeLetter,parsePacket,snapshotFor,type Proposal,type Role} from "./rooms";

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
