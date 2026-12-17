import {it,expect,describe} from "vitest";
import {communityData,createAccount,lockAccount,roomExchange} from "../identity/account";
import {activate,checkedStore,emptyRooms,enqueueText,mergeLetter,snapshotFor,parsePacket,readyPacket,receiveBatch,hosted,
  type Hosted,type Store,type Peer,type Mirror} from "./rooms";
import {type ProfileView} from "../identity/accountService";
import {changeKeeper,hello,makeMirror,mirrorReady,permitsMirror,receiveMirror,sentMirror} from "./keepers";

const tag="c123456789012345",peer=(id:string,device:string)=>({id:id.repeat(64),device:device.repeat(64)});
const root=peer("a","b"),a=peer("c","d"),b=peer("e","f");
const room:Hosted={tag,seq:30,channels:[{id:1,name:"Зал",min:"reader"},{id:2,name:"Совет",min:"moderator"}],
  members:[{...a,epoch:10,role:"moderator",mesh:true,chat:0,seen:0},{...b,epoch:20,role:"writer",mesh:true,chat:0,seen:0}],
  posts:[{id:1,author:"Север",channel:2,text:"Закрыто"}]};
function client(me:Peer){
  const board=snapshotFor(room,me);
  return activate(mergeLetter(emptyRooms(),{...root,packet:board}),root,
    {kind:"chat",tag,epoch:board.epoch,seq:5,entries:[]});
}
function pair(){
  const x=client(a),y=client(b),first=hello(x,tag,root,b),second=hello(y,tag,root,a);
  return {x:sentMirror(x,b,first),y:sentMirror(y,a,second),first,second};
}
const key=(s:Store)=>s.keepers![0];
const unexpected=async()=>{throw Error("Не ожидали копий");};
describe("Взаимное хранение",()=>{
  it("требует согласия, актуальной подписи владельца и общих каналов",async()=>{
    const {x,y,first,second}=pair();
    const off=client(b);
    expect(await receiveMirror(off,a,first,unexpected)).toBe(off);
    expect(mirrorReady(x,key(x))).toBe(false);
    expect(snapshotFor({...room,members:room.members.map(m=>({...m,mesh:undefined}))},a).links).toBeUndefined();
    const board=snapshotFor(room,a);
    expect(board.links?.[0].channels).toEqual([1]);
    expect(()=>parsePacket({...board,links:[...board.links!,...board.links!]})).toThrow();
    expect(()=>parsePacket({...board,links:[{...board.links![0],channels:[3]}]})).toThrow();
    expect(permitsMirror(board,{...b,device:a.device},first,true)).toBe(false);
    for(const bad of [{root:a},{target:19},{epoch:21},{entries:[{id:1,channel:2,text:"Нет"}],boxes:["box"]}]){
      expect(await receiveMirror(x,b,{...second,...bad},unexpected)).toBe(x);
    }
    const accepted=await receiveMirror(y,a,first,unexpected);
    expect(await receiveMirror(accepted,a,first,unexpected)).toBe(accepted);
    const stopped=hello(x,tag,root,b,true);
    expect(sentMirror(x,b,stopped).keepers).toEqual([]);
    expect((await receiveMirror(accepted,a,stopped,unexpected)).keepers).toEqual([]);
    const revoked=mergeLetter(accepted,{...root,packet:{...snapshotFor(room,b),seq:40,links:[]}});
    expect(revoked.keepers).toEqual([]);
    expect(await receiveMirror(revoked,a,first,unexpected)).toBe(revoked);
    expect(()=>checkedStore({...revoked,keepers:y.keepers})).toThrow();
  });
  it("передаёт владельцу заполненную очередь по восемь записей и не теряет хвост после перезапуска",()=>{
    const owner:ProfileView={id:root.id,deviceId:root.device,primary:true,revision:1,devices:[],
      fingerprint:root.id,callsign:"Север",displayName:"Север",
      contacts:[{id:a.id,displayName:"Автор",callsign:"Автор",fingerprint:a.id,revision:1,
        devices:[{id:a.device,label:"Устройство",revoked:false,key:"test"}]}],
      showcase:{bio:"",palette:"frost",glyph:"comet",items:[{title:"#"+tag+" ◈1a Свет",
        cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"}]}};
    let server=activate({...emptyRooms(),hosted:[room]},a,snapshotFor(room,a)),x=client(a);
    const messages=Array.from({length:128},(_,i)=>"Сообщение "+i);
    for(const text of messages)x=enqueueText(x,tag,root,1,text);
    expect(()=>enqueueText(x,tag,root,1,"Лишнее")).toThrow();
    for(let i=0;i<16;i++){
      const packet=readyPacket(x,x.streams![0]);
      if(packet?.kind!=="chat")throw Error();
      expect(packet.entries.map(e=>e.text)).toEqual(messages.slice(i*8,(i+1)*8));
      x=checkedStore(JSON.parse(JSON.stringify(activate(x,root,packet))));
      expect(readyPacket(x,x.streams![0])).toBeUndefined();
      server=receiveBatch(server,owner,a,packet);
      expect(receiveBatch(server,owner,a,packet)).toBe(server);
      x=mergeLetter(x,{...root,packet:snapshotFor(hosted(server,tag),a)});
    }
    expect(x.streams![0].pending).toEqual([]);
    expect(hosted(server,tag).posts.slice(1).map(p=>p.text)).toEqual(messages);
    expect(snapshotFor(hosted(server,tag),a).posts).toHaveLength(64);
  });
  it("восстанавливает удалённую локальную очередь по частям, не раскрывает ключ и не подменяет текст",async()=>{
    const [alice,bob]=await Promise.all(["Алиса","Борис"].map(async name=>
      (await createAccount({name,callsign:name,password:"Standalone test passphrase 2026",deviceName:"Стенд"})).session));
    const seal=(s:string)=>communityData(alice,"anon","write",s,"channel-history");
    const open=(s:string)=>communityData(alice,"anon","read",s,"channel-history");
    try{
      const data=pair();
      let x=await receiveMirror(data.x,b,data.second,unexpected);
      let y=await receiveMirror(data.y,a,data.first,unexpected);
      x=enqueueText(x,tag,root,2,"Личное");
      for(let i=0;i<19;i++)x=enqueueText(x,tag,root,1,"Январь"+i+"海".repeat(i%2?790:2));
      const original=x.streams![0].pending.slice(1);
      expect(readyPacket(x,x.streams![0])).toMatchObject({kind:"chat",entries:expect.any(Array)});
      let response:Mirror|undefined;
      async function exchange(){
        for(let i=0;i<100;i++){
          if(!mirrorReady(x,key(x))&&!mirrorReady(y,key(y)))return;
          if(mirrorReady(x,key(x))){
            const packet=await makeMirror(x,key(x),seal);
            expect(JSON.stringify(packet)).not.toContain("Личное");
            const wire=await roomExchange(alice,"anon",bob.personas.anon,bob.deviceIds.anon,true,packet) as string;
            expect(wire).not.toContain("Январь");
            const decrypted=await roomExchange(bob,"anon",alice.personas.anon,alice.deviceIds.anon,false,wire);
            expect(decrypted).toEqual(packet);
            x=sentMirror(x,b,packet);y=await receiveMirror(y,a,packet,unexpected);
          }
          if(mirrorReady(y,key(y))){
            const packet=await makeMirror(y,key(y),unexpected);
            if(packet.copies.length)response=packet;
            y=sentMirror(y,a,packet);x=await receiveMirror(x,b,packet,open);
          }
        }
        throw Error("Бесконечная переписка подтверждений");
      }
      await exchange();
      expect(key(y).saved).toEqual(original);
      const box=key(y).boxes[0];
      await expect(communityData(bob,"anon","read",box,"channel-history")).rejects.toThrow();
      await expect(communityData(alice,"fast","read",box,"channel-history")).rejects.toThrow();
      await expect(communityData(alice,"anon","read",box,"channels")).rejects.toThrow();
      // Удаляем тексты только в изолированной модели, сохраняя разрешение и ключ.
      x=checkedStore({...x,streams:[{...x.streams![0],pending:[]}]});
      x=changeKeeper(x,key(x),true);
      const before=x;
      await exchange();
      expect(x.streams![0].pending).toEqual(original);
      expect(key(x).restored).toBe(19);
      expect(key(x).ask).toBe(0);
      x=changeKeeper(x,key(x),true);
      await exchange();
      expect(x.streams![0].pending).toEqual(original);
      const forged={...response!,answer:key(before).ask,copies:[box.slice(0,-6)+"abcde"]};
      await expect(receiveMirror(before,b,forged,open)).rejects.toThrow();
      const different=await seal(JSON.stringify({context:"другая пара",entry:original[0]}));
      await expect(receiveMirror(before,b,{...forged,copies:[different]},open)).rejects.toThrow();
      const ack=original.at(-1)!.id;
      const updated={...room,seq:room.seq+1,members:[{...room.members[0],chat:ack},room.members[1]]};
      y=mergeLetter(y,{...root,packet:snapshotFor(updated,b)});
      expect(key(y).saved).toEqual([]);
      expect(key(y).boxes).toEqual([]);
      const approved=mergeLetter(before,{...root,packet:snapshotFor(updated,a)});
      expect((await receiveMirror(approved,b,{...forged,copies:[box],more:false},open)).streams![0].pending).toEqual([]);
    }finally{lockAccount(alice);lockAccount(bob);}
  },30000);
});
