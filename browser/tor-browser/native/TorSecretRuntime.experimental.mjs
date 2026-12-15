/* Isolated native runtime contract, NOT connected to product IPC.
 * Dependencies must be constructed by trusted native code. In particular,
 * promptPassword must never be page supplied, currentContext must read native
 * state, and stopNetwork is supplied to the table, not by the page. Secret
 * bytes and table lease objects must never be returned through page IPC.
 * All native account writes must use this runtime before product use.
 */
const typedArrayPrototype=Object.getPrototypeOf(Uint8Array.prototype);
const byteBuffer=Object.getOwnPropertyDescriptor(typedArrayPrototype,'buffer').get;
const byteLength=Object.getOwnPropertyDescriptor(typedArrayPrototype,'length').get;
const byteKind=Object.getOwnPropertyDescriptor(typedArrayPrototype,Symbol.toStringTag).get;
const sharedLength=typeof SharedArrayBuffer==='undefined'?null:Object.getOwnPropertyDescriptor(SharedArrayBuffer.prototype,'byteLength').get;
const isShared=buffer=>{if(!sharedLength)return false;try{sharedLength.call(buffer);return true;}catch{return false;}};
const copyBytes=(bytes)=>{if(byteKind.call(bytes)!=='Uint8Array')throw Error('invalid secret');
  const buffer=byteBuffer.call(bytes),length=byteLength.call(bytes);
  if(!length||length>65536||isShared(buffer))throw Error('invalid secret');
  const copy=new Uint8Array(length);Uint8Array.prototype.set.call(copy,bytes);return copy;};
