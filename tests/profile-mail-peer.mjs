// Изолированный процесс на каждой ВМ. Ключи и пароли не выходят из процесса.
// На другой стороне stdin/stdout — адаптер локальной очереди, ClamAV и сетевых служб.
import {createInterface} from "node:readline";
import {strict as assert} from "node:assert";
import {accountService as account} from "../ui/altnet-ui/src/core/identity/accountService";
import {fileTransfer,peerTag} from "../ui/altnet-ui/src/core/identity/fileTransfer";
import {card,history} from "../ui/altnet-ui/src/core/identity/accountRoster";
import {openMail} from "../ui/altnet-ui/src/core/mail/mailbox";
import {address} from "../ui/altnet-ui/src/core/mail/letter";
const input=createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]();
const receive=async()=>JSON.parse((await input.next()).value);
const output=msg=>process.stdout.write(JSON.stringify(msg)+"\n");
async function main(){
  const {profile,n,discover,chain}=await receive();
  const storage=new Map();
  let sealed;
  const localStorage={getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)};
  globalThis.window=Object.assign(new EventTarget(),{localStorage,location:{protocol:"test:"}});
  globalThis.localStorage=localStorage;
  globalThis.BroadcastChannel=undefined;
  account.store={read:async()=>structuredClone(sealed??null),write:async(revision,data,signal)=>{
    signal.throwIfAborted();assert.equal(revision,sealed?.revision??0);sealed=structuredClone(data);
  }};
  account.syncProfile=()=>profile;
  const password=crypto.randomUUID();
  await account.register({name:"Север",callsign:"Маяк"+n,fastName:"Луна",fastCallsign:"Озеро"+n,deviceName:"Стенд",password});
  const other=profile==="anon"?"fast":"anon";
  const untouched=await account.exportCard(other);
  let collision;
  if(n===1&&!chain){
    await account.setMailName(profile,"evgeniy");
    collision=await account.exportCard(profile);
  }
  const name=(chain?["north","keeper","transit","evgeniy"]:["north","keeper","evgeniy"])[n];
  await account.setMailName(profile,name);
  const me=account.getSnapshot().profiles[profile];
  assert.equal(me.mailName,name);
  assert.equal(await account.exportCard(other),untouched);
  assert.equal((await history(await account.exportCard(profile,true))).persona.mailName,undefined);
  const full=await account.exportCard(profile);
  const {chain:historyChain,presentation}=await history(full,profile);
  await assert.rejects(history(full,other));
  await assert.rejects(history(card(historyChain,presentation.slice(0,-6)+"broken"),profile));
  output({id:me.id,device:me.deviceId,card:full,collision});
  const {people}=await receive();
  for(const [k,p] of people.entries()){
    if(k===n||!p)continue;
    await account.trustContact(profile,!chain&&!discover&&n===0&&k===1?p.collision:p.card,p.id);
    if(chain||k===1||n===1)await account.setReputation(profile,"person",p.id,"trusted");
  }
  const ctrl=new AbortController();
  const open=()=>openMail(profile,me.id,me.deviceId,ctrl.signal,()=>{});
  const recipient="plans+evgeniy@mail.alt";
  if(chain){
    assert.equal(people.length,4);
    for(const [i,p] of people.entries())assert.equal(!!p,Math.abs(i-n)<=1);
    const contacts=account.getSnapshot().profiles[profile].contacts;
    assert.equal(contacts.length,n===0||n===3?1:2);
    if(n===0)assert.deepEqual(account.mailOwners(profile,me.id,me.deviceId,"evgeniy"),[]);
  }
  if(discover&&!chain&&n!==1){
    assert.equal(people[2-n],null);
    assert.deepEqual(account.getSnapshot().profiles[profile].contacts.map(p=>p.id),[people[1].id]);
    const initial=await open();
    assert.throws(()=>initial.lookup(recipient));
  }
  if(n===0&&!discover&&!chain){
    const first=await open();
    assert.throws(()=>first.lookup(recipient),/Несколько/);
    await assert.rejects(first.pinAddress(recipient,people[2].id));
    await account.updateContact(profile,people[1].card);
    await assert.rejects(account.updateContact(profile,people[1].collision));
    const updated=await open();
    assert.equal(updated.lookup(recipient).pinned,false);
    await assert.rejects(updated.pinAddress(recipient,people[1].id));
    await updated.pinAddress(recipient,people[2].id);
    account.lock();
    assert.throws(()=>updated.lookup(recipient));
    await account.unlock(password);
  }
  let api=await open();
  if(chain){
    assert.equal(api.snapshot().settings.chainSearch,false);
    await api.configure({...api.snapshot().settings,acceptSearch:n===3,relaySearch:n===1||n===2,chainSearch:n!==0});
    if(n===0)assert.throws(()=>api.lookup(recipient));
  }else if(discover){
    assert.ok(!api.snapshot().settings.acceptSearch&&!api.snapshot().settings.relaySearch);
    await api.configure({...api.snapshot().settings,acceptSearch:n===2,relaySearch:n===1});
  }
  const secret="Спрятанное письмо";
  const body="Письмо с проверкой\nзащищённого вложения.";
  const content="Проверка номер 042\n";
  globalThis.labRecords={linuxSites:true,batch:async(bucket,[{key,value}])=>{
    const scan=bucket==="document-cdr";
    const bytes=scan?value:value.bytes;
    if(!scan){
      assert.equal(value.profile,profile);
      if(bytes)for(const token of [secret,body,content,"evgeniy"])assert.ok(!Buffer.from(bytes).includes(token));
    }
    output({rpc:true,scan,key,fields:scan?{}:{...value,bytes:undefined},data:bytes?Buffer.from(bytes).toString("base64"):""});
    const reply=await receive();
    if(reply.failed)throw Error("Недоступно");
    const result=Uint8Array.from(Buffer.from(reply.data,"base64"));
    return [result.buffer];
  }};
  function privateArchive(){
    const records=[...storage].filter(([key])=>key.startsWith("altnet.profile-mail.v1."));
    assert.equal(records.length,1);
    for(const word of [secret,body,content,"evgeniy",me.id,people[2]?.id].filter(Boolean))assert.ok(!JSON.stringify(records).includes(word));
  }
  output({ready:true});
  for(;;){
    const {action,expected}=await receive();
    if(chain&&action!=="stop"){
      const reopen=async()=>{
        privateArchive();
        account.lock();
        await account.unlock(password);
        api=await open();
      };
      if(action==="ask"){
        await api.discovery.ask(recipient,people[1],2);
        await assert.rejects(api.discovery.ask(recipient,people[1],2));
        await reopen();
        const row=api.snapshot().searches[0];
        assert.equal(row.state,"waiting");
        assert.ok(row.secret&&row.question.chain.limit===2);
        output({noRecipientCard:true,asked:true,pendingRestored:true,duplicateBlocked:true});
      }else if(action==="forward"||action==="return"){
        const outward=action==="forward",p=people[outward?n-1:n+1];
        assert.deepEqual(await api.poll(p.id,p.device),{direct:true,added:0,failed:0});
        await reopen();
        const row=api.snapshot().searches[0];
        assert.equal(row.state,outward?"forwarded":"closed");
        if(outward){
          assert.equal(row.peer.id,people[n+1].id);
          assert.equal(row.back.id,people[n-1].id);
        }
        assert.ok(!row.proof&&!row.secret);
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,2);
        assert.equal(account.getSnapshot().profiles[other].contacts.length,0);
        output({routed:true,neighborsOnly:true,restored:true,noReplyKey:true});
      }else{
        assert.ok(action==="answer"||action==="accept");
        const incoming=action==="answer",p=people[incoming?2:1];
        assert.deepEqual(await api.poll(p.id,p.device),{direct:true,added:0,failed:0});
        const row=api.snapshot().searches[0];
        assert.equal(row?.state,incoming?"incoming":"found");
        assert.equal(row.peer.id,expected);
        assert.equal(row.secret,undefined);
        await assert.rejects(api.discovery.approve(row.question.nonce,p.id));
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,1);
        const peer=await api.discovery.approve(row.question.nonce,expected);
        assert.equal(peer.id,expected);
        await assert.rejects(api.discovery.approve(row.question.nonce,expected));
        await reopen();
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,2);
        assert.equal(account.getSnapshot().profiles[other].contacts.length,0);
        assert.equal(await account.exportCard(other),untouched);
        if(!incoming){
          assert.equal(api.lookup(recipient).id,expected);
          assert.equal(api.lookup(recipient).pinned,true);
          assert.equal(api.lookup(recipient).box,"plans");
        }
        output({verified:true,replayBlocked:true,wrongKeyBlocked:true,otherProfileIsolated:true,restored:true});
      }
      continue;
    }
    if(discover&&action==="ask"){
      await api.discovery.ask(recipient,people[1]);
      await assert.rejects(api.discovery.ask(recipient,people[1]));
      assert.equal(api.snapshot().searches[0].state,"waiting");
      account.lock();await account.unlock(password);api=await open();
      assert.equal(api.snapshot().searches[0].state,"waiting");
      privateArchive();
      output({noRecipientCard:true,asked:true,duplicateBlocked:true,pendingRestored:true});
      continue;
    }
    if(discover&&["relayAsk","relayAnswer"].includes(action)){
      const p=people[action==="relayAsk"?0:2];
      assert.deepEqual(await api.poll(p.id,p.device),{direct:true,added:0,failed:0});
      assert.equal(api.snapshot().searches[0]?.state,action==="relayAsk"?"forwarded":"closed");
      output({forwarded:true});
      continue;
    }
    if(discover&&["answer","accept"].includes(action)){
      const incoming=action==="answer";
      const status=await api.poll(people[1].id,people[1].device);
      assert.deepEqual(status,{direct:true,added:0,failed:0});
      const row=api.snapshot().searches[0];
      assert.equal(row?.state,incoming?"incoming":"found");
      assert.equal(row.peer.id,expected);
      const nonce=row.question.nonce;
      await assert.rejects(api.discovery.approve(nonce,people[1].id));
      assert.equal(account.getSnapshot().profiles[profile].contacts.length,1);
      const peer=await api.discovery.approve(nonce,expected);
      assert.equal(peer.id,expected);
      people[2-n]=peer;
      await assert.rejects(api.discovery.approve(nonce,expected));
      assert.equal(await account.exportCard(other),untouched);
      assert.equal(account.getSnapshot().profiles[other].contacts.length,0);
      account.lock();
      await account.unlock(password);api=await open();
      assert.equal(account.getSnapshot().profiles[profile].contacts.length,2);
      if(!incoming)assert.equal(api.lookup(recipient).pinned,true);
      privateArchive();
      output({verified:true,replayBlocked:true,wrongKeyBlocked:true,otherProfileIsolated:true});
      continue;
    }
    const [a,,b]=people;
    if(action==="stop")return;
    if(action==="send"){
      await api.configure({...api.snapshot().settings,boxes:["studio"]});
      assert.equal(api.lookup(recipient).pinned,true);
      assert.equal(api.lookup(recipient).id,b.id);
      const result=await api.send({address:recipient,boundId:b.id,from:"studio",device:b.device,subject:secret,text:body},
        [new File([content],"private-path.txt",{type:"text/plain"})]);
      assert.ok(result.archived&&result.helpers===1);
      privateArchive();
      output({sent:true,signedAddress:true,pinRestored:true,otherProfileUnchanged:true,
        ...(!discover?{collisionRejected:true,staleCardRejected:true}:{discovered:true})});
    }else if(action==="keep"){
      const transport=fileTransfer(profile,a.id,a.device,ctrl.signal);
      const offers=await transport.offers();
      assert.equal(offers.length,1);
      const [offer]=offers;
      assert.equal(offer.target,await peerTag(b));
      assert.ok(offer.automatic);
      await assert.rejects(account.fileContact(profile,a.id,a.device).box.inspect(offer.id,offer.header,false));
      await transport.keep(offer,()=>{},true);
      output({stored:true,opaque:true});
    }else if(action==="proof"){
      const proof=await api.proof(api.snapshot().rows[0]);
      assert.equal(proof.copies,1);
      output({confirmed:true});
    }else{
      assert.equal(action,"receive");
      await api.configure({...api.snapshot().settings,boxes:["plans"],tags:[{key:"one",name:"Поход",color:"#87acce"}],
        rules:[{key:"rule",sender:a.id,match:"Спрятанное",files:true,label:"one",action:"important"}]});
      const first=await api.poll(a.id,a.device);
      assert.deepEqual(first,{added:1,direct:false,failed:0});
      const [r]=api.snapshot().rows;
      assert.ok(!r.read&&!r.sent&&r.text===body&&r.subject===secret&&r.issuer===a.id&&r.device===a.device);
      assert.deepEqual(r.via,{from:"studio",to:"plans",reply:"",auto:false});
      assert.ok(r.important&&r.labels[0]==="one");
      await api.mark(r.id);
      await api.saveDraft({key:"saved",address:address(profile,a.id,"studio"),from:"plans",device:a.device,subject:secret,text:body,updated:Date.now()});
      privateArchive();
      account.lock();
      await assert.rejects(api.file(r,0));
      await account.unlock(password);
      const resumed=await open();
      assert.ok(resumed.snapshot().rows[0].read&&resumed.snapshot().settings.boxes[0]==="plans");
      assert.equal(resumed.snapshot().drafts[0].text,body);
      assert.equal(resumed.snapshot().rows[0].labels[0],"one");
      assert.equal((await resumed.poll(a.id,a.device)).added,0);
      assert.equal(resumed.snapshot().rows.length,1);
      const file=await resumed.file(r,0);
      assert.equal((await file.text()).trim(),content.trim());
      assert.equal(file.name,"altnet-1.txt");
      assert.deepEqual(await fileTransfer(profile,a.id,a.device,ctrl.signal).list("inbox"),[]);
      const suspended=await openMail(profile,me.id,me.deviceId,ctrl.signal,()=>{},()=>0);
      await assert.rejects(suspended.poll(a.id,a.device));
      await account.setReputation(profile,"person",a.id,"blocked");
      await assert.rejects(resumed.file(r,0));
      await assert.rejects(resumed.poll(a.id,a.device));
      output({received:true,subaddress:true,filter:true,draft:true,attachment:true,archive:true,noDuplicates:true,lock:true,isolated:true,blocked:true,paused:true});
    }
  }
}
main().then(()=>process.exit(0)).catch(e=>{
  output({error:e.name,frames:String(e.stack).split("\n").filter(l=>l.includes("mail.cjs:")).map(l=>l.match(/mail.cjs:\d+:\d+/)?.[0]).slice(0,8)});
  process.exit(1);
});
