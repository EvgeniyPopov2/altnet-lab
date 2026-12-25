import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source=await readFile(new URL("../browser/tor-browser/native/WorkspaceRecords.sys.mjs",import.meta.url),"utf8");
const root="resource://altnet-workspace/index.html";
const key="a".repeat(32);
const start={op:"start",key,value:{container:"mp4",size:3,budget:100,ceiling:720,profile:"fast"}};

function host(){
  const replies=[],commands=[],sent=[],chunks=[];
  let tick,killed=0;
  const win={gBrowser:{getTabForBrowser:()=>true}};
  function surface(spec){
    const bc={currentWindowGlobal:{innerWindowId:23,documentURI:{spec},
      documentPrincipal:{isSystemPrincipal:false,originNoSuffix:"resource://altnet-workspace"}}};
    bc.top=bc;
    return {browsingContext:bc,isConnected:true,parentElement:{hidden:false},ownerDocument:{defaultView:win},
      messageManager:{sendAsyncMessage:(_,reply)=>replies.push(reply)}};
  }
  const panel=surface(root+"#section/profile"), viewer=surface(root+"#altnet-view?test");
  const proc={stdout:{read:async()=>chunks.shift()??new Uint8Array()},stdin:{write:async data=>sent.push(data),close:async()=>{}},wait:async()=>({exitCode:0}),
    kill:async()=>{killed++;}};
  const ctx=vm.createContext({createVoiceSession:()=>({}),setTimeout:fn=>{tick=fn;return 1;},
    clearTimeout:()=>{tick=null;},panel,win,profile:"fast",panic:"0",ArrayBuffer,TextDecoder,
    ChromeUtils:{importESModule:()=>({Subprocess:{call:async opts=>{commands.push(opts);return proc;}}})},
    Services:{focus:{activeWindow:win},appinfo:{OS:"Linux"},dirsvc:{get:()=>({path:"/app"})}},
    Ci:{nsIFile:{}},PathUtils:{join:(...parts)=>parts.join("/")}});
  const run=code=>vm.runInContext(code,ctx);
  run(source.replace(/^import .+;$/gm,"").replace(/^export /gm,""));
  run("selectedProfile=()=>profile; localOperation=()=>panic; owners.set(win,panel); panels.add(panel); air={owner:true,profile,panel,inner:23};");
  function reply(value){
    const binary=value instanceof Uint8Array;
    const bytes=binary?value:new TextEncoder().encode(JSON.stringify(value));
    const header=new Uint8Array(5);
    header[0]=Number(binary);
    new DataView(header.buffer).setUint32(1,bytes.length);
    // A read can end in the middle of the length or payload.
    chunks.push(header.slice(0,2),new Uint8Array([...header.slice(2),bytes[0]]),bytes.slice(1));
  }
  async function send(change=start,target=panel,data={}){
    ctx.msg={target,data:{inner:23,id:1,bucket:"movie-encoder",gesture:true,changes:[change],...data}};
    await run("listenRecords(msg)");
    return replies.pop();
  }
  async function open(){
    reply({ready:true});
    assert.equal((await send()).value[0].ready,true);
  }
  return {ctx,viewer,panel,commands,sent,chunks,send,reply,run,open,watch:()=>tick(),kills:()=>killed};
}


