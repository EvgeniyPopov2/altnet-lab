import type {AirMember,AirStatus} from "./contactAir";

export type HallPolicy={key:string;host:string;seats:Record<string,number>};
export type HallBridge={
  status:AirStatus;busy:boolean;error:string;
  book:{me:AirMember;own:string;contacts:{member:AirMember;card:string}[]};
  invitation?:{room:string;members:AirMember[];sender:string;cinema?:string};
  act:(op:string,arg?:unknown)=>Promise<void>;
};

// Одно открытое окно, одна сессия. Сведения о правах берём из проверенной
// ленты текущего кинозала. События страниц и iframe сюда не попадают.
let rules:HallPolicy|undefined,bridge:HallBridge|undefined;
// Намерение присоединиться позволяет только дождаться обновления списка.
// Оно не публикуется в airPoll и не даёт прав на вход, звук или видео.
let awaiting:Pick<HallPolicy,"key"|"host">|undefined;
const listeners=new Set<()=>void>();
export const cinemaAir={
  subscribe:(listener:()=>void)=>{listeners.add(listener);return ()=>{listeners.delete(listener);};},
  get:()=>bridge,
  publish:(value?:HallBridge)=>{bridge=value;listeners.forEach(f=>f());},
  bind:(value:HallPolicy)=>{
    rules=value;
    return ()=>{if(rules===value)rules=undefined;};
  },
  expectRoster:(key:string,host:string)=>{
    const token={key,host};
    awaiting=token;
    return ()=>{if(awaiting===token)awaiting=undefined;};
  },
  waitingFor:(key:string,host:string)=>!rules&&awaiting?.key===key&&awaiting.host===host,
  policy:()=>rules
};
