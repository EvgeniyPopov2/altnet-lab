import {describe,expect,it} from "vitest";
import {digest,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {makeReputationV2Event,REPUTATION_V2_TYPE} from "./reputationV2";
import {makeRootCheckpoint,verifyRootCheckpoint,REPUTATION_CHECKPOINT_TYPE} from "./reputationCheckpoint";

const subject={kind:"person" as const,id:"a".repeat(64)};
async function fixture() {
  const [root,writer,first,second,outsider]=await Promise.all(Array.from({length:5},()=>keypair()));
  const one=await device(first.x,"Первое"),two=await device(second.x,"Второе");
  const row:Roster={v:1,profile:"fast",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Тест",callsign:"Волна",devices:[one]};
  const initial=await signedCard([],row,root),chain=unpack("alt://contact/v1/",initial) as string[];
  const active=await signedCard(chain,{...row,revision:2,prev:await digest(chain[0]),kind:"edit",devices:[one,two]},writer);
  const activeChain=unpack("alt://contact/v1/",active) as string[];
  const revoked=await signedCard(activeChain,{...row,revision:3,prev:await digest(activeChain[1]),kind:"edit",devices:[one,{...two,revoked:true}]},writer);
  const event=(mark:"trusted"|"caution",parents:string[]=[])=>makeReputationV2Event(active,two.id,subject,mark,parents,c=>sign(REPUTATION_V2_TYPE,c,second));
  return {root,first,second,outsider,active,revoked,event};
}
describe("Экспериментальный корневой checkpoint после отзыва устройства",()=>{
  it("принимает только явное корневое решение по сохранённой истории и защищает от повтора checkpoint",async()=>{
    const f=await fixture(),old=await f.event("trusted"),oldId=await digest(old);
    const checkpoint=await makeRootCheckpoint(f.revoked,subject,"caution",[oldId],null,c=>sign(REPUTATION_CHECKPOINT_TYPE,c,f.root));
    const result=await verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old],new Set([oldId]),null,[oldId]);
    expect(result.claims.mark).toBe("caution");
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old],new Set([oldId]),result.id,[oldId])).rejects.toThrow();
    await expect(verifyRootCheckpoint(checkpoint,"anon",f.revoked,[old],new Set([oldId]),null,[oldId])).rejects.toThrow();
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old],new Set(),null,[oldId])).rejects.toThrow();
  },30000);
  it("отвергает новую подпись отозванного устройства, неизвестные ветви и чужой корень",async()=>{
    const f=await fixture(),old=await f.event("trusted"),id=await digest(old);
    const after=await f.event("caution",[id]),afterId=await digest(after);
    const checkpoint=await makeRootCheckpoint(f.revoked,subject,"trusted",[id],null,c=>sign(REPUTATION_CHECKPOINT_TYPE,c,f.root));
    // Событие после отзыва не превращается в ранее принятое только из-за подписи.
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old,after],new Set([id]),null,[afterId])).rejects.toThrow();
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old,after],new Set([id,afterId]),null,[afterId])).rejects.toThrow();
    // Нельзя умолчать о принятой ветви и подставить её более раннюю голову.
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old],new Set([id,afterId]),null,[id])).rejects.toThrow(/все сохранённые события/);
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[old],new Set([id,afterId]),null,[afterId])).rejects.toThrow();
    const fake=await makeRootCheckpoint(f.revoked,subject,"trusted",[id],null,c=>sign(REPUTATION_CHECKPOINT_TYPE,c,f.outsider));
    await expect(verifyRootCheckpoint(fake,"fast",f.revoked,[old],new Set([id]),null,[id])).rejects.toThrow();
    await expect(verifyRootCheckpoint(checkpoint,"fast",f.revoked,[],new Set(),null,[id])).rejects.toThrow();
  },30000);
});