test("четыре запроса оглавления допустимы только в одном сеансе для разных владельцев",async()=>{
  const h=host();
  h.run('securityPanels.add(panel);air.owner="a".repeat(64);hasAccountRecord=()=>true;readPolicy=()=>({panic:false})');
  const pending=[];
  h.ctx.wait=()=>new Promise(resolve=>pending.push(resolve));
  h.run("fastReplica=()=>wait()");
  const start=(n,key="index",issuer=n)=>h.send({op:"attachment",key,
    value:{profile:"fast",device:String(n).repeat(64),issuer:String(issuer).repeat(64)}},h.panel,{bucket:"contact-attachments"});
  async function finish(tasks){
    assert.equal(pending.length,tasks.length);
    for(const release of pending.splice(0))release({});
    for(const reply of await Promise.all(tasks))assert.equal(reply.ok,false);
    assert.equal(h.run("attachmentRequests.size"),0);
  }
  const queries=[start(1),start(2),start(3)];
  assert.equal(pending.length,3);
  assert.equal((await start(1)).ok,false);
  assert.equal((await start(4,"index",1)).ok,false);
  assert.equal((await start(4,"primeIndex")).ok,false);
  assert.equal((await start(4,"list")).ok,false);
  h.run("air.active=true");
  assert.equal((await start(4)).ok,false);
  h.run("air.active=false");
  queries.push(start(4));
  assert.equal(pending.length,4);
  assert.equal((await start(5)).ok,false);
  await finish(queries);
  const mixed=[start(1,"list"),start(2),start(3)];
  assert.equal((await start(4)).ok,false);
  await finish(mixed);
  const old=[start(1),start(2),start(3)];
  h.run("air={...air}");
  assert.equal((await start(4)).ok,false);
  await finish(old);
  // Один ответ на каждый билет, прежние проверки области действия и длины.
  h.ctx.setTimeout=fn=>queueMicrotask(fn);
  h.ctx.ChromeUtils.base64URLDecode=()=>new Uint8Array([91,93]).buffer;
  h.run(`fastReplica=async(_session,_op,q)=>q.ticket?{chunk:"W10",more:false}:{ticket:q.device.slice(0,32)}`);
  const result=await Promise.all([start(1),start(2),start(3),start(4)]);
  assert.ok(result.every(x=>x.ok&&x.value[0].byteLength===2));
  assert.equal(h.run("attachmentRequests.size"),0);
});

test("documents require an unlocked owner and a fixed input type, with no arbitrary paths",async()=>{
  const h=host(),bucket="document-cdr",change={op:"sanitize",key:"docx",value:new ArrayBuffer(4)};
  const call=(item=change,target=h.panel)=>h.send(item,target,{bucket});
  assert.equal((await call()).ok,false);
  h.run("securityPanels.add(panel);hasAccountRecord=()=>true;readPolicy=()=>({panic:false})");
  assert.equal((await call(change,h.viewer)).ok,false);
  assert.equal((await call({...change,key:"../docx"})).ok,false);
  assert.equal((await call({...change,value:new ArrayBuffer(10*1024*1024+1)})).ok,false);
  h.ctx.panic="1";
  assert.equal((await call()).ok,false);
  h.ctx.panic="0";
  h.run("hasAccountRecord=()=>false");
  assert.equal((await call()).ok,false);
  h.run("hasAccountRecord=()=>true;air=null");
  assert.equal(h.commands.length,0);
  h.chunks.push(new Uint8Array([37,80,68,70]));
  const approved=await call();
  assert.equal(approved.ok,true);
  assert.deepEqual([...new Uint8Array(approved.value[0])],[37,80,68,70]);
  assert.deepEqual([...h.commands[0].arguments],["-IB","/app/altnet-linux/document_cdr.py","docx"]);
  assert.equal(h.sent[0],change.value);
});

test("a protected anonymous vault must be unlocked even when the ordinary panel is open",async()=>{
  const h=host(),change={op:"sanitize",key:"txt",value:new ArrayBuffer(2)};
  const send=()=>h.send(change,h.panel,{bucket:"document-cdr"});
  h.ctx.profile="anon";
  h.run("securityPanels.add(panel);hasAccountRecord=()=>true;readPolicy=()=>({panic:false});localDatabase=()=>({});protectedRows=()=>true");
  assert.equal((await send()).ok,false);
  assert.equal(h.commands.length,0);
  h.run("protectedRows=()=>false");
  h.chunks.push(new Uint8Array([79,75]));
  assert.equal((await send()).ok,true);
  assert.equal(h.commands.length,1);
});

test("profile lock while scanning discards even a completed output",async()=>{
  const h=host(),change={op:"sanitize",key:"zip",value:new ArrayBuffer(2)};
  h.run("securityPanels.add(panel);hasAccountRecord=()=>true;readPolicy=()=>({panic:false})");
  h.chunks.push(new Uint8Array([80,75,3,4]));
  const send=()=>h.send(change,h.panel,{bucket:"document-cdr"});
  const pending=send();
  h.run("++documentEpoch");
  assert.equal((await pending).ok,false);
  assert.ok(h.kills());
});

