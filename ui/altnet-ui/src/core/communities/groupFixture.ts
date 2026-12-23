import {expect} from "vitest";
import {createAccount,groupCommand,roomExchange,type AccountSession} from "../identity/account";
import type {ProfileView} from "../identity/accountService";
import {applyEdit,checkedStore,emptyRooms,hosted,snapshotFor,type Edit,type Store} from "./rooms";
import {enrollGroup} from "./groups";
import {receiveBoard,type GroupAction} from "./succession";

export const tag="c123456789012345",profile="fast";
export async function fixture(extra=false){
  const accounts=await Promise.all(["Зима","Север","Порт",...(extra?["Гранит"]:[])].map(callsign=>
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
