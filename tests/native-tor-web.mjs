import assert from "node:assert/strict";
import test from "node:test";
import vm from "node:vm";
import {readFile} from "node:fs/promises";
const source=await readFile(new URL("../browser/tor-browser/native/WorkspaceRecords.sys.mjs",import.meta.url),"utf8");

function session(){
  const prefs={"network.proxy.type":1,"network.proxy.socks":"127.0.0.1","network.proxy.socks_port":9050,
    "network.proxy.socks_version":5,"network.proxy.socks_remote_dns":true,"network.proxy.no_proxies_on":""};
  const get=(k,f)=>prefs[k]??f;
  const win={},replies=[],launched=[];
  const bc={currentWindowGlobal:{innerWindowId:1,documentPrincipal:{originNoSuffix:"resource://altnet-workspace"},
    documentURI:{spec:"resource://altnet-workspace/index.html#section/browser"}}};
  bc.top=bc;
  const panel={browsingContext:bc,isConnected:true,ownerDocument:{defaultView:win},
    messageManager:{sendAsyncMessage:(_,v)=>replies.push(v)}};
  const ctx=vm.createContext({
    createVoiceSession:()=>({}),setTimeout,clearTimeout,win,panel,launched,profile:"anon",panic:false,
    privateWindow:true,protectedAccount:false,URL,
    Services:{focus:{activeWindow:win},appinfo:{OS:"Linux"},prefs:{getIntPref:get,getStringPref:get,getBoolPref:get},
      io:{newURI(raw){const url=new URL(raw);return {asciiSpec:url.href,schemeIs:s=>s+":"===url.protocol,asciiHost:url.hostname,
        userPass:url.username+url.password,port:url.port?Number(url.port):-1};}}},
    ChromeUtils:{importESModule:()=>({PrivateBrowsingUtils:{isWindowPrivate:()=>ctx.privateWindow}})}
  });
  const run=script=>vm.runInContext(script,ctx);
  run(source.replace(/^import .+;$/gm,"").replace(/^export /gm,""));
  run('securityPanels.add(panel);owners.set(win,panel);panels.add(panel);readPolicy=()=>({profile,panic});localDatabase=()=>({});protectedRows=()=>protectedAccount;');
  // Оставляем проверку адреса и полномочий, подменяем только создание окна.
  run('createTorDesk=()=>({inner:1,command(op,key){torAddress(key);launched.push(key);return true;}})');
  async function send(key="https://example.org/",extra={}){
    ctx.msg={target:panel,data:{id:5,inner:1,bucket:"tor-sites",gesture:true,changes:[{op:"start",key}],...extra}};
    await run("listenRecords(msg)");
    return replies.pop()?.ok===true;
  }
  return {send,ctx,prefs,launched,run};
}
test("Веб-вкладка требует точного источника, нажатия и анонимного приватного сеанса",async()=>{
  const {send,ctx,launched}=session();
  assert.equal(await send(undefined,{gesture:false}),false);
  assert.equal(await send(undefined,{gesture:"true"}),false);
  assert.equal(await send(undefined,{inner:2}),false);
  for(const [key,value] of [["privateWindow",false],["profile","fast"],["panic",true],["protectedAccount",true]]){
    const previous=ctx[key];ctx[key]=value;
    assert.equal(await send(),false);ctx[key]=previous;
  }
  ctx.Services.focus.activeWindow=null;assert.equal(await send(),false);
  ctx.Services.focus.activeWindow=ctx.win;
  assert.equal(launched.length,0);
  assert.equal(await send(),true);
});
test("Переходы к устройству, частным именам и подмена настроек Tor отклоняются до запуска",async()=>{
  const {send,prefs,launched}=session();
  for(const input of ["file:///tmp/x","http://example.org","https://127.0.0.1","https://2130706433/","https://x.internal",
    "https://x.lan/","https://sample.onion/","https://mail.alt/","https://localhost/","https://[::1]/",
    "https://login@example.org","https://example.org:9000","https://example.org\\@test.net/"])assert.equal(await send(input),false);
  for(const [name,value] of [["type",0],["socks_remote_dns",false],["socks_port",9051],["socks_version",4],["socks","localhost"],
    ["failover_direct",true],["no_proxies_on","example.org"],["ssl","example.org"],["http","example.org"]]){
    const key="network.proxy."+name,old=prefs[key];prefs[key]=value;assert.equal(await send(),false);prefs[key]=old;
  }
  assert.equal(launched.length,0);
  assert.equal(await send("https://example.org/path?q=public#topic"),true);
});

