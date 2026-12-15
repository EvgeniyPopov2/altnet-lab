import assert from "node:assert/strict";
import { test } from "node:test";
import { bindContactPreview, workspaceConnectionText } from "../browser/tor-browser/native/NativeWorkspaceShell.sys.mjs";

test("приглашение получает только текущий документ отдельно созданной панели", () => {
  const doc={innerWindowId:18,documentURI:{spec:"resource://altnet-workspace/index.html"},
    documentPrincipal:{originNoSuffix:"resource://altnet-workspace",isSystemPrincipal:false}};
  const bc={currentWindowGlobal:doc}; bc.top=bc;
  let listener;
  const sent=[];
  const panel={isConnected:true,browsingContext:bc,messageManager:{
    addMessageListener:(_,fn)=>{listener=fn;},loadFrameScript(){},removeMessageListener(){},removeDelayedFrameScript(){},
    sendAsyncMessage:(name,data)=>sent.push({name,data}),
  }};
  const receiver=bindContactPreview(panel);
  const uri="alt://contact/v1/Zm9v";
  assert.equal(receiver.preview(uri),true);
  listener({target:{},data:{inner:18}});
  listener({target:panel,data:{inner:17}});
  doc.documentURI.spec+="#altnet-view?x"; listener({target:panel,data:{inner:18}});
  assert.equal(sent.length,0);
  doc.documentURI.spec="resource://altnet-workspace/index.html#section/messages";
  listener({target:panel,data:{inner:18}});
  assert.deepEqual(sent,[{name:"AltNet:ContactPreview",data:{inner:18,uri}}]);
  assert.equal(receiver.preview("alt://contact/v1/abc?next=https://example.invalid"),false);
  doc.documentPrincipal.isSystemPrincipal=true;
  receiver.preview(uri); assert.equal(sent.length,1);
  receiver.close(); assert.equal(receiver.preview(uri),false);
});

test("нативная панель показывает только подтверждённое состояние маршрута", () => {
  assert.equal(workspaceConnectionText(null), "Проверяем связь с клиентом…");
  assert.equal(workspaceConnectionText({ torConnected: false, phase: "paused" }), "Tor приостановлен");
  assert.equal(workspaceConnectionText({ torConnected: false, phase: "waiting" }), "Tor: мост недоступен, повторим попытку");
  assert.equal(workspaceConnectionText({ torConnected: false, phase: "recovering" }), "Tor: восстанавливаем подключение…");
  assert.equal(workspaceConnectionText({ torConnected: true, internet: "checking" }), "Tor подключён · проверяем интернет");
  assert.equal(workspaceConnectionText({ torConnected: true, internet: "unreachable" }), "Tor подключён · проверочные сайты недоступны");
  assert.equal(workspaceConnectionText({ torConnected: true, internet: "unchecked" }), "Tor подключён · интернет не проверен");
  assert.equal(workspaceConnectionText({ torConnected: true, internet: "https" }), "Tor подключён · интернет проверен");
});
