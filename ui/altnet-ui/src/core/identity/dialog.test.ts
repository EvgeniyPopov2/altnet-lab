import {describe,it,expect} from "vitest";
import {shareMoment,momentKey,liveMoments,channel,dialogView,enqueue,packet,receive,timeline,setPrefs} from "./dialog";
import {bytes,fromBytes,random,keypair} from "./accountCrypto";
import {attachmentCrypto} from "./attachmentCrypto";
import {device,type Persona} from "./accountRoster";
import type {Space} from "./deviceSpace";

const make=()=>({records:{},clock:0,enabled:false} as Space);
const a={contact:"1".repeat(64),device:"2".repeat(64)},b={contact:"3".repeat(64),device:"4".repeat(64)};
const view=(s:Space,local=a)=>dialogView(s,local.device).messages;
const send=(s:Space,text:string,id=random())=>enqueue(s,a.device,b,{kind:"text",text,target:""},id);
const wire=(s:Space,local=a,peer=b)=>packet(view(s,local),local.device,peer)!;
const pull=(s:Space,data:Uint8Array)=>receive(s,b.device,a,data);
const ack=(s:Space,data:Uint8Array)=>receive(s,a.device,b,data);
describe("Проверенные личные сообщения",()=>{
  it("повтор при потере квитанции и перезапуск не дублируют сообщение",()=>{
    const s=make(),r=make(),id=random();
    send(s,"Один",id);send(s,"Один",id);
    const first=wire(s);
    pull(r,first);pull(r,wire(structuredClone(s)));
    expect(view(r,b)).toHaveLength(1);
    expect(view(s)[0].ack).toBe(false);
    const stored=wire(r,b,a);
    ack(s,stored);ack(s,stored);
    expect(wire(s)).toBeUndefined();
    expect(timeline(view(s))[0]).toMatchObject({ack:true,seen:false});
    enqueue(r,b.device,a,{kind:"seen",target:id,text:""});
    enqueue(r,b.device,a,{kind:"seen",target:id,text:""});
    ack(s,wire(r,b,a));ack(s,stored);
    expect(timeline(view(s))[0]).toMatchObject({ack:true,seen:true});
    expect(view(s)).toHaveLength(2);
    pull(r,wire(s));expect(view(r,b)[1].ack).toBe(true);
  });
  it("запрещает пропуск, подмену, ложную квитанцию, редактирование чужого и лишние поля",()=>{
    const s=make(),r=make();
    send(s,"Исходное");
    const p=JSON.parse(fromBytes(wire(s))),e=p.items[0];
    const inject=(row:object)=>pull(r,bytes(JSON.stringify({...p,items:[row]})));
    expect(()=>inject({...e,seq:2})).toThrow();
    expect(()=>inject({...e,admin:true})).toThrow();
    expect(()=>inject({...e,kind:"sticker",text:"https://tracker.test"})).toThrow();
    expect(()=>pull(r,bytes(JSON.stringify({...p,extra:true})))).toThrow();
    expect(()=>pull(r,new Uint8Array(48001))).toThrow();
    expect(view(r,b)).toHaveLength(0);
    pull(r,wire(s));
    expect(()=>inject({...e,text:"Подмена"})).toThrow();
    expect(()=>enqueue(r,b.device,a,{kind:"edit",target:e.id,text:"Подмена"})).toThrow();
    const forged=bytes(JSON.stringify({v:1,items:[],through:1,receipt:random()}));
    expect(()=>ack(s,forged)).toThrow();
    expect(view(s)[0].ack).toBe(false);
  });
  it("новая версия требует нового прочтения, реакция снимается, цитата сохраняет ссылку",()=>{
    const s=make(),r=make(),id=random();
    send(s,"Первое",id);pull(r,wire(s));
    for(const action of ["seen","react","text"] as const)enqueue(r,b.device,a,{kind:action,target:id,text:action==="react"?"🔥":action==="seen"?"":"Ответ"});
    ack(s,wire(r,b,a));
    expect(timeline(channel(view(s),a.device,b))[0]).toMatchObject({seen:true,theirs:"🔥"});
    enqueue(s,a.device,b,{kind:"edit",target:id,text:"Правка"});
    pull(r,wire(s));
    enqueue(r,b.device,a,{kind:"react",target:id,text:""});
    ack(s,wire(r,b,a));
    expect(timeline(channel(view(s),a.device,b))[0]).toMatchObject({seen:false,ack:true,body:"Правка",theirs:""});
  });
  it("передаёт очередь по частям, не меняет порядок при запоздалых пакетах",()=>{
    const s=make(),r=make();
    for(let i=0;i<80;i++)send(s,"д".repeat(i%2?2000:10));
    const first=wire(s);
    let count=0;
    while(wire(s)){
      expect(wire(s).length).toBeLessThanOrEqual(48000);
      pull(r,wire(s));pull(r,first);ack(s,wire(r,b,a));
      expect(++count).toBeLessThan(80);
    }
    expect(view(r,b).map(r=>r.event.id)).toEqual(view(s).map(r=>r.event.id));
  });
  it("история видна выбранному адресату, удаление устойчиво к повторной доставке, срок ограничен",()=>{
    const s=make(),r=make();
    const asset={id:"a".repeat(64),kind:"circle" as const};
    expect(()=>shareMoment(s,b,"","",{...asset,id:"not-valid"})).toThrow();
    expect(()=>shareMoment(s,b,"","",{...asset,kind:"html" as "png"})).toThrow();
    shareMoment(s,b,"В Эфире","Встречаемся в восемь",asset);
    const story=liveMoments(s)[momentKey(b,true)];
    expect(liveMoments(s)[momentKey(a,true)]).toBeUndefined();
    const first=packet([],a.device,b,story)!;
    pull(r,first);
    expect(liveMoments(r)[momentKey(a,false)]).toEqual(story);
    shareMoment(s,b,"","");
    pull(r,packet([],a.device,b,liveMoments(s)[momentKey(b,true)])!);
    pull(r,first);
    expect(liveMoments(r)[momentKey(a,false)].story).toBe("");
    expect(liveMoments(r)[momentKey(a,false)].asset).toBeUndefined();
    expect(liveMoments(r,Date.now()+86401000)).toEqual({});
    expect(()=>shareMoment(s,b,"","я".repeat(501))).toThrow();
  });
  it("другая копия истории не ретранслирует исходящую очередь",()=>{
    const s=make();s.enabled=true;
    send(s,"Только один источник");
    setPrefs(s,a.device,b.contact,{archive:true,folder:"Чтение"});
    expect(dialogView(s,b.device).preferences[b.contact].archive).toBe(true);
    expect(packet(view(s,b),b.device,b)).toBeUndefined();
    expect(packet(view(s),a.device,a)).toBeUndefined();
  });
  it("проверяет подпись, привязку профиля, шифротекст и схему конверта",async()=>{
    async function identity(name:string){
      const secret=await keypair(),d=await device(secret.x,name);
      const person:Persona={name,profile:"fast",callsign:name,fingerprint:d.id,id:d.id,revision:1,devices:[d]};
      return {secret,person,device:d.id};
    }
    const [x,y,z]=await Promise.all(["a","b","z"].map(identity)),check=()=>{};
    const sender=attachmentCrypto(x.secret,x,y,check),reader=attachmentCrypto(y.secret,y,x,check);
    const s=make();send(s,"Приватный текст");
    const delivery={scope:"dm-sync",caption:"v1",note:false};
    const msg=await sender.encode(wire(s),"txt",delivery);
    expect(new TextDecoder().decode(msg.bytes)).not.toContain("Приватный");
    const meta=await reader.inspect(msg.id,msg.header,false);
    await expect(attachmentCrypto(z.secret,z,x,check).inspect(msg.id,msg.header,false)).rejects.toThrow();
    const anon={...y,person:{...y.person,profile:"anon" as const}};
    await expect(async()=>attachmentCrypto(y.secret,anon,{...x,person:{...x.person,profile:"anon"}},check).inspect(msg.id,msg.header,false)).rejects.toThrow();
    const decrypt=await reader.reader(meta);
    const tampered=new Uint8Array(msg.bytes.slice(0));tampered[0]^=1;
    await expect(decrypt(0,tampered.buffer)).rejects.toThrow();
    await expect(sender.encode(wire(s),"txt",{...delivery,note:true})).rejects.toThrow();
    await expect(sender.encode(wire(s),"png",delivery)).rejects.toThrow();
    await expect(sender.encode(wire(s),"txt",{...delivery,caption:"no"})).rejects.toThrow();
  });
});
