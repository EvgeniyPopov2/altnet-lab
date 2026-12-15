/* Test-only owner: all profile changes, legacy account writes, lock and
 * pagehide must enter here. Native gate itself must NOT be exposed elsewhere.
 * commit(old,next,guard) is synchronous, atomic, checks exact old fields and
 * calls guard immediately before commit. No product wiring or migration. */
export function createTestLinuxUnifiedOwner({gate,read,commit,isOwner,notify,stopOwned}){
 if(!gate||typeof gate.lock!=='function'||typeof gate.legacyPut!=='function'||
    ![read,commit,isOwner,notify,stopOwned].every(f=>typeof f==='function'))throw Error('owner unavailable');
 let epoch=0,pending=0,poisoned=false;const windows=new Map();
 const owns=(owner,inner)=>!!owner&&(typeof owner==='object'||typeof owner==='function')&&Number.isSafeInteger(inner)&&inner>0&&windows.get(owner)===inner&&isOwner(owner,inner)===true;
 function row(){
  const value=read();if(!value||typeof value!=='object'||Array.isArray(value))throw Error('invalid state');
  const d=Object.getOwnPropertyDescriptors(value),keys=Object.keys(d);
  if(keys.sort().join(',')!=='panic,profile,revision,sessionLocked'||Object.values(d).some(x=>!('value' in x))||
   !['anon','fast'].includes(d.profile.value)||typeof d.panic.value!=='boolean'||typeof d.sessionLocked.value!=='boolean'||
   !Number.isSafeInteger(d.revision.value)||d.revision.value<0)throw Error('invalid state');
  return Object.freeze({profile:d.profile.value,panic:d.panic.value,revision:d.revision.value,sessionLocked:d.sessionLocked.value});
 }
 function snapshot(owner,inner){const issued=epoch;if(pending||poisoned||!owns(owner,inner)||epoch!==issued||pending)throw Error('locked');const value=row();if(pending||poisoned||!owns(owner,inner)||epoch!==issued||pending)throw Error('locked');return value;}
 function startStop(owner,inner){
  const before=epoch;if(poisoned||!owns(owner,inner)||epoch!==before)throw Error('owner unavailable');const issued=++epoch;pending++;
  let stop;try{stop=Promise.resolve(gate.lock(owner,inner));}catch{poisoned=true;pending--;throw Error('stop unconfirmed');}
  // Native revocation above starts synchronously, before any UI notification.
  try{notify();}catch{};
  return {issued,stop};
 }
 async function transition(owner,inner,expected,profile,panic){
  const old=snapshot(owner,inner);if(!Number.isSafeInteger(expected)||expected!==old.revision||old.revision===Number.MAX_SAFE_INTEGER||
    !['anon','fast'].includes(profile)||typeof panic!=='boolean')throw Error('invalid state');
  const {issued,stop}=startStop(owner,inner);
  try{
   await stop;const guard=()=>!poisoned&&epoch===issued&&owns(owner,inner)&&epoch===issued&&!poisoned;
   if(!guard())throw Error('locked');
   const next=Object.freeze({profile,panic,revision:old.revision+1,sessionLocked:true});
   if(commit(old,next,guard)!==true||!guard())throw Error('state changed');return next;
  }catch(error){poisoned=true;throw error;}finally{pending--;}
 }
 async function forceLock(owner,inner){
  const before=epoch;if(!owns(owner,inner)||epoch!==before)throw Error('owner unavailable');
  // Even an already-poisoned owner must try to stop its child again, while
  // still refusing to report successful lock without a fresh authority.
  if(poisoned){try{await gate.lock(owner,inner);}catch{}throw Error('owner unavailable');}
  const {issued,stop}=startStop(owner,inner);
  try{
   // Stop even if persistent state is corrupt or unreadable: lock failure
   // must not leave the owned network running merely because SQLite failed.
   const old=row();if(epoch!==issued||old.revision===Number.MAX_SAFE_INTEGER)throw Error('state changed');
   await stop;const guard=()=>!poisoned&&epoch===issued&&owns(owner,inner)&&epoch===issued&&!poisoned;
   if(!guard())throw Error('locked');
   const next=Object.freeze({...old,revision:old.revision+1,sessionLocked:true});
   if(commit(old,next,guard)!==true||!guard())throw Error('state changed');return true;
  }catch(error){poisoned=true;try{await stop;}catch{}throw error;}finally{pending--;}
 }
 // Native-only destruction notification: the object/inner pair must have
 // been registered while valid. This path does not trust a page message.
 async function closeWindow(owner,inner){
  if(!owner||!Number.isSafeInteger(inner)||inner<1||windows.get(owner)!==inner)return false;
  windows.delete(owner);epoch++;
  if(windows.size)return true;
  const issued=epoch;pending++;let prior;
  try{prior=row();}catch{poisoned=true;}
  let stopping;try{stopping=Promise.resolve(stopOwned());}catch{pending--;poisoned=true;throw Error('stop unconfirmed');}
  try{notify();}catch{}
  try{
   await stopping;
   const guard=()=>!poisoned&&epoch===issued&&windows.size===0;
   if(!prior||prior.revision===Number.MAX_SAFE_INTEGER||!guard())throw Error('locked');
   const next=Object.freeze({...prior,revision:prior.revision+1,sessionLocked:true});
   if(commit(prior,next,guard)!==true||!guard())throw Error('state changed');return true;
  }catch(error){poisoned=true;throw error;}finally{pending--;}
 }
 return Object.freeze({
  registerWindow(owner,inner){
   const issued=epoch;if(pending||poisoned||!owner||(typeof owner!=='object'&&typeof owner!=='function')||!Number.isSafeInteger(inner)||inner<1||windows.has(owner)||
     isOwner(owner,inner)!==true||epoch!==issued||pending||poisoned||windows.has(owner))throw Error('owner unavailable');
   windows.set(owner,inner);
  },
  closeWindow,
  snapshot,
  change(owner,inner,expected,desired){
   const issued=epoch;if(pending||poisoned)throw Error('locked');
   if(!desired||Object.getPrototypeOf(desired)!==Object.prototype||Object.keys(desired).sort().join(',')!=='panic,profile')throw Error('invalid state');
   const d=Object.getOwnPropertyDescriptors(desired);if(!d.profile||!d.panic||!('value' in d.profile)||!('value' in d.panic))throw Error('invalid state');
   if(pending||poisoned||epoch!==issued)throw Error('locked');
   return transition(owner,inner,expected,d.profile.value,d.panic.value);
  },
  lock:forceLock,
  pagehide:forceLock,
  async legacyPut(owner,inner,expected,next){
   const current=snapshot(owner,inner);await transition(owner,inner,current.revision,current.profile,current.panic);const issued=epoch;
   if(poisoned||pending||epoch!==issued||!owns(owner,inner)||epoch!==issued||pending||poisoned)throw Error('locked');
   const result=await gate.legacyPut(owner,inner,expected,next);
   if(poisoned||pending||epoch!==issued||!owns(owner,inner)||epoch!==issued||pending||poisoned)throw Error('locked');return result;
  },
 });
}
