const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path');
const vm=require('node:vm'), test=require('node:test');
const root=path.resolve(__dirname,'..');
const source=fs.readFileSync(path.join(root,'browser/tor-browser/native/NativeWorkspaceShell.sys.mjs'),'utf8').replace(/\r\n/g,'\n');
function make(options={}) {
 const calls=[], events=[], sent=new Error('panel-sentinel'); let context, subs=null;
 const file={clone(){return this;},append(){},exists:()=>true,isFile:()=>true};
 const handler={QueryInterface(){return this;},hasSubstitution:()=>!!subs,setSubstitutionWithFlags(_,value){subs=value;},
  getSubstitution:()=>subs,setSubstitution(_,value){subs=value;}};
 const zip={open(){},close(){},hasEntry:name=>name.endsWith('index.html')&&!options.missingClient};
 const history=new Proxy({}, {get(target,key){assert.equal(key,'databaseStatus');calls.push('databaseStatus');events.push('init');
  options.onRead?.(context);if(options.throwStatus)throw new Error('private database path');return options.status??0;}});
 context={Services:{appinfo:{OS:options.os??'Linux'},io:{getProtocolHandler:()=>handler,newURI:spec=>({spec}),newFileURI:()=>({spec:'file:///safe/omni.ja'})},
  dirsvc:{get:()=>file}},Ci:{nsINavHistoryService:'history',nsISubstitutingProtocolHandler:'resource',nsIFile:'file',nsIZipReader:'zip'},
  Cc:new Proxy({}, {get(target,name){
   if(name==='@mozilla.org/browser/nav-history-service;1')return{getService(iid){assert.equal(iid,'history');calls.push('getService');
    if(options.throwService)throw new Error('service failure');return history;}};
   if(name==='@mozilla.org/libjar/zip-reader;1')return{createInstance:()=>zip};
   throw Error('Unexpected service: '+name);
  }}),ChromeUtils:{importESModule(){throw Error('Unexpected module import');}},events,sent};
 vm.createContext(context);
 vm.runInContext(source.replace(/^export /gm,''),context);
 if(options.integration)vm.runInContext('createWorkspaceShell=function(){events.push("panel");throw sent;};',context);
 const prepare=()=>vm.runInContext('prepareWorkspaceBrowserStorage()',context);
 const panel=()=>vm.runInContext('createBundledWorkspace({})',context);
 return{context,calls,events,prepare,panel,state:()=>vm.runInContext('browserStoragePreparation',context),sent};
}
test('one synchronous native status read, no history operations or preference access',()=>{
 const h=make();h.prepare();assert.deepEqual(h.calls,['getService','databaseStatus']);assert.equal(h.state(),2);
 for(let i=0;i<5;i++)h.prepare();assert.equal(h.calls.length,2);
});
test('normal native ready/create/recovered/upgraded statuses are accepted',()=>{
 for(const status of [0,1,2,3]){const h=make({status});h.prepare();assert.equal(h.state(),2);}
});
test('locked and unknown statuses are unavailable, without throwing or repeated retry',()=>{
 for(const status of [4,5,-1,NaN,'0']){const h=make({status});h.prepare();assert.equal(h.state(),3);h.prepare();assert.equal(h.calls.length,2);}
});
test('unavailable service or native getter failure does not break workspace creation',()=>{
 for(const kind of ['throwService','throwStatus']){const h=make({integration:true,[kind]:true});
  assert.throws(h.panel,e=>e===h.sent);assert.equal(h.events.at(-1),'panel');assert.equal(h.state(),3);
  const count=h.calls.length;assert.throws(h.panel,e=>e===h.sent);assert.equal(h.calls.length,count);}
});
test('Linux-only path does not touch native history in other supported platforms',()=>{
 for(const os of ['WINNT','Darwin']){const h=make({os});h.prepare();assert.deepEqual(h.calls,[]);assert.equal(h.state(),0);}
});
test('reentrant preparation rejects nested exposure and does not recurse into native getter',()=>{
 let nested=0;const h=make({onRead(context){assert.throws(()=>vm.runInContext('prepareWorkspaceBrowserStorage()',context),/Подготовка/);nested++;}});
 h.prepare();assert.equal(nested,1);assert.deepEqual(h.calls,['getService','databaseStatus']);assert.equal(h.state(),2);
});
test('actual bundled workspace initializes storage before first panel, subsequent windows do not reinitialize',()=>{
 const h=make({integration:true});assert.throws(h.panel,e=>e===h.sent);assert.deepEqual(h.events,['init','panel']);
 assert.throws(h.panel,e=>e===h.sent);assert.deepEqual(h.events,['init','panel','panel']);assert.equal(h.calls.length,2);
});
test('nested workspace creation cannot expose a panel or lose outer registration during native initialization',()=>{
 const h=make({integration:true,onRead(context){
  assert.throws(()=>vm.runInContext('createBundledWorkspace({})',context),/Подготовка/);
  assert.equal(vm.runInContext('bundledUsers',context),1);
  assert.deepEqual(h.events,['init']);
 }});
 assert.throws(h.panel,e=>e===h.sent);assert.deepEqual(h.events,['init','panel']);
 assert.equal(vm.runInContext('bundledUsers',h.context),0);
 assert.throws(h.panel,e=>e===h.sent);assert.equal(h.calls.length,2);
});
test('bad package is rejected before optional browser storage initialization',()=>{
 const h=make({integration:true,missingClient:true});assert.throws(h.panel,/включён/);assert.deepEqual(h.calls,[]);
});
test('Tor source patch carries exactly the same complete native workspace module',()=>{
 const patch=fs.readFileSync(path.join(root,'browser/tor-browser/patches/0001-about-altnet.patch'),'utf8').replace(/\r\n/g,'\n');
 const marker='diff --git a/browser/components/abouttor/NativeWorkspaceShell.sys.mjs b/browser/components/abouttor/NativeWorkspaceShell.sys.mjs\n';
 const begin=patch.indexOf(marker);assert.ok(begin>=0);const end=patch.indexOf('diff --git ',begin+marker.length);
 assert.ok(end>begin);const lines=patch.slice(begin,end).split('\n');
 const hunk=lines.findIndex(line=>line.startsWith('@@ -0,0 '));assert.ok(hunk>=0);
 const body=lines.slice(hunk+1,-1);assert.ok(body.every(line=>line.startsWith('+')));
 assert.equal(body.map(line=>line.slice(1)).join('\n')+'\n',source);
 assert.equal(lines[hunk],`@@ -0,0 +1,${body.length} @@`);
});
