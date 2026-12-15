import assert from 'node:assert/strict';
import {createWindowsSecurityContext} from '../browser/tor-browser/native/WindowsSecurityContext.experimental.mjs';

const owner={},other={},inner=5;
function fixture() {
  let row={profile:'anon',panic:false,revision:0,sessionLocked:false},owned=true,release;
  const gate=createWindowsSecurityContext({
    read:()=>({...row}),isOwner:(candidate,id)=>owned&&candidate===owner&&id===inner,
    stopTor:()=>new Promise(resolve=>{release=resolve;}),
    compareAndSet:(old,next,guard)=>{
      if(!guard()||JSON.stringify(row)!==JSON.stringify(old))return false;
      row={...next};return true;
    },
  });
  return {gate,release:()=>release(),row:()=>row,disown:()=>{owned=false;},race:()=>{row={profile:'fast',panic:true,revision:1,sessionLocked:true};}};
}
{
  const f=fixture();assert.deepEqual(f.gate.snapshot(owner,inner),f.row());
  assert.throws(()=>f.gate.snapshot(other,inner));
  const changed=f.gate.change(owner,inner,0,{profile:'fast',panic:false});
  assert.throws(()=>f.gate.snapshot(owner,inner));
  await assert.rejects(f.gate.change(owner,inner,0,{profile:'anon',panic:false}));
  f.release();assert.deepEqual(await changed,{profile:'fast',panic:false,revision:1,sessionLocked:true});
  f.gate.close();assert.throws(()=>f.gate.snapshot(owner,inner));
}
{
  const f=fixture(),cancelled=f.gate.change(owner,inner,0,{profile:'fast',panic:true});
  f.gate.revoke();f.release();await assert.rejects(cancelled);assert.equal(f.row().revision,0);
  assert.throws(()=>f.gate.snapshot(owner,inner));
}
{
  const f=fixture(),displaced=f.gate.change(owner,inner,0,{profile:'fast',panic:true});
  f.disown();f.release();await assert.rejects(displaced);assert.equal(f.row().revision,0);
  assert.throws(()=>f.gate.snapshot(owner,inner));
}
{
  const f=fixture(),raced=f.gate.change(owner,inner,0,{profile:'fast',panic:false});
  f.race();f.release();await assert.rejects(raced);
  assert.throws(()=>f.gate.snapshot(owner,inner));
}
{
  const f=fixture();f.race();
  await assert.rejects(f.gate.change(owner,inner,0,{profile:'anon',panic:false}));
  assert.deepEqual(f.row(),{profile:'fast',panic:true,revision:1,sessionLocked:true});
  assert.deepEqual(f.gate.snapshot(owner,inner),f.row());
}
console.log('Windows security-context authority: 5 guarded transitions passed (experimental only)');
