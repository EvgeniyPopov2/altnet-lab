import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

const patch = await readFile(new URL("../browser/tor-browser/patches/0001-about-altnet.patch", import.meta.url), "utf8");
function addedFile(path) {
  const marker = `diff --git a/${path} b/${path}\n`;
  const section = patch.split(marker)[1]?.split("\ndiff --git ")[0];
  assert.ok(section, `Missing ${path}`);
  return section.split("\n").filter(line => line.startsWith("+") && !line.startsWith("+++")).map(line => line.slice(1)).join("\n");
}
globalThis.JSWindowActorParent = class {};
globalThis.JSWindowActorChild = class {};
const load = async name => import(`data:text/javascript;base64,${Buffer.from(addedFile(`browser/components/abouttor/${name}.sys.mjs`)).toString("base64")}`);
const { AboutAltNetParent } = await load("AboutAltNetParent");
const { AboutAltNetChild } = await load("AboutAltNetChild");

test("experimental process channel is not exposed to web content", () => {
  for (const name of ["AboutAltNetParent", "AboutAltNetChild"]) {
    assert.doesNotMatch(addedFile(`browser/components/abouttor/${name}.sys.mjs`), /NativeSessionChannel|NativeWorkspaceShell|AboutAltNet:StartClient|AboutAltNet:GetStatus/);
  }
});

function parentFixture(uri = "about:altnet", topLevel = true) {
  const calls = [];
  const parent = new AboutAltNetParent();
  parent.manager = { documentURI: { spec: uri } };
  parent.browsingContext = { embedderElement: { documentGlobal: { openPreferences: pane => calls.push(pane) } } };
  parent.browsingContext.top = topLevel ? parent.browsingContext : {};
  return { parent, calls };
}

test("parent opens only the three fixed settings panes", () => {
  const { parent, calls } = parentFixture();
  for (const pane of ["general", "privacy", "search"]) parent.receiveMessage({ name: "AboutAltNet:OpenPreferences", data: pane });
  for (const pane of ["", "about:config", "https://example.invalid", null, {}, "constructor", "__proto__"]) parent.receiveMessage({ name: "AboutAltNet:OpenPreferences", data: pane });
  parent.receiveMessage({ name: "different message", data: "privacy" });
  for (const name of ["AboutAltNet:StartClient", "AboutAltNet:GetStatus", "AboutAltNet:OpenSite"]) {
    parent.receiveMessage({ name, data: { path: "https://example.invalid/" } });
  }
  assert.deepEqual(calls, ["general", "privacy", "search"]);
});

test("parent rejects wrong document and embedded page", () => {
  for (const [uri, top] of [["https://example.invalid/", true], ["about:altnet", false]]) {
    const { parent, calls } = parentFixture(uri, top);
    parent.receiveMessage({ name: "AboutAltNet:OpenPreferences", data: "privacy" });
    assert.deepEqual(calls, []);
  }
});

test("child accepts only trusted primary clicks on allowlisted buttons", () => {
  const child = new AboutAltNetChild();
  const sent = [];
  child.sendAsyncMessage = (...message) => sent.push(message);
  const button = { dataset: { altnetSetting: "privacy" }, ownerDocument: { documentURI: "about:altnet" } };
  const event = { isTrusted: true, defaultPrevented: false, button: 0, target: { closest: () => button } };
  child.handleEvent(event);
  child.handleEvent({ ...event, isTrusted: false });
  child.handleEvent({ ...event, defaultPrevented: true });
  child.handleEvent({ ...event, button: 2 });
  button.dataset.altnetSetting = "about:config";
  child.handleEvent(event);
  button.dataset.altnetSetting = "privacy";
  button.ownerDocument.documentURI = "https://example.invalid/";
  child.handleEvent(event);
  assert.deepEqual(sent, [["AboutAltNet:OpenPreferences", "privacy"]]);
});

test("На старте только явное действие пользователя открывает поиск или возвращает к клиенту", async()=>{
  const child=new AboutAltNetChild(),sent=[];
  child.sendQuery=async(name,value)=>{sent.push([name,value]);return true;};
  const doc={documentURI:"about:altnet",hasValidTransientUserGestureActivation:true,
    getElementById:()=>({value:"  example.org  "})};
  const button={dataset:{homeAction:"internet"}};
  const event={isTrusted:true,button:0,preventDefault(){},target:{ownerDocument:doc,
    closest:sel=>sel==="[data-home-action]"?button:undefined}};
  child.handleEvent({...event,isTrusted:false});
  child.handleEvent({...event,button:1});
  doc.hasValidTransientUserGestureActivation=false;child.handleEvent(event);
  doc.hasValidTransientUserGestureActivation=true;
  assert.equal(sent.length,0);
  child.handleEvent(event);
  button.dataset.homeAction="return";child.handleEvent(event);
  assert.deepEqual(sent,[["AboutAltNet:Navigate","example.org"],["AboutAltNet:Navigate",null]]);
});

test("Команды стартовой страницы игнорируются при смене вкладки, окна или документа",t=>{
  for(const [url,top] of [["https://example.org/",true],["about:altnet",false]]){
    assert.equal(parentFixture(url,top).parent.receiveMessage({name:"AboutAltNet:Navigate",data:null}),undefined);
  }
  const {parent}=parentFixture();
  const context=parent.browsingContext,tab=context.embedderElement,win=tab.documentGlobal;
  const panel={hidden:true};
  win.document={getElementById:id=>id==="altnet-workspace"?panel:{doCommand(){panel.hidden=!panel.hidden;}}};
  const back=()=>parent.receiveMessage({name:"AboutAltNet:Navigate",data:null});
  const old=globalThis.Services;
  t.after(()=>{if(old)globalThis.Services=old;else delete globalThis.Services;});
  globalThis.Services={focus:{activeWindow:win}};
  win.gBrowser={selectedBrowser:{}};
  context.currentWindowGlobal=parent.manager;
  assert.equal(back(),false);
  win.gBrowser.selectedBrowser=tab;
  globalThis.Services.focus.activeWindow={};
  assert.equal(back(),false);
  globalThis.Services.focus.activeWindow=win;
  context.currentWindowGlobal={};
  assert.equal(back(),false);
  assert.ok(panel.hidden);
  context.currentWindowGlobal=parent.manager;
  assert.equal(back(),true);
  assert.equal(panel.hidden,false);
});