export function createTorSecretRuntime({table,isOwner,currentContext,promptPassword}) {
  if(!table || ![isOwner,currentContext,promptPassword].every(f=>typeof f==='function'))throw Error('runtime unavailable');
  let epoch=0,owners=new WeakMap();
  // РЎС‚Р°СЂС‹Р№ РІР»Р°РґРµР»РµС† РїРµСЂРµРґР°С‘С‚ С‚РѕР»СЊРєРѕ РїСЂРѕС„РёР»СЊ Рё РїР°РЅРёРєСѓ. РќРѕРІС‹Р№ РѕР±СЏР·Р°РЅ РїРµСЂРµРґР°С‚СЊ
  // РѕР±Р° РїРѕР»СЏ СЃРµР°РЅСЃР°. Р Р°Р·СЂРµС€РµРЅРёРµ РЅРµР»СЊР·СЏ РїРµСЂРµРЅРѕСЃРёС‚СЊ С‡РµСЂРµР· СЃРјРµРЅСѓ СЂРµРІРёР·РёРё.
  const revision=()=>{
    const context=currentContext();
    if(context?.profile!=='anon'||context.panic!==false)return null;
    if(!('sessionLocked' in context)&&!('revision' in context))return -1;
    if(context.sessionLocked!==false||!Number.isSafeInteger(context.revision)||context.revision<0)return null;
    return context.revision;
  };
  const valid=(owner,inner,expected)=>{const start=epoch;const allowed=owner!==null && (typeof owner==='object'||typeof owner==='function') &&
    Number.isSafeInteger(inner) && inner>0 && isOwner(owner,inner)===true &&
    expected!==null && revision()===expected;return allowed&&epoch===start;};
  const revoke=()=>{epoch++;owners=new WeakMap();};
  const lease=(owner,inner)=>{const entry=owners.get(owner);if(!entry||!valid(owner,inner,entry.revision)||entry.inner!==inner||entry.epoch!==epoch)throw Error('locked');return entry.token;};
  return Object.freeze({
    async lock(){revoke();await table.lock();},
    // Called by native lifecycle BEFORE acknowledging profile/panic/window changes.
    async contextChanged(){revoke();await table.lock();},
    async unlock(owner,inner){
      const expected=revision();
      if(!valid(owner,inner,expected))return false;
      // Changing the owner also closes the previous owner's active streams.
      // Do not open the password dialog or issue a new lease until they stop.
      revoke();const start=epoch;await table.lock();
      if(start!==epoch||!valid(owner,inner,expected))return false;
      const password=await promptPassword(owner,inner,'unlock');
      if(typeof password!=='string'||start!==epoch||!valid(owner,inner,expected))return false;
      const token=await table.unlock(password);
      if(!token||start!==epoch||!valid(owner,inner,expected))return false;
      owners.set(owner,{inner,token,epoch:start,revision:expected});return true;
    },
    // Test only: never return secrets, even to native callers. A future real
    // start must join an owned-process lifecycle barrier before obtaining them.
    async verifyStoredSecret(owner,inner){
      const token=lease(owner,inner),start=epoch,issued=owners.get(owner).revision;
      const password=await promptPassword(owner,inner,'read');
      if(typeof password!=='string'||start!==epoch||!valid(owner,inner,issued))throw Error('locked');
      const bytes=await table.read(token,password);
      try{if(start!==epoch||!valid(owner,inner,issued))throw Error('locked');return true;}
      finally{bytes.fill(0);}
    },
    // Privileged-only fixed consumer must not retain or export secret bytes.
    async inspectNativeSecret(owner,inner,consumer){
      if(typeof consumer!=='function')throw Error('invalid authority');
      const token=lease(owner,inner),start=epoch,issued=owners.get(owner).revision;
      const password=await promptPassword(owner,inner,'inspect');
      if(typeof password!=='string'||start!==epoch||!valid(owner,inner,issued))throw Error('locked');
      const bytes=await table.read(token,password);
      try {
        if(start!==epoch||!valid(owner,inner,issued))throw Error('locked');
        const result=await consumer(bytes,password);
        if(start!==epoch||!valid(owner,inner,issued))throw Error('locked');return result;
      } finally {bytes.fill(0);}
    },
    // Native-only handles; never expose through IPC or to website content.
    claimForNative(owner,inner){const token=lease(owner,inner),start=epoch,issued=owners.get(owner).revision;
      return Object.freeze({token,check:()=>{if(start!==epoch||!valid(owner,inner,issued)||lease(owner,inner)!==token)throw Error('locked');}});},
    async commitNativePrepared(owner,inner,claim,expected,next,password,authorize=()=>{}){
      if(!claim||typeof claim.check!=='function'||typeof authorize!=='function')throw Error('invalid authority');
      const issued=owners.get(owner)?.revision;claim.check();authorize();claim.check();revoke();const writeEpoch=epoch;
      return table.putAndRebind(claim.token,expected,next,password,password,phase=>{
        if(writeEpoch!==epoch||!valid(owner,inner,issued))throw Error('locked');authorize(phase);
      });
    },
    async commitNativeReputation(owner,inner,claim,expected,next,password,authorize=()=>{}){
      if(!claim||typeof claim.check!=='function'||typeof authorize!=='function')throw Error('invalid authority');
      claim.check();authorize();
      const result=await table.putReputation(claim.token,expected,next,password,phase=>{claim.check();authorize(phase);});
      claim.check();authorize('after');return result;
    },
    async replaceFromNative(owner,inner,bytes){
      const copy=copyBytes(bytes);
      try {
        const token=lease(owner,inner),start=epoch,issued=owners.get(owner).revision;
        const password=await promptPassword(owner,inner,'replace');
        if(typeof password!=='string'||start!==epoch||!valid(owner,inner,issued))throw Error('locked');
        // table.store revokes its leases before awaiting network shutdown.
        revoke();const writeEpoch=epoch;
        await table.store(token,password,copy,()=>{if(writeEpoch!==epoch||!valid(owner,inner,issued))throw Error('locked');});
      } finally {copy.fill(0);}
    },
    // Compatibility path for existing creation/recovery and legacy IPC writes.
    // When a secret exists table.oldPut fails closed and never changes the row.
    async legacyPut(expected,next,authorize){revoke();return table.oldPut(expected,next,authorize);},
  });
}
