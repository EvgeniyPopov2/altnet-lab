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
  const proc={stdout:{read:async()=>chunks.shift()??new Uint8Array()},stdin:{write:async data=>sent.push(data)},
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

test("oversized input blocks stop before writing to the worker",async()=>{
  const h=host();
  await h.open();
  assert.equal((await h.send({op:"put",key,value:new ArrayBuffer(2*1024**2+1)})).ok,false);
  assert.equal(h.sent.length,1);
  assert.equal(h.kills(),1);
});