test("only an activated, focused panel can start a local encode",async()=>{
  const h=host();
  assert.equal((await h.send(start,h.viewer)).ok,false);
  assert.equal((await h.send(start,h.panel,{gesture:false})).ok,false);
  assert.equal(await h.send(start,h.panel,{inner:22}),undefined);
  assert.equal((await h.send({...start,value:{...start.value,profile:"anon"}})).ok,false);
  h.ctx.Services.focus.activeWindow=null;
  assert.equal((await h.send()).ok,false);
  assert.equal(h.commands.length,0);
});

test("paths and flags do not cross the bridge, output is framed, publication is separate",async()=>{
  const h=host();
  h.reply({ready:true});
  const result=await h.send({...start,value:{...start.value,path:"unused",flags:["unused"]}});
  assert.equal(result.ok,true);
  assert.equal(h.commands[0].command,"/usr/bin/python3");
  assert.deepEqual([...h.commands[0].arguments],["-IB","/app/altnet-linux/movie_encoder.py"]);
  assert.deepEqual(JSON.parse(h.sent[0]),{op:"start",container:"mp4",size:3,budget:100,ceiling:720});
  h.reply({received:3});
  const value=new Uint8Array([5,4,3]).buffer;
  assert.equal((await h.send({op:"put",key,value})).value[0].received,3);
  assert.equal(h.sent.at(-1),value);
  h.reply(new Uint8Array([1,2,3]));
  assert.deepEqual([...new Uint8Array((await h.send({op:"read",key})).value[0])],[1,2,3]);
  assert.equal((await h.send({op:"cancel",key})).ok,true);
  assert.equal(h.kills(),1);
  assert.equal(h.run("transports.size"),0);
});

test("second start, viewer and unrelated job cannot replace or stop the active one",async()=>{
  const h=host();
  await h.open();
  assert.equal((await h.send()).ok,false);
  assert.equal((await h.send({op:"cancel",key},h.viewer)).ok,false);
  assert.equal((await h.send({op:"cancel",key:"b".repeat(32)})).ok,false);
  assert.equal(h.kills(),0);
  assert.equal(h.commands.length,1);
  assert.equal((await h.send({op:"cancel",key})).ok,true);
});

for (const [label,script] of Object.entries({
  lock:"panic='1'",switch:"profile='anon'",call:"air.active=true",closed:"panel.isConnected=false",
  expired:"movieJob.last=0",replaced:"panel.browsingContext.currentWindowGlobal.innerWindowId=24"
})) test("stops a running worker on "+label,async()=>{
  const h=host();
  await h.open();
  h.run(script);
  h.watch();
  assert.equal(h.kills(),1);
  assert.equal(h.run("movieJob"),null);
  assert.equal(h.run("transports.size"),0);
});

test("control frames reject oversized lengths, unexpected binary and truncated replies",async()=>{
  for (const header of [[0,0,0,8,1],[1,0,0,0,1],[0,0,0,0,4,123],[0,0,0,0,0]]){
    const h=host();
    h.chunks.push(new Uint8Array(header));
    assert.equal((await h.send()).ok,false);
    assert.equal(h.kills(),1);
  }
});

for(const cancel of [true,false]){
  test(cancel?"AltWave прекращает ожидание при смене профиля":"AltWave ждёт первое объявление Yggdrasil без обращения к шлюзу",async()=>{
    const h=host(),lookups=[];
    h.ctx.ask=async(_,op,{cid})=>{
      lookups.push([op,cid]);
      return lookups.length===1 ? {} : {id:"1".repeat(32)};
    };
    h.run("fastReplica=ask; readFastCopy=async()=>new ArrayBuffer(4);");
    const cid="b"+"a".repeat(58);
    const pending=h.send({profile:"fast",cid,mediaIndex:true},h.panel,{bucket:"site-transport"});
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(lookups,[["lookup",cid]]);
    if(cancel)h.run("profile='anon'");
    h.watch();
    const result=await pending;
    assert.equal(result.ok,!cancel);
    assert.equal(lookups.length,cancel?1:2);
    assert.equal(h.run("reads"),0);
    assert.equal(h.commands.length,0);
  });
}

