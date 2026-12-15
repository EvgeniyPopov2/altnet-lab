import {describe,expect,it} from "vitest";
import {base64url} from "jose";
import {digest,envelope,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {makeReputationStatement,inspectReputationStatement,REPUTATION_STATEMENT_TYPE} from "./reputationStatement";
import {evaluateReputationV2,inspectReputationV2Event,makeReputationV2Event,REPUTATION_V2_TYPE} from "./reputationV2";

const subject={kind:"person" as const,id:"a".repeat(64)};
async function fixture() {
  const [root,writer,first,second,outsider]=await Promise.all(Array.from({length:5},()=>keypair()));
  const one=await device(first.x,"Первое"),two=await device(second.x,"Второе");
  const row:Roster={v:1,profile:"fast",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",
    name:"Участник",callsign:"Волна",devices:[one]};
  const initial=await signedCard([],row,root);
  const chain=unpack("alt://contact/v1/",initial) as string[];
  const current=await signedCard(chain,{...row,revision:2,prev:await digest(chain[0]),kind:"edit",devices:[one,two]},writer);
  const emit=(key:typeof first,dev:string,mark:"trusted"|"caution"|"blocked"|null,parents:string[]=[])=>
    makeReputationV2Event(current,dev,subject,mark,[...parents].sort(),event=>sign(REPUTATION_V2_TYPE,event,key));
  return {current,one,two,first,second,outsider,writer,row,emit};
}

describe("Причинная модель оценок v2: изолированное ядро",()=>{
  it("проверяет подпись и отвергает подмену, другой профиль, объект и v1",async()=>{
    const f=await fixture();
    const token=await f.emit(f.first,f.one.id,"trusted");
    expect((await inspectReputationV2Event(token,"fast",f.current)).event.mark).toBe("trusted");
    const wrapper=unpack("alt://reputation/v2/",token) as {card:string;signature:string};
    const reordered=envelope("alt://reputation/v2/",{signature:wrapper.signature,card:wrapper.card});
    const spaced="alt://reputation/v2/"+base64url.encode(new TextEncoder().encode(JSON.stringify(wrapper,null,2)));
    await expect(inspectReputationV2Event(reordered,"fast",f.current)).rejects.toThrow(/Неканоническая/);
    await expect(inspectReputationV2Event(spaced,"fast",f.current)).rejects.toThrow(/Неканоническая/);
    await expect(evaluateReputationV2("fast",f.current,subject,[token,reordered])).rejects.toThrow(/Неканоническая/);
    const parts=wrapper.signature.split(".");
    parts[2]=(parts[2][0]==="A"?"B":"A")+parts[2].slice(1);
    await expect(inspectReputationV2Event(envelope("alt://reputation/v2/",{...wrapper,signature:parts.join(".")}),"fast",f.current)).rejects.toThrow();
    const forged=await f.emit(f.outsider,f.one.id,"trusted");
    await expect(inspectReputationV2Event(forged,"fast",f.current)).rejects.toThrow();
    await expect(inspectReputationV2Event(token,"anon",f.current)).rejects.toThrow();
    await expect(evaluateReputationV2("fast",f.current,{kind:"person",id:"b".repeat(64)},[token])).rejects.toThrow();
    const old=await makeReputationStatement(f.current,f.one.id,{...subject,mark:"trusted",label:""},
      event=>sign(REPUTATION_STATEMENT_TYPE,event,f.first));
    expect((await inspectReputationStatement(old,"fast",f.current)).mark).toBe("trusted");
    await expect(inspectReputationV2Event(old,"fast",f.current)).rejects.toThrow();
    await expect(inspectReputationStatement(token,"fast",f.current)).rejects.toThrow();
  },30000);

  it("не возвращает старую отметку повторной доставкой после подписанного отзыва",async()=>{
    const f=await fixture();
    const old=await f.emit(f.first,f.one.id,"trusted"),oldId=await digest(old);
    const next=await f.emit(f.first,f.one.id,"caution",[oldId]),nextId=await digest(next);
    const withdrawn=await f.emit(f.first,f.one.id,null,[nextId]);
    const docs=[old,next,withdrawn,old,next];
    expect(await evaluateReputationV2("fast",f.current,subject,docs)).toEqual({
      state:"revoked",heads:[await digest(withdrawn)],missing:[],mark:null});
    expect(await evaluateReputationV2("fast",f.current,subject,[...docs].reverse())).toEqual(
      await evaluateReputationV2("fast",f.current,subject,docs));
    expect(await evaluateReputationV2("fast",f.current,subject,[withdrawn])).toEqual({
      state:"incomplete",heads:[await digest(withdrawn)],missing:[nextId],mark:null});
  },30000);

  it("не выбирает между ветвями устройств и принимает только явное подписанное слияние",async()=>{
    const f=await fixture();
    const base=await f.emit(f.first,f.one.id,"trusted"),baseId=await digest(base);
    const a=await f.emit(f.first,f.one.id,"caution",[baseId]);
    const b=await f.emit(f.second,f.two.id,"blocked",[baseId]);
    const heads=[await digest(a),await digest(b)].sort();
    expect(await evaluateReputationV2("fast",f.current,subject,[base,a,b])).toEqual({state:"conflict",heads,missing:[],mark:null});
    const merged=await f.emit(f.first,f.one.id,"trusted",heads);
    expect(await evaluateReputationV2("fast",f.current,subject,[base,a,b,merged,b])).toEqual({
      state:"active",heads:[await digest(merged)],missing:[],mark:"trusted"});
    const later=await f.emit(f.second,f.two.id,"blocked",[baseId]);
    expect((await evaluateReputationV2("fast",f.current,subject,[base,a,b,merged,later])).state).toBe("conflict");
  },30000);

  it("отказывает на некорректных родителях, чрезмерной истории и отмене",async()=>{
    const f=await fixture();
    await expect(f.emit(f.first,f.one.id,"trusted",["a".repeat(64),"a".repeat(64)])).rejects.toThrow();
    await expect(evaluateReputationV2("fast",f.current,subject,Array(257).fill("bad"))).rejects.toThrow();
    const token=await f.emit(f.first,f.one.id,"trusted");
    await expect(evaluateReputationV2("fast",f.current,subject,[token],AbortSignal.abort())).rejects.toThrow();
  },30000);

  it("перепроверяет устройство по действующей карточке контакта",async()=>{
    const f=await fixture();
    const token=await f.emit(f.second,f.two.id,"trusted");
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",
      devices:[f.one,{...f.two,revoked:true}]},f.writer);
    await expect(evaluateReputationV2("fast",revoked,subject,[token])).rejects.toThrow();
    // A valid active-device successor does not authenticate a parent signed by
    // an already revoked device. The whole history stays unavailable until a
    // separately designed, authenticated cutover is implemented.
    const successor=await f.emit(f.first,f.one.id,null,[await digest(token)]);
    await expect(evaluateReputationV2("fast",revoked,subject,[token,successor])).rejects.toThrow();
    expect((await evaluateReputationV2("fast",f.current,subject,[token])).state).toBe("active");
  },30000);
});
