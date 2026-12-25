import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {DatabaseSync} from "node:sqlite";
import test from "node:test";
import vm from "node:vm";

const source=await readFile(new URL("../browser/tor-browser/native/WorkspaceRecords.sys.mjs",import.meta.url),"utf8");
class PanelObserver {
  constructor(callback){this.callback=callback;}
  observe(element,options){
    assert.equal(typeof element.hidden,"boolean");
    assert.equal(options.attributes,true);
    assert.deepEqual([...options.attributeFilter],["hidden"]);
  }
  disconnect(){this.callback=null;}
}
function host() {
  const sqlite=new DatabaseSync(":memory:");
  const db={
    tableExists(name) {return !!sqlite.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?").get(name);},
    executeSimpleSQL(sql) {sqlite.exec(sql);},
    affectedRows:0,
    createStatement(sql) {
      const stmt=sqlite.prepare(sql);
      return {params:{},row:null,
        execute() {db.affectedRows=stmt.run(this.params).changes;},
        executeStep() {this.row=stmt.get();return !!this.row;},
        finalize() {},
      };
    },
  };
  const ctx=vm.createContext({Services:{appinfo:{OS:"Linux"}},createVoiceSession:()=>({}),setTimeout,clearTimeout,db,panic:"0"});
  vm.runInContext(source.replace(/^import .+;$/gm,"").replace(/^export /gm,""),ctx);
  vm.runInContext("localDatabase = () => db; localOperation = () => panic;",ctx);
  return {sqlite,ctx,run: code=>vm.runInContext(code,ctx)};
}
test("Linux fingerprint requires matching system result and original foreground panel",async()=>{
  const {sqlite,ctx,run}=host();
  try{
    ctx.crypto=globalThis.crypto;
    ctx.enc=bytes=>Buffer.from(bytes).toString("base64url");
    run(`
      const testWindow={crypto},testPanel={ownerDocument:{defaultView:testWindow}};
      let matched=true,foreground=true,panicState=false;
      const message={target:testPanel,data:{inner:4,gesture:true}};
      this.Services={focus:{activeWindow:testWindow}};
      this.ChromeUtils={base64URLEncode:enc,importESModule:()=>({Subprocess:{call:async args=>{
        if(args.command!=="/usr/bin/fprintd-verify"||args.arguments.length)throw Error();
        let done=false;
        return {stdin:{close(){}},stdout:{readString(){
          if(done)return "";
          done=true;return matched?"Verify result: verify-match (done)":"Verify result: verify-no-match (done)";
        }},wait:()=>({exitCode:0}),kill(){}};
      }}})};
      hasAccountRecord=()=>true;
      voiceReady=()=>foreground;
      readPolicy=()=>({panic:panicState});
    `);
    const add=()=>run("localFingerprint(message,[{op:'add',key:''}])");
    const verify=()=>run("localFingerprint(message,[{op:'read',key:token}])");
    run("message.data.gesture=false");await assert.rejects(add());
    run("message.data.gesture=true;matched=false");await assert.rejects(add());
    run("matched=true");
    const [factor]=await add();
    ctx.token=ctx.enc(new Uint8Array(factor,0,32));
    assert.deepEqual((await verify())[0],factor);
    run("foreground=false");await assert.rejects(verify());
    run("foreground=true;panicState=true");await assert.rejects(verify());
    run("panicState=false;message.data.inner++");await assert.rejects(verify());
    assert.throws(()=>run("deviceReplicaRecord('altnet.device-part.v1.invalid')"));
  }finally{sqlite.close();}
});
test("native SQLite preserves former entries, rejects stale/invalid writes, and closes legacy gate on error", () => {
  const {sqlite,ctx,run}=host();
  try {
    assert.equal(run("hasAccountRecord()"),false);
    assert.equal(run("accountOperation([{op:'read',key:'current'}])[0]"),null);
    const write="accountOperation([{op:'put',key:'current',value:{expected,next}}])[0]";
    ctx.expected=0;
    ctx.next={revision:1,vault:"head..iv.sealed.tag",book:"head..iv.addresses.tag"};
    assert.equal(run(write),true);
    assert.equal(run(write),false);
    assert.equal(run("hasAccountRecord()"),true);
    ctx.expected=1;ctx.next={...ctx.next,revision:2};
    ctx.panic="1";assert.throws(()=>run(write));ctx.panic="0";
    assert.equal(run(write),true);
    ctx.expected=2;ctx.next={...ctx.next,revision:3,book:"plaintext"};
    assert.throws(()=>run(write));
    assert.equal(run("accountOperation([{op:'read',key:'current'}])[0].revision"),2);
    sqlite.exec("ALTER TABLE account_v1 RENAME COLUMN revision TO unsupported_revision");
    assert.throws(()=>run("hasAccountRecord()"));
  } finally { sqlite.close(); }
});
test("legacy writes preserve the account if either a Tor secret or its anchor remains", () => {
  for (const name of ["tor_secret_qa","tor_anchor_qa","tor_secret_v1","tor_anchor_v1"]) {
    const {sqlite,ctx,run}=host();
    try {
      const put="accountOperation([{op:'put',key:'current',value:{expected,next}}])[0]";
      ctx.expected=0;ctx.next={revision:1,vault:"old..iv.vault.tag",book:"old..iv.book.tag"};
      assert.equal(run(put),true);
      sqlite.exec(`CREATE TABLE ${name}(slot INTEGER PRIMARY KEY,opaque TEXT);INSERT INTO ${name} VALUES(1,'sealed')`);
      ctx.expected=1;ctx.next={revision:2,vault:"new..iv.vault.tag",book:"new..iv.book.tag"};
      assert.throws(()=>run(put));
      assert.equal(sqlite.prepare("SELECT vault FROM account_v1").get().vault,"old..iv.vault.tag");
      assert.equal(sqlite.prepare(`SELECT opaque FROM ${name}`).get().opaque,"sealed");
      assert.equal(sqlite.isTransaction,false);
    } finally { sqlite.close(); }
  }
});
test("reader of a published Alt/IPFS page cannot read the identity slot or validate a write", async () => {
  const {sqlite,ctx,run}=host();
  try {
    const replies=[];
    ctx.role="viewer";ctx.msg={target:{messageManager:{sendAsyncMessage:(_,reply)=>replies.push(reply)}},
      data:{inner:5,id:1,bucket:"altnet-account-v1",changes:[{op:"read",key:"current"}]}};
    run("scope = () => role;");
    await run("listenRecords(msg)");
    assert.equal(replies.pop().ok,false);
    assert.equal(run("db.tableExists('account_v1')"),false);
    ctx.role="panel";
    await run("listenRecords(msg)");
    assert.equal(replies.pop().ok,true);
    assert.equal(run("db.tableExists('account_v1')"),true);
  } finally { sqlite.close(); }
});
test("native password change rejects stale gestures, waits for Tor and cancels before prompting on lock", async () => {
  const {sqlite,ctx,run}=host();
  try {
    let stop,opens=0;
    const stopped=new Promise(resolve=>{stop=resolve;});
    const handlers=new Map(), replies=[];
    const bc={currentWindowGlobal:{innerWindowId:23,documentURI:{spec:"resource://altnet-workspace/index.html#section/profile"},
      documentPrincipal:{isSystemPrincipal:false,originNoSuffix:"resource://altnet-workspace"}}};
    bc.top=bc;
    const panel={browsingContext:bc,isConnected:true,parentElement:{hidden:false},ownerDocument:{defaultView:{performance,MutationObserver:PanelObserver}},
      addEventListener(){},removeEventListener(){},messageManager:{
        addMessageListener:(k,fn)=>handlers.set(k,fn), removeMessageListener:k=>handlers.delete(k),
        sendAsyncMessage:(name,row)=>{if(name==="AltNet:SecurityReply")replies.push(row);},
      }};
    ctx.panel=panel;
    ctx.terminate=()=>stopped;
    ctx.ChromeUtils={importESModule(){opens++;throw Error("unexpected import");}};
    run("readPolicy=()=>({revision:2,profile:'anon',panic:false});bindSecurity(panel);");
    const valid=run("attachPrivateSession(panel,23,2,terminate)");
    const command=data=>handlers.get("AltNet:Security")({target:panel,data:{inner:23,expected:2,next:5,op:"password",gesture:true,...data}});
    await command({id:1,gesture:false});
    await command({id:2,expected:1});
    await command({id:3,inner:77});
    assert.deepEqual(replies.map(r=>[r.id,r.ok]),[[1,false],[2,false]]);
    assert.equal(valid(),true);
    const rotation=command({id:4});
    assert.equal(valid(),false);
    await command({id:5});
    assert.equal(replies.at(-1).ok,false);
    assert.throws(()=>run("attachPrivateSession(panel,23,2,terminate)"));
    const locking=command({id:6,op:"lock"});
    assert.equal(replies.length,3);
    stop(true);
    await Promise.all([rotation,locking]);
    assert.equal(opens,0);
    assert.equal(replies.find(r=>r.id===4).ok,false);
    assert.equal(replies.find(r=>r.id===6).value,true);
    assert.equal(run("passwordChange===null && privateSession===null && stopping===null"),true);
  } finally { sqlite.close(); }
});
test("editing a protected profile needs a gesture and does not outlive its panel or a concurrent lock",async()=>{
  const {sqlite,ctx,run}=host();
  try{
    const handlers=new Map(), replies=[];
    const bc={currentWindowGlobal:{innerWindowId:23,documentURI:{spec:"resource://altnet-workspace/index.html#section/profile"},
      documentPrincipal:{isSystemPrincipal:false,originNoSuffix:"resource://altnet-workspace"}}};
    bc.top=bc;
    const panel={browsingContext:bc,isConnected:true,parentElement:{hidden:false},ownerDocument:{defaultView:{performance,MutationObserver:PanelObserver}},
      addEventListener(){},removeEventListener(){},messageManager:{
        addMessageListener:(k,fn)=>handlers.set(k,fn), removeMessageListener:k=>handlers.delete(k),
        sendAsyncMessage:(name,row)=>{if(name==="AltNet:SecurityReply")replies.push(row);},
      }};
    ctx.panel=panel;
    run("readPolicy=()=>({revision:2,profile:'anon',panic:false});bindSecurity(panel);");
    const action=JSON.stringify({op:"rename",profile:"anon",name:"Тест",callsign:"Порт"});
    const edit=(id,extra={})=>handlers.get("AltNet:Security")({target:panel,data:{inner:23,expected:2,id,op:"edit",
      next:{accountRevision:5,action},gesture:true,...extra}});
    await edit(1);
    assert.equal(replies.pop().value,"ordinary");
    sqlite.exec("CREATE TABLE tor_secret_v1 (slot INTEGER PRIMARY KEY);INSERT INTO tor_secret_v1 VALUES(1);");
    let stop,opened=false;
    const done=new Promise(resolve=>{stop=resolve;});
    ctx.terminate=()=>done;
    ctx.ChromeUtils={importESModule(){opened=true;throw Error("unexpected import");}};
    const valid=run("attachPrivateSession(panel,23,2,terminate)");
    await edit(2,{gesture:false});await edit(3,{expected:1});await edit(4,{next:{accountRevision:5,action:{}}});
    assert.deepEqual(replies.map(r=>[r.id,r.ok]),[[2,false],[3,false],[4,false]]);
    assert.equal(valid(),true);
    const pending=edit(5);
    assert.equal(valid(),false);
    await edit(6);
    assert.equal(replies.at(-1).ok,false);
    handlers.get("AltNet:SecurityDetach")({target:panel,data:{inner:23}});
    const locking=edit(7,{op:"lock"});
    stop(true);
    await Promise.all([pending,locking]);
    assert.equal(replies.find(r=>r.id===5).ok,false);
    assert.equal(replies.find(r=>r.id===7).value,true);
    assert.equal(opened,false);
    assert.equal(run("passwordChange===null && privateSession===null && stopping===null"),true);
  }finally{sqlite.close();}
});
test("native sign-in cancels on lock, denies the wrong window, and checks the owner after every pending read",async()=>{
  const {sqlite,ctx,run}=host();
  try{
    const handlers=new Map(), replies=[];
    const bc={currentWindowGlobal:{innerWindowId:23,documentURI:{spec:"resource://altnet-workspace/index.html#section/profile"},
      documentPrincipal:{isSystemPrincipal:false,originNoSuffix:"resource://altnet-workspace"}}};
    bc.top=bc;
    const panel={browsingContext:bc,isConnected:true,parentElement:{hidden:false},ownerDocument:{defaultView:{performance,MutationObserver:PanelObserver}},
      addEventListener(){},removeEventListener(){},messageManager:{
        addMessageListener:(k,fn)=>handlers.set(k,fn), removeMessageListener:k=>handlers.delete(k),
        sendAsyncMessage:(name,row)=>{if(name==="AltNet:SecurityReply")replies.push(row);},
      }};
    ctx.panel=panel;
    ctx.other={...panel};
    run("readPolicy=()=>({revision:2,profile:'anon',panic:false,sessionLocked:!privateSession});bindSecurity(panel);securityPanels.add(other);");
    sqlite.exec("CREATE TABLE tor_anchor_v1(slot INTEGER PRIMARY KEY);INSERT INTO tor_anchor_v1 VALUES(1);"+
      "CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT);"+
      "INSERT INTO account_v1 VALUES(1,7,'a.b.c.d.e','a.b.c.d.e',NULL)");
    let start,finish,readEnd,closed=0;
    const entered=new Promise(resolve=>{start=resolve;});
    const waitOpen=new Promise(resolve=>{finish=resolve;});
    const waitRead=new Promise(resolve=>{readEnd=resolve;});
    ctx.ChromeUtils={importESModule:()=>({openStoredTorSession:async({expected,guard})=>{
      assert.equal(expected,7);
      guard();start();await waitOpen;
      return {check(){},close:async()=>{closed++;return true;},verifyContact:async()=>waitRead};
    }})};
    const command=(id,extra={})=>handlers.get("AltNet:Security")({target:panel,data:{inner:23,expected:2,id,op:"unlock",
      next:"synthetic-sign-in-qa",gesture:true,...extra}});
    await command(1,{gesture:false});await command(2,{expected:1});await command(3,{inner:24});
    assert.deepEqual(replies.map(r=>[r.id,r.value]),[[1,"denied"],[2,undefined]]);
    const work=command(4);
    await entered;
    await command(5);
    assert.equal(replies.at(-1).ok,false);
    const locking=command(6,{op:"lock"});
    assert.equal(replies.length,3);
    finish();
    await Promise.all([work,locking]);
    assert.equal(closed,1);
    assert.equal(replies.find(r=>r.id===4).value,"denied");
    assert.equal(replies.find(r=>r.id===6).value,true);
    assert.equal(run("privateSession===null && passwordChange===null"),true);
    await command(7);
    assert.equal(replies.at(-1).value,7);
    assert.equal(await run("verifyPrivateContact(other,23,'a','b')"),false);
    assert.equal(await run("verifyPrivateContact(panel,22,'a','b')"),false);
    const reading=run("verifyPrivateContact(panel,23,'a','b')");
    handlers.get("AltNet:SecurityDetach")({target:panel,data:{inner:23}});
    readEnd(true);
    assert.equal(await reading,false);
    await command(8,{op:"lock"});
    assert.equal(closed,2);
    // Время ожидания завершается до публикации права доступа, даже когда
    // расшифровка уже успела вернуть рабочий объект.
    let now=0;
    panel.ownerDocument.defaultView.performance={now:()=>now};
    ctx.ChromeUtils={importESModule:()=>({openStoredTorSession:async()=>{
      now+=150000;
      return {check(){},close:async()=>{closed++;return true;}};
    }})};
    await command(9);
    assert.equal(replies.at(-1).value,"denied");
    assert.equal(closed,3);
    assert.equal(run("privateSession===null && passwordChange===null"),true);
    // После повреждения сохранённых данных отзывается и сам сеанс.
    let valid=true;
    ctx.ChromeUtils={importESModule:()=>({openStoredTorSession:async()=>({
      check(){if(!valid)throw Error("changed");},
      verifyContact:async()=>{valid=false;return true;},
      close:async()=>{closed++;return true;},
    })})};
    await command(10);
    assert.equal(replies.at(-1).value,7);
    assert.equal(await run("verifyPrivateContact(panel,23,'a','b')"),false);
    assert.equal(closed,4);
    assert.equal(run("privateSession===null && stopping===null"),true);
    assert.equal(JSON.stringify(replies).includes("synthetic-sign-in-qa"),false);
  }finally{sqlite.close();}
});
test("legacy slot migrates without losing encrypted account fields", () => {
  const {sqlite,ctx,run}=host();
  try {
    sqlite.exec("CREATE TABLE account_v1 (slot INTEGER PRIMARY KEY, revision INTEGER NOT NULL, vault TEXT NOT NULL, book TEXT NOT NULL)");
    sqlite.prepare("INSERT INTO account_v1 VALUES (1,1,?,?)").run("head..iv.vault.tag","head..iv.book.tag");
    let row=run("accountOperation([{op:'read',key:'current'}])[0]");
    assert.equal(row.vault,"head..iv.vault.tag");assert.equal(row.book,"head..iv.book.tag");
    assert.equal(Object.hasOwn(row,"reputation"),false);
    ctx.expected=1;ctx.next={revision:2,vault:row.vault,book:row.book,reputation:"head..iv.rep.tag"};
    assert.equal(run("accountOperation([{op:'put',key:'current',value:{expected,next}}])[0]"),true);
    row=run("accountOperation([{op:'read',key:'current'}])[0]");
    assert.equal(row.reputation,"head..iv.rep.tag");assert.equal(row.revision,2);
  } finally { sqlite.close(); }
});
test("only reputation-only atomic writes retain the native voice session", async () => {
  const {sqlite,ctx,run}=host();
  try {
    const replies=[];
    ctx.role="panel";ctx.counts={release:0,close:0};
    ctx.msg={target:{messageManager:{sendAsyncMessage:(_,reply)=>replies.push(reply)}},
      data:{inner:5,id:1,bucket:"altnet-account-v1",changes:[{op:"put",key:"current",value:null}]}};
    run("scope = () => role; voice.release = () => counts.release++; closeAir = () => counts.close++;");
    async function put(expected,next) {
      ctx.msg.data.changes[0].value={expected,next};
      await run("listenRecords(msg)");return replies.pop();
    }
    const first={revision:1,vault:"head..iv.vault.tag",book:"head..iv.book.tag"};
    assert.equal((await put(0,first)).value[0],true);
    assert.equal(ctx.counts.close,1);
    const separated={...first,revision:2,reputation:"head..iv.rep1.tag"};
    assert.equal((await put(1,separated)).value[0],true);
    assert.equal(ctx.counts.close,2); // legacy migration remains fail-closed
    const onlyRep={...separated,revision:3,reputation:"head..iv.rep2.tag"};
    assert.equal((await put(2,onlyRep)).value[0],true);
    assert.equal(ctx.counts.close,2);
    assert.equal((await put(2,{...onlyRep,revision:3,reputation:"head..iv.old.tag"})).value[0],false);
    assert.equal(ctx.counts.close,2); // a failed compare-and-swap is not a write
    assert.equal((await put(3,{...onlyRep,revision:4,reputation:"plaintext"})).ok,false);
    assert.equal(ctx.counts.close,2);
    const changedBook={...onlyRep,revision:4,book:"head..iv.changedbook.tag"};
    assert.equal((await put(3,changedBook)).value[0],true);
    const changedVault={...changedBook,revision:5,vault:"head..iv.changedvault.tag"};
    assert.equal((await put(4,changedVault)).value[0],true);
    assert.equal((await put(5,{revision:6,vault:changedVault.vault,book:changedVault.book})).value[0],true);
    assert.equal(ctx.counts.close,5);assert.equal(ctx.counts.release,5);
    sqlite.prepare("UPDATE account_v1 SET reputation=? WHERE slot=1").run("corrupt");
    assert.equal((await put(6,{revision:7,vault:changedVault.vault,book:changedVault.book,reputation:"head..iv.rep3.tag"})).value[0],true);
    assert.equal(ctx.counts.close,6);assert.equal(ctx.counts.release,6);
  } finally { sqlite.close(); }
});

test("Фоновая синхронизация может только читать 24 допустимых слота анимации",()=>{
  const {sqlite,ctx,run}=host();
  try{
    const prefix="altnet.motion.v1."+"b".repeat(64)+".";
    for(const n of ["0","9","12","23"]){
      ctx.key=prefix+n;
      assert.equal(run("deviceReplicaRecord(key)"),"0");
      for(const value of ["null","'new'"])assert.throws(()=>run("deviceReplicaRecord(key,'0',"+value+")"));
    }
    for(const key of [prefix+"24",prefix+"01",prefix+"1.extra",prefix+"-1","altnet.motion.v1.bad.1"]){
      ctx.key=key;
      assert.throws(()=>run("deviceReplicaRecord(key)"));
    }
  }finally{sqlite.close();}
});

test("offline music is private to the current native panel and profile",async()=>{
  const {sqlite,ctx,run}=host();
  try{
    const replies=[];
    const key="anon:"+"a".repeat(64);
    ctx.role="viewer";ctx.profile="anon";ctx.current=true;
    ctx.msg={target:{ownerDocument:{defaultView:{}},messageManager:{sendAsyncMessage:(_,reply)=>replies.push(reply)}},
      data:{inner:5,id:1,bucket:"altnet-offline-audio",changes:[{op:"read",key}]}};
    run("scope=()=>role;confirmedViewerProfile=()=>profile;securityOwner=()=>current;workspaceRecordBatch=async()=>['sealed'];");
    async function check(ok){
      await run("listenRecords(msg)");
      const reply=replies.pop();
      assert.equal(reply.ok,ok);
      assert.equal(reply.value?.[0],ok?"sealed":undefined);
    }
    await check(false);
    ctx.role="panel";
    await check(true);
    ctx.profile="fast";
    await check(false);
    ctx.profile="anon";ctx.current=false;
    await check(false);
    ctx.current=true;
    for(const entry of [{op:"metadata",key},{op:"delete",key:"anon:outside"},{op:"put",key:"fast:"+key.slice(5)}]){
      ctx.msg.data.changes=[{op:"read",key},entry];
      await check(false);
    }
  }finally{sqlite.close();}
});