test("only the requesting panel may wait for a fresh movie link or cancel its pending read",async()=>{
  const h=host();
  const cid="b"+"a".repeat(58),query={cid,profile:"anon",movieLink:key};
  const data={bucket:"site-transport"};
  const cancel={op:"cancel",key};
  let checkScope,finish;
  h.ctx.lookup=(id,check,select,fresh)=>{
    assert.equal(id,cid);
    assert.equal(fresh,true);
    checkScope=check;
    return new Promise(resolve=>{finish=resolve;});
  };
  h.run("profile='anon'; mailOwner=()=>true; privateSession={panel,worker:{lookup}};");
  assert.equal((await h.send(query,h.panel,{...data,gesture:false})).ok,false);
  assert.equal((await h.send(query,h.viewer,data)).ok,false);
  assert.equal((await h.send({...query,select:"start"},h.panel,data)).ok,false);
  const pending=h.send(query,h.panel,data);
  assert.equal(typeof checkScope,"function");
  assert.equal((await h.send(query,h.panel,data)).ok,false);
  assert.equal((await h.send(cancel,h.viewer,data)).ok,false);
  assert.equal((await h.send({...cancel,key:"b".repeat(32)},h.panel,data)).ok,false);
  checkScope();
  assert.equal((await h.send(cancel,h.panel,{...data,gesture:false})).ok,true);
  assert.throws(checkScope);
  finish(new ArrayBuffer(1));
  assert.equal((await pending).ok,false);
  assert.equal(h.run("reads"),0);
  assert.equal(h.run("pendingMovieLinks.has(panel)"),false);
});

for(const os of ["Linux","WINNT"]){
  test("обновление списков при первом открытии адреса через Tor · "+os,async()=>{
    const h=host(), cid="b"+"a".repeat(58), calls=[];
    h.ctx.Services.appinfo.OS=os;
    h.ctx.URLSearchParams=URLSearchParams;
    h.viewer.browsingContext.currentWindowGlobal.documentURI.spec=root+"#altnet-view?profile=anon&address=ipfs://"+cid;
    h.ctx.lookup=async(id,check,select,wait,refresh)=>{
      check();
      calls.push({id,select,wait,refresh});
      return new ArrayBuffer(4);
    };
    h.run("profile='anon'; mailOwner=()=>true; privateSession={panel,worker:{lookup}};");
    const data={bucket:"site-transport",gesture:false};
    const request={profile:"anon",cid,select:"start"};
    assert.equal((await h.send({...request,cid:"b"+"d".repeat(58)},h.viewer,data)).ok,false);
    assert.deepEqual(calls,[]);
    assert.equal((await h.send(request,h.viewer,data)).ok,true);
    assert.equal((await h.send({profile:"anon",cid},h.viewer,data)).ok,true);
    assert.deepEqual(calls,[
      {id:cid,select:"start",wait:true,refresh:os==="Linux"},
      {id:cid,select:undefined,wait:false,refresh:false},
    ]);
  });
}

function resumeHost(){
  const h=host(), root="b"+"a".repeat(58), part="b"+"d".repeat(58);
  const bytes=Uint8Array.of(10,20,30).buffer;
  const calls=[];
  h.ctx.filmParts=[part];
  h.ctx.journal=async(command,car,guard)=>{
    guard();
    calls.push(command.op);
    if(command.op==="film-queue")return [{items:[],paused:false,limit:0}];
    if(command.op==="film-read")return [bytes];
    assert.equal(command.op,"film-plan");
    assert.equal(command.remote,true);
    // Как и Gecko Subprocess, получатель забирает буфер без копирования.
    const taken=structuredClone(car,{transfer:[car]});
    assert.equal(car.byteLength,0);
    assert.deepEqual([...new Uint8Array(taken)],[10,20,30]);
    return [[part]];
  };
  h.run("torReplicaCommand=journal; filmTools=()=>({verifyFilmLink:async()=>{},filmIndex:async()=>({tracks:[{parts:filmParts}]})});");
  return {...h,root,part,calls,resume:(target=h.panel,data={})=>
    h.send({op:"resume",key:root},target,{bucket:"media-storage",...data})};
}

