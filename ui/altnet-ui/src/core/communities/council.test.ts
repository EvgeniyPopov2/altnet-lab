import {afterEach,describe,it,expect,vi} from "vitest";
import {fixture,tag} from "./groupFixture";
import {applyEdit,boardFrom,snapshotFor,checkedStore} from "./rooms";
import {collectBallot,voteLife,type Ballot} from "./council";
import {receiveBoard} from "./succession";
import {lease} from "./management";

afterEach(()=>{vi.restoreAllMocks();});
async function council(three=false){
  const f=await fixture(three);
  const {peer,room,edit,publish,stores,action,view}=f;
  const root=peer(0),ids=three?[1,2,3]:[1,2];
  ids.slice(1).forEach(n=>edit(0,{op:"grant",peer:peer(n),role:"moderator"}));
  const setup=(members=ids.map(peer))=>action(0,{op:"council",tag,version:room(0).seq,members});
  await expect(setup([peer(1),peer(1)])).rejects.toThrow();
  await setup();
  const refresh=async()=>{for(const i of ids)await publish(0,i);};
  await refresh();
  const b=(i:number)=>boardFrom(stores[i],tag,root)!;
  const motion=(op:"cancel"|"apply"|"release")=>action(0,{op:"motion",tag,action:op,version:room(0).seq});
  const vote=async(i:number,yes=true,id=b(i).council!.seat!.motion?.id??"elect")=>
    (await action(i,{op:"voteCouncil",root,version:b(i).seq,tag,decision:id,yes})).ballot!;
  const deliver=async(i:number,p:Ballot,j=0)=>{
    stores[j]=await collectBallot(stores[j],view(j),"fast",peer(i),p);
  };
  const recover=(i=1)=>action(i,{op:"elect",root,tag,version:b(i)?.seq??0});
  return {...f,motion,setup,b,root,vote,deliver,recover,refresh};
}
describe("Совет группы",()=>{
  it("два из трёх, подмена и повтор голоса, изменение решения и отказ",async()=>{
    const {motion,refresh,vote,deliver,room,edit,peer,freeze,action}=await council(true);
    await expect(freeze(0,1,"transfer")).rejects.toThrow();
    await expect(action(0,{op:"saveGroup",tag})).rejects.toThrow();
    expect(()=>edit(0,{op:"grant",peer:peer(1),role:"removed"})).toThrow();
    edit(0,{op:"guard",strict:true});await refresh();
    const p=await vote(1);
    await expect(deliver(2,p)).rejects.toThrow();
    const forged=structuredClone(p);forged.proof.token=forged.proof.token.slice(0,-6)+"AAAAAA";
    await expect(deliver(1,forged)).rejects.toThrow();
    await deliver(1,p);await deliver(1,p);
    expect(room(0).council!.pending!.votes).toHaveLength(1);
    await deliver(2,await vote(2,false));
    await expect(motion("apply")).rejects.toThrow();expect(room(0).strict).toBeFalsy();
    await motion("cancel");
    edit(0,{op:"guard",strict:true});await refresh();
    await deliver(1,p);expect(room(0).council!.pending!.votes).toHaveLength(0);
    await deliver(1,await vote(1));await deliver(3,await vote(3));
    await motion("apply");expect(room(0).strict).toBe(true);
    await expect(motion("apply")).rejects.toThrow();
  },30000);
  it("проверяет блокировку, срок, повторное назначение и две подписи под роспуском",async()=>{
    const {motion,refresh,vote,deliver,room,edit,view,stores,peer,setup}=await council();
    edit(0,{op:"policy",role:"writer",allow:["post"]});await refresh();
    const one=await vote(1);
    await expect(collectBallot(stores[0],{...view(0),contacts:[]},"fast",peer(1),one)).rejects.toThrow();
    await deliver(1,one);await deliver(2,await vote(2));
    const clock=vi.spyOn(Date,"now").mockReturnValue(room(0).seq+voteLife+1);
    await expect(motion("apply")).rejects.toThrow();clock.mockRestore();
    await motion("cancel");await motion("release");await refresh();
    await deliver(1,await vote(1));await deliver(2,await vote(2));
    await motion("apply");expect(room(0).council).toBeUndefined();
    const fresh=snapshotFor(room(0),peer(2));delete fresh.release;
    await expect(receiveBoard(stores[2],"fast",view(2),peer(0),fresh)).rejects.toThrow();
    await refresh();await setup();await refresh();
    expect(checkedStore(stores[0])).toBe(stores[0]);
  },30000);
  it("ждёт 48 часов, подтверждает преемника, не раскрывает закрытые данные и не принимает старого владельца",async()=>{
    const {b,root,recover,vote,deliver,room,edit,peer,publish,stores,view}=await council();
    const prior=b(2);
    await expect(vote(2)).rejects.toThrow();await expect(recover()).rejects.toThrow();
    vi.spyOn(Date,"now").mockReturnValue(prior.seq+lease+1);
    await expect(recover()).rejects.toThrow();await expect(vote(1)).rejects.toThrow();
    const endorsement=await vote(2);await deliver(2,endorsement,1);await deliver(2,endorsement,1);
    expect(stores[1].endorsements).toHaveLength(1);
    await recover();
    expect(room(1).posts[0].text).toBe("Запись");
    expect(room(1).members).toEqual([]);expect(room(1).reports).toBeUndefined();
    edit(1,{op:"grant",peer:peer(2),role:"writer"});
    const src=peer(1),fresh=snapshotFor(room(1),peer(2));
    await expect(receiveBoard(stores[2],"anon",view(2),src,fresh)).rejects.toThrow();
    await publish(1,2);
    expect(boardFrom(stores[2],tag,root)).toBeUndefined();
    expect(await receiveBoard(stores[2],"fast",view(2),root,{...prior,seq:Date.now()+1,expires:Date.now()+1+lease})).toBe(stores[2]);
    await expect(recover()).rejects.toThrow();
  },30000);
  it("новая версия владельца аннулирует собранное восстановление",async()=>{
    const {b,vote,deliver,recover,edit,refresh}=await council();
    vi.spyOn(Date,"now").mockReturnValue(b(1).seq+lease+1);
    await deliver(2,await vote(2),1);
    edit(0,{op:"post",text:"Снова в сети",channel:1});await refresh();
    await expect(recover()).rejects.toThrow();
  },30000);
  it("закрывает обход через ссылку и применяет изменения каналов, профиля, полномочий и ролей только после голосования",async()=>{
    const {motion,refresh,vote,deliver,room,edit,peer,stores,view}=await council();
    const approve=async()=>{
      await refresh();
      await deliver(1,await vote(1));await expect(motion("apply")).rejects.toThrow();
      await deliver(2,await vote(2));await motion("apply");
    };
    const other={id:"e".repeat(64),device:"b".repeat(64)};
    expect(()=>edit(0,{op:"issue",role:"moderator",peer:other,minutes:60,nonce:crypto.randomUUID()})).toThrow();
    edit(0,{op:"channel",name:"Архив",min:"reader"});
    edit(0,{op:"drop",channel:room(0).seq});expect(room(0).channels).toHaveLength(2);
    await approve();expect(room(0).channels).toHaveLength(1);
    edit(0,{op:"group",group:{name:"Сигнал",icon:1,about:""},create:false});
    expect(room(0).group!.name).toBe("Станция");await approve();expect(room(0).group!.name).toBe("Сигнал");
    edit(0,{op:"delegate",peer:peer(2),allow:["review"]});
    expect(room(0).members.find(m=>m.id===peer(2).id)?.office).toBeUndefined();
    await approve();
    expect(room(0).members.find(m=>m.id===peer(2).id)?.office?.allow).toEqual(["review"]);
    const state=stores[0];
    const external={...view(0),contacts:[...view(0).contacts,{...view(1),id:other.id,
      devices:[{...view(1).devices[0],id:other.device}]}]};
    const updated=applyEdit(state,external,tag,{op:"grant",peer:other,role:"moderator"});
    const changed=updated.hosted.find(h=>h.tag===tag)!;
    expect(changed.council!.pending!.motion.edit.op).toBe("grant");
    expect(changed.members.some(m=>m.id===other.id)).toBe(false);
  },30000);
  it("отвергает попытку скрыть совет, сменить преемника, голос другого профиля и подмену содержимого",async()=>{
    const {b,root,edit,room,peer,stores,view,refresh,vote,deliver,motion}=await council();
    const fake=structuredClone(b(2));
    fake.seq++;fake.expires!++;
    fake.council!.seat!.target=peer(2);
    await expect(receiveBoard(stores[2],"fast",view(2),root,fake)).rejects.toThrow();
    delete fake.council;
    await expect(receiveBoard(stores[2],"fast",view(2),root,fake)).rejects.toThrow();
    edit(0,{op:"guard",strict:true});await refresh();
    const p=await vote(1);
    expect(await collectBallot(stores[0],view(0),"anon",peer(1),p)).toBe(stores[0]);
    await deliver(1,p);await deliver(2,await vote(2));
    room(0).council!.pending!.motion.edit={op:"guard",strict:false};
    await expect(motion("apply")).rejects.toThrow();
    expect(room(0).strict).toBeUndefined();
  },30000);
  it("после истечения подписи нужно новое согласие, после отзыва контакт не может восстановить группу",async()=>{
    const {b,vote,deliver,recover,peer,stores,view}=await council();
    const now=b(1).seq+lease+1;
    const clock=vi.spyOn(Date,"now").mockReturnValue(now);
    const p=await vote(2);
    const who=view(1);
    const removed={...who,contacts:who.contacts.map(x=>x.id===peer(2).id?{...x,devices:x.devices.map(d=>({...d,revoked:true}))}:x)};
    await expect(collectBallot(stores[1],removed,"fast",peer(2),p)).rejects.toThrow();
    await deliver(2,p,1);
    clock.mockReturnValue(now+voteLife);
    await expect(recover()).rejects.toThrow();
    await deliver(2,await vote(2),1);await recover();
  },30000);
});
