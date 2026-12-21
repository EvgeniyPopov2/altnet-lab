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
const listeners=new Set<()=>void>();
export const cinemaAir={
  subscribe:(listener:()=>void)=>{listeners.add(listener);return ()=>{listeners.delete(listener);};},
  get:()=>bridge,
  publish:(value?:HallBridge)=>{bridge=value;listeners.forEach(f=>f());},
  bind:(value:HallPolicy)=>{
    rules=value;
    return ()=>{if(rules===value)rules=undefined;};
  },
  policy:()=>rules
};