test("просмотр трафика не меняет расписание и не запускает передачу во время звонка",async()=>{
  const h=resumeHost();
  const background={bucket:"media-storage",gesture:false};
  const query={op:"queue",key:""};
  const [{ticket}]=(await h.send(query,h.panel,background)).value;
  const usage={op:"traffic",key:"",value:{ticket}};
  h.run("air.active=true;air.stats={incomingBytes:45,outgoingBytes:12,resources:{cpu:86}}");
  const [sample]=(await h.send(usage,h.panel,background)).value;
  assert.equal(sample.call,true);
  assert.equal(sample.incoming,45);
  assert.equal(sample.outgoing,12);
  assert.equal(sample.resources.cpu,86);
  for(const [request,source] of [[usage,h.viewer],[{...usage,value:{ticket:ticket+1}},h.panel],
    [{...usage,op:"budget"},h.panel],[{...usage,op:"budget"},h.viewer],
    [{...usage,op:"schedule"},h.panel],[{...usage,op:"dequeue",key:h.root},h.panel]]){
    assert.equal((await h.send(request,source,background)).ok,false);
  }
  assert.deepEqual(h.calls,["film-queue"]);
});

test("автозапуск привязан к сеансу, изменение очереди требует действия владельца",async()=>{
  const h=resumeHost();
  const background={bucket:"media-storage",gesture:false};
  const get={op:"queue",key:""};
  assert.equal((await h.send(get,h.viewer,background)).ok,false);
  const [{ticket,profile}]=(await h.send(get,h.panel,background)).value;
  assert.equal(profile,"fast");
  const task={op:"dequeue",key:h.root,value:{ticket}};
  assert.equal((await h.send({...task,value:{}},h.panel,background)).ok,false);
  assert.equal((await h.send({...task,value:{ticket:ticket+1}},h.panel,background)).ok,false);
  assert.equal((await h.send({...task,op:"control",value:{ticket,action:"run-all"}},h.panel,background)).ok,false);
  assert.equal((await h.send({...task,op:"enqueue"},h.panel,background)).ok,false);
  assert.deepEqual(h.calls,["film-queue"]);
  assert.equal((await h.send(task,h.panel,background)).ok,true);
  assert.equal(h.run("filmPlans.get(panel).automatic"),true);
  assert.deepEqual(h.calls,["film-queue","film-read","film-plan"]);
});

test("возобновление сохраняет буфер оглавления для панели после записи в процесс Gecko",async()=>{
  const h=resumeHost();
  const reply=await h.resume();
  assert.equal(reply.ok,true);
  assert.deepEqual(h.calls,["film-read","film-plan"]);
  const [row]=structuredClone(reply.value);
  assert.deepEqual([...new Uint8Array(row.index)],[10,20,30]);
  assert.deepEqual(row.missing,[h.part]);
  assert.deepEqual([...h.run("filmPlans.get(panel).remaining")],[h.part,h.root]);
});

test("вкладка, фоновое событие и заблокированный профиль не возобновляют загрузку",async()=>{
  const h=resumeHost();
  assert.equal((await h.resume(h.viewer)).ok,false);
  assert.equal((await h.resume(h.panel,{gesture:false})).ok,false);
  h.ctx.Services.focus.activeWindow=null;
  assert.equal((await h.resume()).ok,false);
  h.ctx.Services.focus.activeWindow=h.ctx.win;
  h.ctx.panic="1";
  assert.equal((await h.resume()).ok,false);
  assert.deepEqual(h.calls,[]);
});

