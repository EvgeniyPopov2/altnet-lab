import {describe,expect,it} from "vitest";
import {digest,envelope,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {inspectReputationGraph,reputationGraphBundle} from "./reputationGraph";
import {makeReputationV2Event,REPUTATION_V2_TYPE} from "./reputationV2";

const subject={kind:"person" as const,id:"a".repeat(64)};

// Изолированные ключи и карточки создаются заново в памяти каждого теста.
async function fixture() {
  const [root,writer,primary,secondary,outsider]=await Promise.all(Array.from({length:5},()=>keypair()));
  const one=await device(primary.x,"Первое"),two=await device(secondary.x,"Второе");
  const row:Roster={v:1,profile:"anon",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",
    name:"Участник",callsign:"След",devices:[one]};
  const initial=await signedCard([],row,root);
  const original=unpack("alt://contact/v1/",initial) as string[];
  const current=await signedCard(original,{...row,revision:2,prev:await digest(original[0]),kind:"edit",devices:[one,two]},writer);
  const chain=unpack("alt://contact/v1/",current) as string[];
  const revoked=await signedCard(chain,{...row,revision:3,prev:await digest(chain[1]),kind:"edit",
    devices:[one,{...two,revoked:true}]},writer);
  const emit=(key:typeof primary,dev:string,mark:"trusted"|"caution"|null,parents:string[]=[])=>
    makeReputationV2Event(current,dev,subject,mark,[...parents].sort(),event=>sign(REPUTATION_V2_TYPE,event,key));
  return {current,revoked,one,two,primary,secondary,outsider,emit};
}

describe("Анонимная подписанная история оценок: проверка получателя",()=>{
  it("принимает только полную историю и сохраняет отзыв при повторе событий",async()=>{
    const f=await fixture();
    const first=await f.emit(f.primary,f.one.id,"trusted");
    const next=await f.emit(f.primary,f.one.id,"caution",[await digest(first)]);
    const withdrawal=await f.emit(f.primary,f.one.id,null,[await digest(next)]);
    const graph=reputationGraphBundle([first,next,withdrawal]);
    const result=await inspectReputationGraph(graph,"anon",f.current);
    expect(result.result.state).toBe("revoked");
    expect(result.result.mark).toBeNull();
    await expect(inspectReputationGraph(reputationGraphBundle([withdrawal]),"anon",f.current)).rejects.toThrow();
    await expect(inspectReputationGraph(reputationGraphBundle([first,first]),"anon",f.current)).rejects.toThrow();
    await expect(inspectReputationGraph(graph,"fast",f.current)).rejects.toThrow();
  },30000);

  it("отвергает чужую и подменённую подпись, а также отозванное устройство",async()=>{
    const f=await fixture();
    const valid=await f.emit(f.secondary,f.two.id,"trusted");
    expect((await inspectReputationGraph(reputationGraphBundle([valid]),"anon",f.current)).result.state).toBe("active");
    await expect(inspectReputationGraph(reputationGraphBundle([valid]),"anon",f.revoked)).rejects.toThrow();
    const forged=await f.emit(f.outsider,f.two.id,"trusted");
    await expect(inspectReputationGraph(reputationGraphBundle([forged]),"anon",f.current)).rejects.toThrow();
    const wrapper=unpack("alt://reputation/v2/",valid) as {card:string;signature:string};
    const parts=wrapper.signature.split(".");
    parts[2]=(parts[2][0]==="A"?"B":"A")+parts[2].slice(1);
    const altered=envelope("alt://reputation/v2/",{...wrapper,signature:parts.join(".")});
    await expect(inspectReputationGraph(reputationGraphBundle([altered]),"anon",f.current)).rejects.toThrow();
  },30000);
});
