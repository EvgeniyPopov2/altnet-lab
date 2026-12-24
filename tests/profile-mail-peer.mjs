// Изолированный процесс на каждой ВМ. Ключи и пароли не выходят из процесса.
// На другой стороне stdin/stdout — адаптер локальной очереди, ClamAV и сетевых служб.
import {createInterface} from "node:readline";
import {strict as assert} from "node:assert";
import {accountService as account} from "../ui/altnet-ui/src/core/identity/accountService";
import {encodePack,inspectPack,unpack} from "../ui/altnet-ui/src/core/identity/artPack";
import {execFileSync} from "node:child_process";
import {cut} from "../ui/altnet-ui/src/core/identity/storyClip";
import {storySource,storyCut,transcribe} from "../ui/altnet-ui/src/core/security/cdr";
import {fileTransfer,peerTag} from "../ui/altnet-ui/src/core/identity/fileTransfer";
import {card,history} from "../ui/altnet-ui/src/core/identity/accountRoster";
import {unwrapParcel} from "../ui/altnet-ui/src/core/mail/routeDelivery";
import {makeRoster} from "../ui/altnet-ui/src/core/identity/nameVote";
import {registeredOwner,registryProgress} from "../ui/altnet-ui/src/core/mail/nameRegistry";
import {blankSlide} from "../ui/altnet-ui/src/core/identity/storySeries";
import {prepareSeries,post,exchange,startDialogs,publishStory,readStory,respondToStory} from "../ui/altnet-ui/src/core/identity/dialogSync";
import {channel,timeline,momentKey} from "../ui/altnet-ui/src/core/identity/dialog";
import {openMail} from "../ui/altnet-ui/src/core/mail/mailbox";
import {address} from "../ui/altnet-ui/src/core/mail/letter";
const input=createInterface({input:process.stdin,terminal:false})[Symbol.asyncIterator]();
const receive=async()=>JSON.parse((await input.next()).value);
const output=msg=>process.stdout.write(JSON.stringify(msg)+"\n");
async function main(){
  const {profile,n,discover,chain,delivery,registry}=await receive();
  const storage=new Map();
  let sealed;
  const localStorage={getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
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
  const name=registry?["evgeniy","one","two","evgeniy","five"][n]:(chain?["north","keeper","transit","evgeniy","backup"]:["north","keeper","evgeniy"])[n];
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
  const neighbors=delivery?[[1,4],[0,2],[1,3,4],[2],[0,2]][n]:[n-1,n+1].filter(i=>i>=0&&i<people.length);
  for(const [k,p] of people.entries()){
    if(k===n||!p)continue;
    await account.trustContact(profile,!chain&&!discover&&n===0&&k===1?p.collision:p.card,p.id);
    if(chain||k===1||n===1)await account.setReputation(profile,"person",p.id,"trusted");
  }
  const ctrl=new AbortController();
  const open=()=>openMail(profile,me.id,me.deviceId,ctrl.signal,()=>{});
  const recipient="plans+evgeniy@mail.alt";
  if(chain&&!registry){
    assert.equal(people.length,delivery?5:4);
    for(const [i,p] of people.entries())assert.equal(!!p,n===i||neighbors.includes(i));
    const contacts=account.getSnapshot().profiles[profile].contacts;
    assert.equal(contacts.length,neighbors.length);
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
  if(registry){
    const members=people.slice(0,4).map(p=>api.registry.candidates().find(c=>c.id===p.id));
    const {domain}=await makeRoster(profile,members);
    await assert.rejects(api.registry.connect(members,"x"));
    await api.registry.connect(members,domain);
    await assert.rejects(api.registry.connect(members,domain));
  }else if(chain){
    assert.equal(api.snapshot().settings.chainSearch,false);
    await api.configure({...api.snapshot().settings,acceptSearch:n===3,relaySearch:n===1||n===2,chainSearch:n!==0,
      chainMail:!!delivery&&(n===0||n===3),forwardMail:!!delivery&&[1,2,4].includes(n)});
    if(n===0)assert.throws(()=>api.lookup(recipient));
  }else if(discover){
    assert.ok(!api.snapshot().settings.acceptSearch&&!api.snapshot().settings.relaySearch);
    await api.configure({...api.snapshot().settings,acceptSearch:n===2,relaySearch:n===1});
  }
  const secret="Спрятанное письмо";
  const body="Письмо с проверкой\nзащищённого вложения.";
  const content="Проверка номер 042\n".repeat(delivery?9600:1);
  const enclosures=[content,"Второй файл\n","Часть 3\n".repeat(513),"Fourth attachment\n"];
  let retryFailed=false,restored;
  const resumed=new Promise(resolve=>{restored=resolve;});
  globalThis.labRecords={linuxSites:true,batch:async(bucket,[{key,value}])=>{
    const scan=bucket==="document-cdr";
    const bytes=scan?value:value.bytes;
    if(!scan){
      assert.equal(value.profile,profile);
      if(bytes)for(const token of [secret,body,content.slice(0,18),"Только автору","На связи","evgeniy","fixture-private","OpusHead","GIF89a"])assert.ok(!Buffer.from(bytes).includes(token));
    }
    output({rpc:true,scan,key,fields:scan?{}:{...value,bytes:undefined},data:bytes?Buffer.from(bytes).toString("base64"):""});
    const reply=await receive();
    if(reply.failed){
      if(key==="list")retryFailed=true;
      throw Error("Недоступно");
    }
    if(retryFailed&&key==="list")setTimeout(restored,20);
    const result=Uint8Array.from(Buffer.from(reply.data,"base64"));
    return [result.buffer];
  }};
  function privateArchive(){
    const records=[...storage].filter(([key])=>key.startsWith("altnet.profile-mail.v1."));
    assert.equal(records.length,1);
    for(const word of [secret,body,content,"evgeniy",me.id,people[2]?.id].filter(Boolean))assert.ok(!JSON.stringify(records).includes(word));
  }
  output({ready:true});
  async function dialog(action,index){
    const p=people[index],to={contact:p.id,device:p.device};
    const lines=async()=>channel((await account.deviceSpace(profile)).messages,me.deviceId,to);
    const poll=()=>exchange(profile,me.deviceId,to,ctrl.signal,()=>1,new Set());
    if(action==="queue"){
      const blocked=new AbortController();
      blocked.abort();
      await post(profile,to,{kind:"text",text:secret,target:""});
      await publishStory(profile,to,"В Эфире",secret);
      await assert.rejects(exchange(profile,me.deviceId,to,blocked.signal,()=>1,new Set()));
      assert.equal((await lines()).length,1);
      const first=(await lines())[0];
      assert.ok(first.sent&&!first.ack);
      assert.ok(!JSON.stringify([...storage]).includes(secret));
      account.lock();
      await assert.rejects(poll());
      await account.unlock(password);
      assert.deepEqual((await lines())[0],first);
      return {offline:true,locked:true,queueRestored:true};
    }
    if(action==="retryDM"){
      assert.equal(n,0);assert.equal(profile,"fast");
      globalThis.document={hidden:false};
      Object.assign(window,{setTimeout,clearTimeout});
      const stop=startDialogs(profile,me.deviceId,()=>1);
      try{
        await Promise.race([resumed,new Promise((_,reject)=>setTimeout(()=>reject(Error("retry")),60000))]);
      }finally{stop();}
      assert.ok(retryFailed);
      return {retried:true};
    }
    await poll();
    const rows=timeline(await lines());
    assert.equal(rows.length,1);
    const [row]=rows;
    assert.equal(row.body,secret);
    assert.ok(!JSON.stringify([...storage]).includes(secret));
    if(action==="publish"){
      assert.ok(row.sent&&!row.ack&&!row.seen);
      return {pending:true};
    }
    if(action==="acceptDM"){
      assert.ok(!row.sent&&!row.seen);
      assert.equal((await account.deviceSpace(profile)).moments[momentKey(to,false)].story,secret);
      account.lock();await account.unlock(password);
      await poll();
      assert.equal((await lines()).length,1);
      return {stored:true,replayedOnce:true,story:true};
    }
    if(action==="confirmDM"){
      assert.ok(row.sent&&row.ack&&!row.seen);
      return {delivered:true,unread:true};
    }
    if(action==="markDM"){
      assert.ok(!row.sent&&!row.seen);
      await post(profile,to,{kind:"seen",text:"",target:row.event.id});
      await post(profile,to,{kind:"react",text:"🔥",target:row.event.id});
      await poll();
      return {marked:true};
    }
    assert.equal(action,"readDM");
    assert.ok(row.sent&&row.ack&&row.seen&&row.theirs==="🔥");
    assert.equal(await account.exportCard(other),untouched);
    return {read:true,reacted:true,isolated:true};
  }
  let prepared,archived,firstAsset;
  for(;;){
    const {action,expected,index,samples,series,attachments}=await receive();
    if(action.startsWith("feed")){
      const peer=people[index],to={contact:peer.id,device:peer.device};
      const sync=()=>exchange(profile,me.deviceId,to,ctrl.signal,()=>1,new Set());
      const key=momentKey(to,n===1);
      const note=i=>"Только автору "+i;
      const cover={title:"Кино",theme:3,icon:4};
      const decode=buf=>{
        // Headless analogue of Web Audio. Input has already passed the installed scanner.
        const raw=execFileSync("/usr/bin/ffmpeg",["-nostdin","-v","error","-f","ogg","-i","pipe:0","-ar","24000","-ac","1","-f","s16le","pipe:1"],
          {input:Buffer.from(buf),timeout:20000,maxBuffer:4*1024*1024});
        return new Int16Array(raw.buffer,raw.byteOffset,raw.byteLength/2);
      };
      let audio;
      const verifySong=async file=>{
        assert.equal(file.type,"audio/ogg");
        const pcm=decode(await file.arrayBuffer());
        assert(Math.abs(pcm.length-72000)<100);
        const hz=[];
        for(let i=6000;i<=54000;i+=12000){
          let crossings=0;
          for(let j=i;j<i+12000;j++)if(pcm[j]<=0&&pcm[j+1]>0)crossings++;
          assert(Math.abs(crossings*2-660)<10);
          hz.push(crossings*2);
        }
        audio={samplesAt24kHz:pcm.length,hz};
      };
      if(action==="feedPublish"){
        assert.equal(n,1);
        if(series&&samples){
          const sample=(k,type)=>new File([Buffer.from(samples[k],"base64")],"fixture-private",{type});
          const slides=[{...blankSlide(),text:secret,sticker:"bitty-1",asset:sample("png","image/png")},
            {...blankSlide(),theme:2,text:"Второй кадр",seconds:3}];
          if(profile==="fast")slides[1].asset=sample("circle","video/webm");
          else await assert.rejects(prepareSeries(profile,{slides:[{...slides[1],asset:new File(["x"],"x",{type:"video/webm"})}],melody:0,volume:50},ctrl.signal));
          const pcm=decode(await storySource(sample("music","audio/mpeg")));
          assert(pcm.length>=69*24000);
          const chosen=await storyCut(new Blob([cut(pcm,{from:650,to:680,fade:2}).buffer]));
          await verifySong(chosen);
          prepared=await prepareSeries(profile,{slides,track:chosen,melody:0,volume:35},ctrl.signal);
          archived=(await account.storyArchive(profile,{op:"add",draft:prepared,status:"Встреча"})).items[0].id;
          const music=(await account.storyArchive(profile,{op:"add",draft:{slides:[{...blankSlide(),text:"Аудио"}],melody:0,volume:35,track:prepared.track},status:"Аудио"},true)).items[0];
          await account.storyArchive(profile,{op:"pin",id:music.id,pinned:true},true);
          const song=await account.storyArchive(profile,{op:"read",id:music.id},true);
          assert(song.items[0].pinned&&song.items.length===1&&song.opened.track.size===prepared.track.size);
          await account.storyArchive(profile,{op:"pin",id:archived,pinned:true});
          assert(!JSON.stringify([...storage]).includes("Второй кадр"));
        }
        await publishStory(profile,to,"Встреча",secret,undefined,ctrl.signal,{react:index===0,reply:true},undefined,prepared,!!series,series?cover:undefined);
        await sync();
      }else if(action==="feedOffline"){
        assert.equal(n,2);
        const snapshot=await account.deviceSpace(profile),m=snapshot.moments[key];
        assert(snapshot.offlineStories[key].ready&&m.pinned);
        const read=a=>readStory(profile,to,a,false,ctrl.signal);
        assert.equal((await read(m.series.slides[0].asset)).type,"image/png");
        assert.deepEqual(m.cover,cover);await verifySong(await read(m.series.track));
        if(profile==="fast")assert.equal((await read(m.series.slides[1].asset)).type,"video/webm");
      }else if(action==="feedAnswer"){
        if(series)await account.deviceSpace(profile,s=>{s.cacheStories=true;});
        await sync();
        const state=await account.deviceSpace(profile),m=state.moments[key];
        assert.deepEqual(Object.keys(state.moments),[key]);
        assert.equal(m.story,secret);
        assert.equal(m.access.react,n===0);
        if(series){
          const {slides,track,volume}=m.series;
          assert.equal(slides.length,2);
          assert.equal(slides[0].sticker,"bitty-1");assert.equal(slides[1].text,"Второй кадр");assert.equal(volume,35);
          firstAsset=slides[0].asset;
          assert(m.pinned&&state.offlineStories[key]?.ready);
          if(n===0){
            const read=a=>readStory(profile,to,a,false,ctrl.signal);
            assert.equal((await read(firstAsset)).type,"image/png");
            assert.deepEqual(m.cover,cover);await verifySong(await read(track));
            if(profile==="fast")assert.equal((await read(slides[1].asset)).type,"video/webm");
            else assert.equal(slides[1].asset,undefined);
          }
          assert.deepEqual((await account.storyArchive(profile)).items,[]);
        }
        if(n===0)await respondToStory(profile,to,m.access.token,{reaction:"🔥"});
        else await assert.rejects(respondToStory(profile,to,m.access.token,{reaction:"🔥"}));
        await respondToStory(profile,to,m.access.token,{reply:note(n)});
        await sync();
      }else if(action==="feedCollect"){
        await sync();
        const state=await account.deviceSpace(profile);
        assert.equal(Object.keys(state.moments).length,2);
        assert.equal(new Set(Object.values(state.moments).map(m=>m.access.token)).size,2);
        if(series)assert.equal(new Set(Object.values(state.moments).map(x=>x.series.track.id)).size,2);
        assert.deepEqual(state.responses[key].replies,[note(index)]);
        assert.equal(state.responses[key].reaction,index===0?"🔥":"");
      }else if(action==="feedRemove"){
        assert.equal(index,0);
        const issued=(await account.deviceSpace(profile)).moments[key].issued;
        await publishStory(profile,to,"","",undefined,ctrl.signal,undefined,issued);
        await sync();
        const state=await account.deviceSpace(profile);
        assert.equal(state.responses[key],undefined);
        assert.deepEqual(Object.values(state.responses).map(f=>f.replies),[[note(2)]]);
        if(series){
          const local=(await account.storyArchive(profile,{op:"read",id:archived})).opened;
          assert.deepEqual(Buffer.from(await local.track.arrayBuffer()),Buffer.from(await prepared.track.arrayBuffer()));
          assert.deepEqual(Buffer.from(await local.slides[0].asset.arrayBuffer()),Buffer.from(await prepared.slides[0].asset.arrayBuffer()));
          assert.equal(local.slides[1].text,"Второй кадр");
        }
      }else{
        assert.equal(action,"feedConfirm");
        await sync();
        const state=await account.deviceSpace(profile);
        assert.equal(state.moments[key].story,n===0?"":secret);
        if(series&&n===0){
          assert.equal(state.offlineStories[key],undefined);
          await assert.rejects(readStory(profile,to,firstAsset,false,ctrl.signal));
        }
        if(n===0)assert.equal(state.responses[key],undefined);
        else assert.deepEqual(state.responses[key].replies,[note(n)]);
        assert(!JSON.stringify(state).includes(note(2-n)));
      }
      assert.equal(await account.exportCard(other),untouched);
      assert(!JSON.stringify([...storage]).includes("Только автору"));
      output({checked:true,isolated:true,...(series?{series:true}:{}),...(audio?{audio}:{}),...(series&&action==="feedRemove"?{archive:true}:{})});
      continue;
    }
    if(action==="checkStory"||action==="checkPrivate"){
      const peer=people[index],to={contact:peer.id,device:peer.device};
      const sync=()=>exchange(profile,me.deviceId,to,ctrl.signal,()=>1,new Set());
      await sync();
      const state=await account.deviceSpace(profile);
      if(action==="checkStory"){
        const k=momentKey(to,true),f=state.responses[k];
        assert.equal(f.token,state.moments[k].access.token);
        assert.equal(f.reaction,"🔥");assert.deepEqual(f.replies,["На связи"]);
        assert(!Object.keys(state.responses).some(id=>id!==k&&state.responses[id].token===f.token));
        await publishStory(profile,to,"Видно","",undefined,ctrl.signal,{react:false,reply:false});
        await sync();
        assert.equal((await account.deviceSpace(profile)).responses[k],undefined);
        output({feedback:true,rotated:true});
      }else{
        const k=momentKey(to,false),m=state.moments[k];
        assert.equal(m.status,"Видно");
        assert.equal(state.responses[k],undefined);
        await assert.rejects(respondToStory(profile,to,m.access.token,{reply:"Нет"}));
        await assert.rejects(respondToStory(profile,to,m.access.token,{reaction:"❤️"}));
        output({restricted:true});
      }
      continue;
    }
    if(action==="sendMedia"||action==="playMedia"){
      const peer=people[index];
      const files=fileTransfer(profile,peer.id,peer.device,ctrl.signal);
      const kinds=profile==="fast"?["voice","circle","gif","animated"]:["voice","gif","animated"];
      const ok={},to={contact:peer.id,device:peer.device};
      const share=fileTransfer(profile,peer.id,peer.device,ctrl.signal,"dm-pack");
      const video=profile==="fast"&&(samples?n:index)===0;
      const sync=()=>exchange(profile,me.deviceId,to,ctrl.signal,()=>1,new Set());
      const guard=()=>ctrl.signal.throwIfAborted();
      if(samples){
        assert.equal(action,"sendMedia");
        if(profile==="anon")await assert.rejects(files.send(new File(["x"],"x"),()=>{},"",undefined,false,"circle"));
        for(const kind of kinds){
          const sample=new File([Buffer.from(samples[kind],"base64")],"local-source");
          const id=await files.send(sample,()=>{},"",undefined,false,kind);
          const sent=(await files.list("outbox")).filter(x=>x.kind===kind&&x.id===id);
          assert.equal(sent.length,1);
          if(kind==="voice"){
            assert.equal((await files.receive(sent[0],()=>{})).type,"audio/ogg");
            ok.sentPlayback=true;
          }
          ok[kind]=true;
        }
        const png=new File([Buffer.from(samples.png,"base64")],"fixture-private.png",{type:"image/png"});
        if(profile==="anon")await assert.rejects(publishStory(profile,to,"","",new File(["x"],"x",{type:"video/webm"})));
        const story=video?new File([Buffer.from(samples.circle,"base64")],"fixture-private.webm",{type:"video/webm"}):png;
        await publishStory(profile,to,"Сигнал",secret,story);
        await sync();
        const art=n===0?new File([Buffer.from(samples.gif,"base64")],"art.gif",{type:"image/gif"}):png;
        const pack=await encodePack("Созвездие",n===0?"animated":"png",[{name:"Маяк",file:art}],guard);
        try{await share.postPack(pack);}finally{pack.fill(0);}
        ok.published=true;
      }else{
        assert.equal(action,"playMedia");
        const rows=await files.list("list",true);
        for(const kind of kinds){
          const matches=rows.filter(x=>x.kind===kind);
          assert.equal(matches.length,1);
          const file=await files.receive(matches[0],()=>{});
          const bytes=Buffer.from(await file.arrayBuffer());
          assert.ok(!bytes.includes("fixture-private")&&bytes.length>100);
          if(kind==="voice"){
            assert.equal(file.type,"audio/ogg");
            const words=await transcribe(file);
            assert.ok(words.includes("добрый день")&&words.includes("два три"));
            ok.speech=true;
          }else if(kind==="circle")assert.equal(file.type,"video/webm");
          else assert.equal(file.type,"image/gif");
          ok[kind]=true;
        }
        assert.equal(rows.length,kinds.length);
        assert.equal((await files.list("inbox")).filter(x=>kinds.includes(x.kind)).length,kinds.length);
        await sync();
        const story=(await account.deviceSpace(profile)).moments[momentKey(to,false)];
        assert.ok(story.story===secret&&story.status==="Сигнал"&&story.asset.kind===(video?"circle":"png"));
        const content=await readStory(profile,to,story.asset,false,ctrl.signal);
        assert.equal(content.type,video?"video/webm":"image/png");
        ok[video?"videoStory":"photoStory"]=true;
        const offers=await share.list("list",true);
        assert.equal(offers.length,1);
        const payload=await share.routeBytes(offers[0],guard);
        const pack=unpack(payload);
        payload.fill(0);
        const verified=await inspectPack(pack,guard,()=>{});
        assert.equal(pack.title,"Созвездие");
        assert.equal(index===0?verified.animations.length:verified.stamps.length,1);
        ok[index===0?"animatedPack":"staticPack"]=true;
        await respondToStory(profile,to,story.access.token,{reaction:"🔥"});
        await respondToStory(profile,to,story.access.token,{reply:"На связи"});
        await sync();
        ok.sentResponse=true;
      }
      assert.equal(await account.exportCard(other),untouched);
      output({...ok,isolated:true});
      continue;
    }
    if(["retryDM","queue","publish","acceptDM","confirmDM","markDM","readDM"].includes(action)){
      output(await dialog(action,index));
      continue;
    }
    if(registry&&action!=="stop"){
      const name="evgeniy",address=name+"@mail.alt";
      const r=()=>api.snapshot().registry;
      const owner=()=>registeredOwner(r(),name);
      const status=()=>registryProgress(r(),me.id);
      if(action==="claim"){
        assert.throws(()=>api.lookup(address));
        await api.registry.request(name,true);
        assert.equal(status().ready,1);
        assert.equal(status().bound,0);
        assert.ok(!owner());
        await assert.rejects(account.setMailName(profile,name));
      }else if(action==="query"){
        assert.throws(()=>api.lookup(address));
        await api.registry.request(name,false);
      }else if(action==="pollName"){
        const p=people[index];
        assert.equal(await api.registry.refresh(p),0);
        if(expected==="one")assert.equal(status().ready,2);
        if(expected==="pending")assert.equal(status().bound,1);
        if(expected==="two")assert.equal(status().bound,2);
        if(["one","pending","two"].includes(expected))assert.ok(!owner());
      }else if(action==="outage"){
        await assert.rejects(api.registry.refresh(people[3]));
        assert.equal(status().ready,1);
        assert.equal(status().bound,0);
      }else if(action==="isolated"){
        assert.equal(status().ready,1);
        assert.equal(status().bound,0);
        assert.ok(!owner());
        assert.throws(()=>api.lookup(address));
      }else if(action==="checkName"){
        assert.equal(owner(),people[0].id);
        if(n===0){
          assert.equal(status().bound,3);
          await assert.rejects(api.registry.request("bulk",true));
          await assert.rejects(account.setMailName(profile,"bulk"));
          await account.setMailName(profile,name);
        }else{
          await assert.rejects(api.registry.request(name,true));
          await assert.rejects(account.setMailName(profile,name));
          assert.equal(api.lookup(address).id,people[0].id);
          await assert.rejects(api.pinAddress(address,people[3].id));
          await api.pinAddress(address,people[0].id);
        }
      }else if(action==="deny"){
        assert.equal(n,4);
        await api.registry.request("bulk",true);
        assert.equal(status().ready,0);
      }else if(action==="denied"){
        assert.equal(n,4);
        assert.equal(status().ready,0);
        assert.equal(status().bound,0);
        assert.ok(!registeredOwner(r(),"bulk"));
      }else if(action==="allowName"){
        assert.ok([1,2,3].includes(n));
        await api.registry.admit(people[4].id,true);
        assert.ok(r().admit.includes(people[4].id));
      }else if(action==="ordinary"){
        assert.equal(n,4);
        assert.equal(registeredOwner(r(),"bulk"),me.id);
        assert.equal(status().bound,3);
        await account.setMailName(profile,"bulk");
        await assert.rejects(api.registry.request("another",true));
        await assert.rejects(account.setMailName(profile,"another"));
      }else assert.fail("unknown registry step");
      privateArchive();
      const domain=r().domain;
      account.lock();
      assert.throws(()=>api.lookup(address));
      await account.unlock(password);
      api=await open();
      assert.equal(r().domain,domain);
      if(action==="ordinary")assert.equal(registeredOwner(r(),"bulk"),me.id);
      if(action==="checkName"){
        assert.equal(owner(),people[0].id);
        if(n!==0)assert.ok(api.lookup(address).pinned);
      }
      assert.equal(await account.exportCard(other),untouched);
      assert.equal(account.getSnapshot().profiles[other].contacts.length,0);
      output({[action]:true,isolatedProfile:true,restored:true});
      continue;
    }
    if(chain&&action!=="stop"){
      const reopen=async()=>{
        privateArchive();
        account.lock();
        await account.unlock(password);
        api=await open();
      };
      if(delivery&&["sendRoute","reroute","relayData","receiveRoute","relayAck","confirmRoute"].includes(action)){
        const jobs=()=>api.snapshot().routes;
        const poll=async i=>api.poll(people[i].id,people[i].device);
        if(action==="sendRoute"){
          const b=api.lookup(recipient);
          const target=account.getSnapshot().profiles[profile].contacts.find(p=>p.id===b.id);
          assert.equal(target.devices.length,1);
          const result=await api.send({address:recipient,boundId:b.id,device:target.devices[0].id,subject:secret,text:body},
            [new File([content],"private-path.txt",{type:"text/plain"})]);
          assert.ok(result.archived&&result.routed&&!result.helpers);
          await reopen();
          assert.equal(jobs()[0].id,result.id);
          assert.deepEqual(jobs()[0].attempts.map(c=>c.peer.id),[people[1].id]);
          assert.ok(!jobs()[0].confirmed);
        }else if(action==="reroute"){
          assert.deepEqual(await poll(1),{added:0,direct:false,failed:0});
          await reopen();
          assert.equal(jobs().length,1);
          const job=jobs()[0];
          assert.equal(job.id,api.snapshot().rows[0].id);
          assert.deepEqual(job.attempts.map(c=>c.peer.id),[people[1].id,people[4].id]);
          assert.ok(!job.confirmed);
          const letters=[];
          for(const c of job.attempts){
            const link=fileTransfer(profile,c.peer.id,c.peer.device,ctrl.signal,"mail-route");
            const offer=(await link.list("outbox")).find(o=>o.id===c.outer);
            letters.push(await link.routeBytes(offer,()=>{}));
          }
          assert.deepEqual(letters[0],letters[1]);
        }else if(action==="relayData"||action==="relayAck"){
          assert.deepEqual(await poll(index),{added:0,direct:true,failed:0});
          await reopen();
          const [job]=jobs();
          assert.equal(jobs().length,1);
          assert.equal(api.snapshot().rows.length,0);
          assert.equal(job.attempts.length,1);
          assert.ok(job.back&&!job.to&&!job.confirmed);
          if(action==="relayData"){
            const c=job.attempts[0];
            assert.equal(c.peer.id,people[n===2?3:2].id);
            const link=fileTransfer(profile,c.peer.id,c.peer.device,ctrl.signal,"mail-route");
            const offer=(await link.list("outbox")).find(o=>o.id===c.outer);
            const data=await link.routeBytes(offer,()=>{});
            const inner=unwrapParcel(data);
            assert.equal(inner.id,job.id);
            for(const word of [secret,body,content.slice(0,18),"Только автору","На связи","evgeniy","fixture-private","OpusHead","GIF89a"])assert.ok(!Buffer.from(data).includes(word));
            const prev=people[index];
            await assert.rejects(account.fileContact(profile,prev.id,prev.device).box.inspect(inner.id,inner.header,false));
          }else assert.ok(job.returned&&job.returned.peer.id===job.back.id);
        }else if(action==="receiveRoute"){
          await api.configure({...api.snapshot().settings,boxes:["plans"]});
          assert.deepEqual(await poll(2),{added:1,direct:true,failed:0});
          await reopen();
          const [row]=api.snapshot().rows;
          assert.ok(!row.read&&!row.sent&&row.subject===secret&&row.text===body&&row.via.to==="plans");
          assert.equal(row.issuer,api.snapshot().searches[0].question.requester.id);
          assert.equal((await poll(2)).added,0);
          assert.equal(api.snapshot().rows.length,1);
          const doc=await api.file(row,0);
          assert.equal(doc.name,"altnet-1.txt");
          assert.equal((await doc.text()).trim(),content.trim());
        }else{
          assert.ok(!jobs()[0].confirmed);
          assert.deepEqual(await poll(4),{added:0,direct:true,failed:0});
          await reopen();
          assert.ok(jobs()[0].confirmed&&jobs()[0].attempts.length===2&&api.snapshot().rows[0].delivered);
          assert.equal(api.snapshot().rows.length,1);
        }
        privateArchive();
        assert.equal(await account.exportCard(other),untouched);
        assert.equal(account.getSnapshot().profiles[other].contacts.length,0);
        output({[action]:true,isolated:true,archive:true});
      }else if(action==="ask"){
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
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,neighbors.length);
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
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,neighbors.length);
        const peer=await api.discovery.approve(row.question.nonce,expected);
        assert.equal(peer.id,expected);
        await assert.rejects(api.discovery.approve(row.question.nonce,expected));
        await reopen();
        assert.equal(account.getSnapshot().profiles[profile].contacts.length,neighbors.length+1);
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
        (attachments?enclosures:[content]).map(text=>new File([text],"private-path.txt",{type:"text/plain"})));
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
      assert.equal(r.files.length,attachments?enclosures.length:1);
      await assert.rejects(resumed.file(r,r.files.length));
      // Одинаковые исходные имена, другой порядок, затем повторное открытие.
      for(const index of attachments?[3,0,2,1,3]:[0]){
        const file=await resumed.file(r,index);
        assert.equal((await file.text()).trim(),enclosures[index].trim());
        assert.equal(file.name,"altnet-"+(index+1)+".txt");
      }
      assert.deepEqual(await fileTransfer(profile,a.id,a.device,ctrl.signal).list("inbox"),[]);
      const suspended=await openMail(profile,me.id,me.deviceId,ctrl.signal,()=>{},()=>0);
      await assert.rejects(suspended.poll(a.id,a.device));
      await account.setReputation(profile,"person",a.id,"blocked");
      await assert.rejects(resumed.file(r,0));
      await assert.rejects(resumed.poll(a.id,a.device));
      output({received:true,subaddress:true,filter:true,draft:true,attachment:true,...(attachments?{fourAttachments:true}:{}),archive:true,noDuplicates:true,lock:true,isolated:true,blocked:true,paused:true});
    }
  }
}
main().then(()=>process.exit(0)).catch(e=>{
  output({error:e.name,frames:String(e.stack).split("\n").filter(l=>l.includes("mail.cjs:")).map(l=>l.match(/mail.cjs:\d+:\d+/)?.[0]).slice(0,8)});
  process.exit(1);
});
