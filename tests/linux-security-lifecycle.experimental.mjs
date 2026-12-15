import assert from 'node:assert/strict';
import {createTestLinuxSecurityLifecycle} from '../browser/tor-browser/native/LinuxSecurityLifecycle.experimental.mjs';
const owner={},inner=1;let row={profile:'anon',panic:false,revision:0,sessionLocked:false},resolveStop;
let hold=new Promise(r=>resolveStop=r),stops=0,commits=0;
const life=createTestLinuxSecurityLifecycle({owner,inner,isOwner:(o,i)=>o===owner&&i===inner,read:()=>({...row}),
 gate:{async lock(){stops++;await hold;}},compareAndSet:(old,next,guard)=>{if(!guard()||JSON.stringify(row)!==JSON.stringify(old))return false;row={...next};commits++;return guard();}});
const change=life.change(0,{profile:'fast',panic:false});assert.equal(stops,1);assert.throws(()=>life.snapshot());assert.equal(commits,0);
resolveStop();const done=await change;assert.equal(done.profile,'fast');assert.equal(done.sessionLocked,true);assert.equal(done.revision,1);
await assert.rejects(life.change(0,{profile:'anon',panic:false}));assert.equal(commits,1);
console.log('Linux lifecycle awaits native gate and keeps session locked');
{
 let current={profile:'anon',panic:false,revision:0,sessionLocked:false},writes=0,instance,nested;
 instance=createTestLinuxSecurityLifecycle({owner,inner,isOwner:()=>true,read:()=>({...current}),gate:{async lock(){}},
  compareAndSet:(_old,next,guard)=>{nested=instance.lock();nested.catch(()=>{});if(!guard())return false;current={...next};writes++;return true;}});
 await assert.rejects(instance.change(0,{profile:'fast',panic:false}));await nested;
 assert.equal(writes,0);assert.equal(current.profile,'anon');assert.throws(()=>instance.snapshot());
}
{
 let writes=0;const broken=createTestLinuxSecurityLifecycle({owner,inner,isOwner:()=>true,
  read:()=>({profile:'anon',panic:false,revision:0,sessionLocked:false}),gate:{async lock(){throw Error('unconfirmed stop');}},
  compareAndSet:()=>{writes++;return true;}});
 await assert.rejects(broken.change(0,{profile:'fast',panic:false}));assert.equal(writes,0);assert.throws(()=>broken.snapshot());
}
console.log('Linux lifecycle rejects reentrant revoke and unconfirmed stop');
