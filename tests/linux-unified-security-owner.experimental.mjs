import assert from 'node:assert/strict';
import {createTestLinuxUnifiedOwner} from '../browser/tor-browser/native/LinuxUnifiedSecurityOwner.experimental.mjs';
const owner={},inner=1,defer=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
function setup(){
 let row={profile:'anon',panic:false,revision:0,sessionLocked:false},stops=[],writes=0,notices=0;
 const gate={lock(){const d=defer();stops.push(d);return d.promise;},async legacyPut(){writes++;return false;}};
 const lifecycle=createTestLinuxUnifiedOwner({owner,inner,gate,read:()=>({...row}),isOwner:(o,i)=>o===owner&&i===inner,
  stopOwned:()=>gate.lock(),notify:()=>{notices++;},commit:(old,next,guard)=>{if(!guard()||old.revision!==row.revision)return false;row={...next};return guard();}});
 lifecycle.registerWindow(owner,inner);
 return {lifecycle,stops,get row(){return row;},get writes(){return writes;},get notices(){return notices;}};
}
{
 const s=setup(),pending=s.lifecycle.legacyPut(owner,inner,1,{});assert.equal(s.stops.length,1);assert.equal(s.notices,1);assert.throws(()=>s.lifecycle.snapshot(owner,inner));
 s.stops[0].resolve();assert.equal(await pending,false);assert.equal(s.writes,1);assert.equal(s.row.sessionLocked,true);assert.equal(s.row.revision,1);
}
{
 const s=setup(),changing=s.lifecycle.change(owner,inner,0,{profile:'fast',panic:false});changing.catch(()=>{});
 const hiding=s.lifecycle.pagehide(owner,inner);hiding.catch(()=>{});assert.equal(s.stops.length,2);assert.throws(()=>s.lifecycle.snapshot(owner,inner));
 s.stops[0].resolve();s.stops[1].resolve();await assert.rejects(changing);await assert.rejects(hiding);assert.throws(()=>s.lifecycle.snapshot(owner,inner));
}
{
 const s=setup(),panic=s.lifecycle.change(owner,inner,0,{profile:'anon',panic:true});s.stops[0].resolve();const row=await panic;
 assert.equal(row.panic,true);assert.equal(row.sessionLocked,true);assert.equal(row.revision,1);
}
{
 let row={profile:'anon',panic:false,revision:0,sessionLocked:false},model,nested,writes=0,first=true;
 model=createTestLinuxUnifiedOwner({owner,inner,gate:{async lock(){},async legacyPut(){return true;}},read:()=>({...row}),isOwner:()=>true,stopOwned:async()=>{},notify:()=>{},
  commit:(old,next,guard)=>{if(first){first=false;nested=model.pagehide(owner,inner);nested.catch(()=>{});}if(!guard()||old.revision!==row.revision)return false;row={...next};writes++;return true;}});
 model.registerWindow(owner,inner);
 const firstChange=model.change(owner,inner,0,{profile:'fast',panic:false});await assert.rejects(firstChange);if(nested)await nested.catch(()=>{});
 assert.equal(writes,0);assert.equal(row.profile,'anon');assert.throws(()=>model.snapshot(owner,inner));
}
{
 let changes=0;const model=createTestLinuxUnifiedOwner({owner,inner,gate:{async lock(){throw Error('unconfirmed');},async legacyPut(){return true;}},
  read:()=>({profile:'anon',panic:false,revision:0,sessionLocked:false}),isOwner:()=>true,stopOwned:async()=>{},notify:()=>{},commit:()=>{changes++;return true;}});
 model.registerWindow(owner,inner);
 await assert.rejects(model.change(owner,inner,0,{profile:'fast',panic:false}));assert.equal(changes,0);assert.throws(()=>model.snapshot(owner,inner));
}
console.log('unified owner: legacy put, panic, pagehide, nested revoke and stop failure');
{
 const s=setup();let nested,triggered=false;
 const input=new Proxy({profile:'fast',panic:false},{ownKeys(target){if(!triggered){triggered=true;nested=s.lifecycle.pagehide(owner,inner);nested.catch(()=>{});}return Reflect.ownKeys(target);}});
 assert.throws(()=>s.lifecycle.change(owner,inner,0,input));assert.equal(s.stops.length,1);s.stops[0].resolve();await nested;
 assert.equal(s.row.profile,'anon');assert.equal(s.row.sessionLocked,true);
}
console.log('unified owner rejects reentry while reading requested context');
{
 const windowA={},windowB={},a=11,b=12;let row={profile:'anon',panic:false,revision:0,sessionLocked:false};const stopped=defer(),events=[];
 const shared=createTestLinuxUnifiedOwner({gate:{lock(o){events.push(o);return stopped.promise;},async legacyPut(){return false;}},
  read:()=>({...row}),isOwner:(o,i)=>(o===windowA&&i===a)||(o===windowB&&i===b),stopOwned:async()=>{},notify:()=>{},
  commit:(old,next,guard)=>{if(!guard()||row.revision!==old.revision)return false;row={...next};return guard();}});
 shared.registerWindow(windowA,a);shared.registerWindow(windowB,b);
 assert.equal(shared.snapshot(windowA,a).sessionLocked,false);assert.equal(shared.snapshot(windowB,b).sessionLocked,false);
 const write=shared.legacyPut(windowA,a,1,{});assert.equal(events[0],windowA);assert.throws(()=>shared.snapshot(windowB,b));
 stopped.resolve();assert.equal(await write,false);assert.equal(shared.snapshot(windowB,b).sessionLocked,true);
 assert.throws(()=>shared.snapshot({},99));await assert.rejects(shared.change(windowB,b,0,{profile:'fast',panic:false}));
}
console.log('two windows share immediate revoke and revision');
{
 const a={},b={},foreign={},stop=defer();let aliveA=true,aliveB=true,stops=0,row={profile:'anon',panic:false,revision:0,sessionLocked:false};
 const native=createTestLinuxUnifiedOwner({gate:{async lock(){throw Error('wrong path');},async legacyPut(){return false;}},
  isOwner:(w,i)=>(w===a&&i===1&&aliveA)||(w===b&&i===2&&aliveB),read:()=>({...row}),notify:()=>{},
  stopOwned:()=>{stops++;return stop.promise;},commit:(old,next,guard)=>{if(!guard()||old.revision!==row.revision)return false;row={...next};return guard();}});
 native.registerWindow(a,1);native.registerWindow(b,2);
 assert.equal(await native.closeWindow(foreign,9),false);assert.equal(stops,0);assert.equal(native.snapshot(b,2).sessionLocked,false);
 aliveA=false;assert.equal(await native.closeWindow(a,1),true);assert.equal(stops,0);assert.equal(native.snapshot(b,2).sessionLocked,false);
 aliveB=false;let settled=false;const closing=native.closeWindow(b,2).then(v=>{settled=true;return v;});
 assert.equal(stops,1);await Promise.resolve();assert.equal(settled,false);assert.throws(()=>native.registerWindow(foreign,9));
 stop.resolve();assert.equal(await closing,true);assert.equal(row.sessionLocked,true);assert.equal(row.revision,1);
}
{
 const a={};let alive=true,stops=0;
 const native=createTestLinuxUnifiedOwner({gate:{async lock(){},async legacyPut(){return false;}},isOwner:(w,i)=>w===a&&i===1&&alive,
  read:()=>({profile:'anon',panic:false,revision:0,sessionLocked:false}),notify:()=>{},stopOwned:async()=>{stops++;throw Error('unconfirmed');},commit:()=>true});
 native.registerWindow(a,1);alive=false;await assert.rejects(native.closeWindow(a,1));assert.equal(stops,1);assert.throws(()=>native.registerWindow({},2));
}
console.log('native destruction: foreign window ignored; last closed window waits for Tor');
