import {describe,expect,it} from "vitest";
import {base64url} from "jose";
import {digest,envelope,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {evaluateReputationV2,inspectReputationV2Event,makeReputationV2Event,REPUTATION_V2_TYPE} from "./reputationV2";

const subject={kind:"person" as const,id:"a".repeat(64)};
async function author(){
  const [root,writer,first,second]=await Promise.all(Array.from({length:4},()=>keypair()));
  const one=await device(first.x,"Первое"),two=await device(second.x,"Второе");
  const row:Roster={v:1,profile:"fast",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Участник",callsign:"Волна",devices:[one]};
  const original=await signedCard([],row,root),chain=unpack("alt://contact/v1/",original) as string[];
  const current=await signedCard(chain,{...row,revision:2,prev:await digest(chain[0]),kind:"edit",devices:[one,two]},writer);
  async function emit(key:typeof first,deviceId:string,mark:"trusted"|"caution"|null,parents:string[]=[]){
    return makeReputationV2Event(current,deviceId,subject,mark,[...parents].sort(),event=>sign(REPUTATION_V2_TYPE,event,key));
  }
  return {current,writer,row,one,two,first,second,emit};
}

describe("Независимая проверка причинной истории оценок v2",()=>{
  it("не принимает ту же подпись под другой оболочкой и не создаёт ложную ветвь",async()=>{
    const f=await author(),original=await f.emit(f.first,f.one.id,"trusted");
    const wrapper=unpack("alt://reputation/v2/",original) as {card:string;signature:string};
    const variant=envelope("alt://reputation/v2/",{signature:wrapper.signature,card:wrapper.card});
    expect(variant).not.toBe(original);
    await expect(inspectReputationV2Event(variant,"fast",f.current)).rejects.toThrow();
    await expect(evaluateReputationV2("fast",f.current,subject,[original,variant])).rejects.toThrow();
  },30000);
  it("отклоняет альтернативные base64url паддинговые биты JWS и внешней оболочки",async()=>{
    const f=await author(),original=await f.emit(f.first,f.one.id,"trusted");
    const prefix="alt://reputation/v2/",wrapper=unpack(prefix,original) as {card:string;signature:string};
    const alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    function alternatePadding(part:string) {
      const idx=alphabet.indexOf(part.at(-1)!);
      expect(idx%16).toBe(0);
      const changed=part.slice(0,-1)+alphabet[idx+1];
      expect(base64url.decode(changed)).toEqual(base64url.decode(part));
      return changed;
    }
    const pieces=wrapper.signature.split(".");
    pieces[2]=alternatePadding(pieces[2]);
    const jwsAlias=envelope(prefix,{card:wrapper.card,signature:pieces.join(".")});
    await expect(inspectReputationV2Event(jwsAlias,"fast",f.current)).rejects.toThrow();
    let body=JSON.stringify(wrapper);
    while(new TextEncoder().encode(body).length%3!==1)body+=" ";
    const encoded=base64url.encode(new TextEncoder().encode(body));
    const outerAlias=prefix+alternatePadding(encoded);
    await expect(inspectReputationV2Event(outerAlias,"fast",f.current)).rejects.toThrow();
  },30000);
  it("не принимает другую личность как предка и не объединяет историю от разных авторов",async()=>{
    const a=await author(),b=await author();
    const first=await a.emit(a.first,a.one.id,"trusted"),other=await b.emit(b.first,b.one.id,"trusted");
    const cross=await a.emit(a.first,a.one.id,null,[await digest(other)]);
    await expect(evaluateReputationV2("fast",a.current,subject,[first,cross,other])).rejects.toThrow();
    expect((await evaluateReputationV2("fast",a.current,subject,[first,cross])).state).toBe("incomplete");
  },30000);
  it("при отзыве исторического устройства не принимает старый граф как актуальный",async()=>{
    const f=await author(),base=await f.emit(f.second,f.two.id,"trusted");
    const withdrawal=await f.emit(f.first,f.one.id,null,[await digest(base)]);
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",devices:[f.one,{...f.two,revoked:true}]},f.writer);
    await expect(evaluateReputationV2("fast",revoked,subject,[base,withdrawal])).rejects.toThrow();
  },30000);
});
