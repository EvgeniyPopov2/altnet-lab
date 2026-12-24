// Run bundled in an isolated process per synthetic participant. The coordinator
// only relays signed profile cards and encrypted AltNet dm-sync envelopes.
import {strict as assert} from "node:assert";
import {createInterface} from "node:readline";
import {randomBytes} from "node:crypto";
import {createAccount,invitation,fileExchange,lockAccount,unlockAccount,inspectInvitation,confirmInvitation} from "../src/core/identity/account";
import {enqueue,channel,timeline,dialogView,packet,receive} from "../src/core/identity/dialog";
import {fileDigest} from "../src/core/identity/attachmentCrypto";

const slot=Number(process.argv[2]);
const slots=[0,1,2], others=slots.filter(i=>i!==slot);
assert.equal(others.length,2);
const name=["Маяк","Кедр","Ветер"][slot];
const password=randomBytes(24).toString("base64url");
let {session,vault}=await createAccount({name,callsign:name,fastName:"Север",fastCallsign:"Север",
  deviceName:"QA",password});
const profile="anon",origin=session.deviceIds.anon;
const state={enabled:true,clock:0,records:{}};
const input=createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]();
const output=data=>process.stdout.write(JSON.stringify(data)+"\n");
async function round(send){
  output(send);
  const line=await input.next();
  assert(!line.done);
  const incoming=JSON.parse(line.value);
  assert.equal(incoming.length,3);
  return incoming;
}
const card=invitation(session,profile);
const cards=await round({card,pin:session.personas.anon.fingerprint});
assert.equal(new Set(cards.map(row=>row.pin)).size,3);
const links=[];
const phrase=(from,to,n)=>"✉ "+from+" → "+to+" · "+n+" 🌍";
for(const i of others){
  const {card,pin}=cards[i];
  await assert.rejects(inspectInvitation(card,"fast"));
  await assert.rejects(confirmInvitation(card,cards[slot].pin,profile));
  const person=await confirmInvitation(card,pin,profile);
  const to={contact:person.id,device:person.devices[0].id};
  const link=fileExchange(session,profile,person,to.device,()=>{});
  const lines=()=>channel(dialogView(state,origin).messages,origin,to);
  const add=(kind,text,target="")=>enqueue(state,origin,to,{kind,target,text});
  links[i]={link,lines,add,to,person};
  // Queue without a connection, exceed one 32-event packet on every route.
  for(let n=0;n<35;n++)add("text",phrase(slot,i,n));
  assert(lines().every(r=>!r.ack));
}
async function seal(i){
  const {lines,to,link}=links[i];
  const bytes=packet(lines(),origin,to);
  const e=await link.encode(bytes,"txt",{scope:"dm-sync",caption:"v1",note:false});
  return {id:e.id,header:e.header,body:Buffer.from(e.bytes).toString("base64")};
}
async function accept(i,e){
  const {link,to}=links[i];
  const meta=await link.inspect(e.id,e.header,false);
  assert.equal(meta.delivery?.scope,"dm-sync");
  const read=await link.reader(meta);
  const data=await read(0,Buffer.from(e.body,"base64"));
  assert.equal(await fileDigest(data),meta.cid);
  receive(state,origin,to,data);
}
let first,earliest;
for(let step=0;step<5;step++){
  const sent=[null,null,null];
  for(const i of others)sent[i]=step===1?first[i]:await seal(i);
  if(!step)first=sent;
  const incoming=await round(sent);
  if(!step)earliest=incoming;
  if(step===2){
    // Посреди обмена блокируем сеанс. До повторного входа отправлять нельзя.
    const snapshot=JSON.stringify(state);
    lockAccount(session);
    await assert.rejects(seal(others[0]));
    session=await unlockAccount(vault,password);
    assert.equal(session.deviceIds.anon,origin);
    for(const i of others){
      const row=links[i];
      row.link=fileExchange(session,profile,row.person,row.to.device,()=>{});
    }
    assert.equal(JSON.stringify(state),snapshot);
  }
  for(const i of others){
    const env=incoming[i][slot],{lines,add}=links[i];
    const other=others.find(n=>n!==i);
    if(step===0){
      // A packet for another recipient and an incomplete download must not change history.
      const clock=state.clock;
      await assert.rejects(accept(i,incoming[i][other]));
      await assert.rejects(accept(i,{...env,body:env.body.slice(0,-8)}));
      assert.equal(state.clock,clock);
    }
    await accept(i,env);
    const rows=lines().filter(r=>!r.sent);
    if(step<3)assert.equal(rows.length,32);
    if(step===1){
      assert(lines().every(x=>!x.ack));
      assert.throws(()=>add("edit","чужая правка",rows[0].event.id));
      add("seen","",rows[0].event.id);
      add("seen","",rows[0].event.id);
      add("react","👍",rows[1].event.id);
      add("edit","Исправлено",lines().find(r=>r.sent&&r.event.seq===3).event.id);
      add("text","Ответ",rows[3].event.id);
    }
    if(step===2)assert.equal(lines().filter(x=>x.ack).length,32);
    if(step===4){
      // Повтор старого пакета после подтверждения не должен сбрасывать отметки.
      const snapshot=JSON.stringify(state);
      await accept(i,earliest[i][slot]);
      assert.equal(JSON.stringify(state),snapshot);
      const history=timeline(lines());
      assert.equal(history.length,72);
      assert.equal(lines().length,78);
      assert(lines().every(r=>!r.sent||r.ack));
      for(const sent of [true,false]){
        const rows=history.filter(r=>r.sent===sent).sort((a,b)=>a.event.seq-b.event.seq);
        assert.equal(rows.length,36);
        for(let n=0;n<35;n++)assert.equal(rows[n].body,n===2?"Исправлено":phrase(sent?slot:i,sent?i:slot,n));
        assert(rows[0].seen&&rows[2].edited);
        assert.equal(sent?rows[1].theirs:rows[1].mine,"👍");
        assert.equal(rows[35].event.target,history.find(r=>r.sent!==sent&&r.event.seq===4).event.id);
      }
    }
  }
}
lockAccount(session);
await assert.rejects(seal(others[0]));
output({ok:true,peer:slot,dialogs:2,sent:72,received:72,eventsConfirmed:78});
process.exitCode=0;
process.stdin.destroy();
