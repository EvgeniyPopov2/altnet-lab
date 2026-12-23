import {describe,it,expect} from "vitest";
import {createAccount,groupCommand,recoverAccount,roomExchange,type AccountSession} from "../identity/account";
import {keypair,random,sign} from "../identity/accountCrypto";
import type {ProfileView} from "../identity/accountService";
import {activate,applyEdit,checkedStore,emptyRooms,enqueueText,hosted,snapshotFor,type Edit,type Store} from "./rooms";
import {enrollGroup} from "./groups";
import {grant,receiveBoard,type GroupAction} from "./succession";

const tag="c123456789012345",profile="fast";
async function fixture(){
  const accounts=await Promise.all(["Зима","Север","Порт"].map(callsign=>
    createAccount({name:"Профиль",callsign,deviceName:"Стенд",password:crypto.randomUUID()})));
  const sessions:AccountSession[]=accounts.map(a=>a.session),stores:Store[]=accounts.map(()=>emptyRooms());
  const person=(n:number)=>sessions[n].personas[profile];
  const peer=(n:number)=>({id:person(n).id,device:sessions[n].deviceIds[profile]});
  const preview=(n:number)=>({...person(n),displayName:"Профиль",devices:person(n).devices.map(d=>({...d,label:d.name}))});
  const view=(n:number):ProfileView=>({...preview(n),deviceId:peer(n).device,primary:true,
    contacts:sessions.flatMap((_,i)=>i===n?[]:[preview(i)])});
  const room=(n:number)=>hosted(stores[n],tag);
  const edit=(n:number,e:Edit)=>{stores[n]=applyEdit(stores[n],view(n),tag,e);};
  const action=async(n:number,cmd:GroupAction)=>{
    const r=await groupCommand(sessions[n],profile,view(n),stores[n],cmd,p=>person(sessions.findIndex((_,j)=>peer(j).id===p.id)));
    stores[n]=checkedStore(JSON.parse(JSON.stringify(r.state)));
    return r;
  };
  const publish=async(n:number,i:number,join=true)=>{
    const b=snapshotFor(room(n),peer(i));
    const token=await roomExchange(sessions[n],profile,person(i),peer(i).device,true,b);
    if(typeof token!=="string")throw Error();
    expect(token).not.toContain("Запись");
    const opened=await roomExchange(sessions[i],profile,person(n),peer(n).device,false,token);
    if(typeof opened==="string"||opened.kind!=="board")throw Error();
    stores[i]=await receiveBoard(stores[i],profile,view(i),peer(n),opened);
    if(join)stores[i]=enrollGroup(stores[i],peer(n),tag,b.epoch,true);
    return b;
  };
  const freeze=(n:number,i:number,mode:"shift"|"transfer"|"return")=>action(n,{op:"handoff",tag,mode,target:peer(i),version:room(n).seq});
  const take=(i:number,n:number,file?:string)=>action(i,{op:"takeGroup",tag,peer:peer(n),file});
  edit(0,{op:"group",group:{name:"Станция",about:"",icon:1},create:true});
  edit(0,{op:"grant",peer:peer(1),role:"moderator",mesh:true});
  edit(0,{op:"grant",peer:peer(2),role:"writer",mesh:true});
  edit(0,{op:"post",channel:1,text:"Запись"});
  await publish(0,1);await publish(0,2);
  return {stores,accounts,sessions,peer,view,room,edit,action,publish,freeze,take};
}
describe("Преемственность группы",()=>{
  it("временная смена, независимое управление, возврат, новая передача и защита от отката",async()=>{
    const f=await fixture();
    const old=snapshotFor(f.room(0),f.peer(2));
    await f.freeze(0,1,"shift");
    expect(()=>f.edit(0,{op:"post",channel:1,text:"Лишнее"})).toThrow();
    await expect(f.freeze(0,1,"transfer")).rejects.toThrow();
    const b=await f.publish(0,1);
    expect(b.offer).toBeTruthy();
    await f.take(1,0);await expect(f.take(1,0)).rejects.toThrow();
    await expect(f.freeze(1,0,"transfer")).rejects.toThrow();
    expect(()=>f.edit(1,{op:"grant",peer:f.peer(0),role:"removed"})).toThrow();
    f.edit(1,{op:"post",channel:1,text:"Вторая запись"});
    await f.publish(1,2);
    expect(await receiveBoard(f.stores[2],profile,f.view(2),f.peer(0),{...old,seq:old.seq+90000,expires:old.expires!+90000})).toBe(f.stores[2]);
    await f.freeze(1,0,"return");await f.publish(1,0,false);await f.take(0,1);
    expect(f.room(0).posts.at(-1)?.text).toBe("Вторая запись");
    await f.publish(0,1);await f.publish(0,2);
    await f.freeze(0,1,"transfer");await f.publish(0,1);await f.take(1,0);await f.publish(1,2);
    expect(f.room(1).members.some(m=>m.id===f.peer(0).id)).toBe(false);
    expect(f.room(1).members.every(m=>!m.mesh&&!m.office)).toBe(true);
    expect(await receiveBoard(f.stores[2],profile,f.view(2),f.peer(0),old)).toBe(f.stores[2]);
  },30000);
  it("переживает полностью пропущенную смену, оставляет текст черновиком при смене получателя",async()=>{
    const f=await fixture(),epoch=snapshotFor(f.room(0),f.peer(2)).epoch;
    const s=activate(f.stores[2],f.peer(0),{kind:"chat",tag,epoch,seq:1,entries:[]});
    f.stores[2]=enqueueText(s,tag,f.peer(0),1,"Мой черновик");
    await f.freeze(0,1,"shift");await f.publish(0,1);await f.take(1,0);
    await f.freeze(1,0,"return");await f.publish(1,0,false);await f.take(0,1);
    expect(f.room(0).log!.some(l=>l.action==="shift")).toBe(true);
    await f.publish(0,2);await f.publish(0,1);
    expect(f.stores[2].streams![0].pending[0].text).toBe("Мой черновик");
    await f.freeze(0,1,"transfer");await f.publish(0,1);await f.take(1,0);
    await f.publish(1,2);
    expect(f.stores[2].retired?.[0].pending?.[0].text).toBe("Мой черновик");
    expect(f.stores[2].streams).toEqual([]);
    expect(JSON.stringify(f.room(1))).not.toContain("Мой черновик");
  },30000);
  it("передача длинной истории через адресный файл, закрытие опросов без имён голосовавших",async()=>{
    const f=await fixture();
    for(let i=0;i<32;i++)f.edit(0,{op:"post",channel:1,text:"Я".repeat(780)});
    f.edit(0,{op:"forum",channel:1,move:{kind:"poll",title:"Встреча",topic:0,options:["Да","Нет"],multi:false}});
    f.edit(0,{op:"forum",channel:1,move:{kind:"vote",id:f.room(0).seq,choices:[1]}});
    await f.freeze(0,1,"transfer");
    const b=await f.publish(0,1);
    expect(JSON.parse(b.offer!).room).toBeUndefined();
    await expect(f.take(1,0)).rejects.toThrow();
    const file=(await f.action(0,{op:"exportGroup",tag})).file!;
    expect(file).not.toContain("Запись");
    await expect(f.take(2,0,file)).rejects.toThrow();
    await expect(f.take(1,0,file.slice(0,300)+"!"+file.slice(301))).rejects.toThrow();
    await f.take(1,0,file);
    expect(f.room(1).posts.length).toBe(33);
    expect(f.room(1).book![0].votes).toEqual([]);
    expect(f.room(1).forum!.polls[0]).toMatchObject({closed:true,mine:[],counts:[0,1]});
  },30000);
  it("проверяет целевое устройство, подпись, последовательность, назначение и версию",async()=>{
    const f=await fixture();
    await expect(f.freeze(0,2,"transfer")).rejects.toThrow();
    await expect(f.action(0,{op:"handoff",mode:"shift",tag,target:f.peer(1),version:1})).rejects.toThrow();
    await f.freeze(0,1,"transfer");await f.publish(0,1);await f.take(1,0);
    const b=snapshotFor(f.room(1),f.peer(2));
    const forged=await sign("altnet-group-succession-v1+jws",grant(b.authority!),await keypair());
    await expect(receiveBoard(f.stores[2],profile,f.view(2),f.peer(1),{...b,authority:forged})).rejects.toThrow();
    await expect(receiveBoard(f.stores[2],"anon",f.view(2),f.peer(1),b)).rejects.toThrow();
    await expect(receiveBoard(f.stores[2],profile,f.view(2),f.peer(2),b)).rejects.toThrow();
    expect(f.stores[2].inbox[0].id).toBe(f.peer(0).id);
  },30000);
  it("восстанавливает на новом устройстве того же профиля после отзыва, запрещает перезапись",async()=>{
    const f=await fixture(),old=f.peer(0),last=snapshotFor(f.room(0),f.peer(2));
    const r=await f.action(0,{op:"saveGroup",tag});
    const cmd={op:"recoverGroup",file:r.file!,code:r.code!} as const;
    expect(cmd.file.includes(cmd.code)||cmd.file.includes("Запись")).toBe(false);
    await expect(f.action(1,cmd)).rejects.toThrow();
    const {backup,recoveryCode}=f.accounts[0];
    f.stores[0]=emptyRooms();
    await expect(f.action(0,cmd)).rejects.toThrow();
    f.sessions[0]=(await recoverAccount({backup,recoveryCode,password:crypto.randomUUID(),deviceName:"Новый"})).session;
    await expect(f.action(0,{...cmd,code:"ALT-G1-"+random()})).rejects.toThrow();
    await f.action(0,cmd);await expect(f.action(0,cmd)).rejects.toThrow();
    expect(f.room(0).posts[0].text).toBe("Запись");
    await f.publish(0,2);
    expect(await receiveBoard(f.stores[2],profile,f.view(2),old,last)).toBe(f.stores[2]);
  },30000);
});