for(const cancel of [true,false]){
  test(cancel?"остановка снимает ожидание объявления тома":"после входа ждём объявление только для следующего тома",async()=>{
    const h=resumeHost();
    assert.equal((await h.resume()).ok,true);
    const lookups=[];
    h.ctx.ask=async(_,op,{cid})=>{
      lookups.push([op,cid]);
      return lookups.length===1 ? {} : {id:"1".repeat(32)};
    };
    h.run("fastReplica=ask; readFastCopy=async()=>new ArrayBuffer(4);");
    const data={bucket:"site-transport",gesture:false};
    const request={profile:"fast",cid:h.root,volume:h.part,proof:new ArrayBuffer(4)};
    assert.equal((await h.send({...request,volume:"b"+"c".repeat(58)},h.panel,data)).ok,false);
    assert.deepEqual(lookups,[]);
    const pending=h.send(request,h.panel,data);
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(lookups,[["lookup",h.part]]);
    if(cancel){
      const reply=await h.send({op:"cancel",key:h.root},h.panel,{bucket:"media-storage",gesture:false});
      assert.equal(reply.ok,true);
    }
    h.watch();
    const result=await pending;
    assert.equal(result.ok,!cancel);
    assert.equal(lookups.length,cancel?1:2);
    assert.equal(h.run("reads"),0);
    assert.equal(h.commands.length,0);
  });
}

test("oversized input blocks stop before writing to the worker",async()=>{
  const h=host();
  await h.open();
  assert.equal((await h.send({op:"put",key,value:new ArrayBuffer(2*1024**2+1)})).ok,false);
  assert.equal(h.sent.length,1);
  assert.equal(h.kills(),1);
});

test("внешнее медиа открывается только из активной панели через системный Tor",async()=>{
  const h=host(),tabs=[],url="https://www.youtube.com/watch?v=0123456789A";
  h.run('securityPanels.add(panel); readPolicy=()=>({profile,panic:panic!=="0"})');
  const pref={"network.proxy.type":1,"network.proxy.socks":"127.0.0.1","network.proxy.socks_port":9050,
    "network.proxy.socks_version":5,"network.proxy.socks_remote_dns":true,"network.proxy.no_proxies_on":"localhost,127.0.0.1"};
  const read=(key,fallback)=>pref[key]??fallback;
  h.ctx.Services.prefs={getIntPref:read,getStringPref:read,getBoolPref:read};
  h.ctx.Services.scriptSecurityManager={createNullPrincipal:()=>"isolated"};
  h.ctx.ChromeUtils.importESModule=()=>({PrivateBrowsingUtils:{isWindowPrivate:()=>true}});
  h.ctx.win.gBrowser.addTab=(target,options)=>({linkedBrowser:{loadURI(uri,params){tabs.push({target,options,uri,params});}}});
  h.ctx.panel.parentElement.hidden=true;
  h.run(`localDatabase=()=>({});protectedRows=()=>false;
    createTorDesk=()=>({inner:23,command(op,key){openTorBrowser(win,panel,new Set(),key);return true;}});`);
  const open=(key=url,gesture=true)=>h.send({op:"start",key},h.panel,{bucket:"media-tab",gesture});
  assert.equal((await open()).ok,false);
  h.ctx.profile="anon";
  h.ctx.panic="1";
  assert.equal((await open()).ok,false);
  h.ctx.panic="0";
  for(const key of ["https://www.youtube.com.example.org/","https://www.tiktok.com/redirect","https://soundcloud.com/a/b?q=x",
    "http://www.twitch.tv/","https://localhost/","file:///tmp/x"])assert.equal((await open(key)).ok,false);
  assert.equal((await open(url,false)).ok,false);
  for(const [suffix,invalid] of [["socks_remote_dns",false],["socks_port",9051],["socks","localhost"],["type",0],
    ["no_proxies_on","youtube.com"],["failover_direct",true],["ssl","example.org"]]){
    const k="network.proxy."+suffix,original=pref[k];
    pref[k]=invalid;
    assert.equal((await open()).ok,false);
    pref[k]=original;
  }
  assert.equal(tabs.length,0);
  assert.equal((await open()).ok,true);
  assert.equal(tabs.length,1);
  assert.equal(tabs[0].target,"about:blank");
  assert.equal(tabs[0].options.triggeringPrincipal,"isolated");
  assert.equal(tabs[0].uri,url);
  assert.equal(tabs[0].params.allowInheritPrincipal,false);
  assert.equal(tabs[0].params.triggeringPrincipal,"isolated");
});