test("Внешний поиск разделяет HTTPS, обычные вопросы и частные ссылки",()=>{
  const {ctx,run,launched}=session();
  ctx.panel.parentElement={hidden:true};
  ctx.win.document={getElementById:()=>ctx.panel};
  const go=input=>{ctx.term=input;return run("fromAltNetHome(win,term)");};
  for(const term of ["mail.alt","найти «сайт.alt»","ipfs://private","alice@mail.alt","http://example.org",
                     "127.0.0.1","https://user@example.com","про (b"+"a".repeat(55)+")"]){
    assert.throws(()=>go(term));
  }
  ctx.profile="fast";assert.throws(()=>go("example.org"));ctx.profile="anon";
  ctx.panic=true;assert.throws(()=>go("example.org"));ctx.panic=false;
  ctx.panel.parentElement.hidden=false;assert.throws(()=>go("example.org"));
  ctx.panel.parentElement.hidden=true;
  assert.equal(launched.length,0);
  assert.equal(go("example.org/faq"),true);
  assert.equal(go("Как слушать музыку?"),true);
  assert.deepEqual(launched,["https://example.org/faq","https://duckduckgo.com/?q="+encodeURIComponent("Как слушать музыку?")]);
});

function cold(){
  const {run,ctx}=session();
  const {win,panel,Services}=ctx;
  let time=0,count=0;
  ctx.Date={now:()=>time};
  ctx.open=()=>count++;
  Services.appinfo.OS="WINNT";
  const TorConnect={enabled:true,stageName:"Start"};
  ctx.ChromeUtils.importESModule=()=>({TorConnect,TorConnectStage:{Bootstrapped:"Ready"}});
  const tab=new EventTarget(),toggle=new EventTarget();
  tab.linkedBrowser={currentURI:{spec:"about:torconnect"}};
  panel.parentElement={hidden:false};
  toggle.doCommand=()=>{panel.parentElement.hidden=!panel.parentElement.hidden;toggle.dispatchEvent(new Event("command"));};
  win.gBrowser={tabs:[tab]};win.document={getElementById:()=>toggle};
  let timer;
  win.setTimeout=task=>{timer=task;return 1;};
  win.clearTimeout=()=>{timer=null;};
  const tick=()=>{time+=350;const task=timer;timer=null;task?.();};
  const cancel=run("waitForWeb(win,panel,open)");
  assert.equal(win.gBrowser.selectedTab,tab);assert.ok(panel.parentElement.hidden);
  tick();assert.equal(count,0);
  return {ctx,tab,win,panel,Services,toggle,tick,cancel,expire:()=>{time=181000;},
    ready:()=>{TorConnect.stageName="Ready";},count:()=>count};
}
test("Холодный старт продолжает переход однократно, когда есть соединение и фокус",()=>{
  const t=cold();
  t.Services.focus.activeWindow=null;t.ready();t.tick();assert.equal(t.count(),0);
  t.Services.focus.activeWindow=t.win;t.tick();t.tick();assert.equal(t.count(),1);
});
test("Возврат, закрытие, сброс сеанса и таймаут отменяют ожидание сайта",()=>{
  for(const interrupt of [t=>t.toggle.doCommand(),t=>t.tab.dispatchEvent(new Event("TabClose")),
                          t=>{t.win.closed=true;},t=>t.expire(),t=>t.cancel()]){
    const t=cold();
    interrupt(t);t.ready();t.tick();t.tick();assert.equal(t.count(),0);
  }
});
