/* Isolated ordering model. No real secrets, cryptography, IPC or product wiring. */
export function createTorSecretTable({db,verify,stopNetwork}) {
  if(!db || ![verify,stopNetwork].every(fn=>typeof fn==='function'))throw Error('unavailable');
  let epoch=0,pending=0,poisoned=false,failures=0;
  const leases=new Map();
  function read(){return db.readAccount();}
  async function close(){
    epoch++;leases.clear();pending++;const seen=failures;
    try {await stopNetwork();}
    catch {poisoned=true;failures++;throw Error('network stop not confirmed');}
    finally {pending--;}
    if(!pending && failures===seen)poisoned=false;
  }
  async function unlock(password){
    if(pending||poisoned)return null;
    const row=read(),start=epoch;if(!row || !(await verify(row.vault,password)))return null;
    const now=read();if(pending||poisoned||epoch!==start||!now||now.revision!==row.revision||now.vault!==row.vault)return null;
    const token=Object.freeze({});leases.set(token,{revision:row.revision,vault:row.vault,epoch:start});return token;
  }
  // Every existing account mutation funnels through this async handler.
  async function oldPut(expected,next){
    await close(); // Failure means no transaction and no acknowledgement.
    if(pending||poisoned)throw Error('network stop not confirmed');
    return db.transaction(()=>{
      const current=db.readAccount();
      if((current?.revision??0)!==expected || next.revision!==expected+1)return false;
      db.writeAccount(next);
      // Preserve the previous encrypted secret; it is inaccessible until a
      // separately designed, verified rebind or recovery operation succeeds.
      return true;
    });
  }
  function saveSecret(token,opaque){
    const lease=leases.get(token);
    if(!lease||pending||poisoned||lease.epoch!==epoch||typeof opaque!=='string')throw Error('locked');
    return db.transaction(()=>{
      const row=read();
      if(!row||row.revision!==lease.revision||row.vault!==lease.vault)throw Error('stale vault');
      db.writeSecret({revision:row.revision,vault:row.vault,opaque});return true;
    });
  }
  function readSecret(token){
    const lease=leases.get(token);
    if(!lease||pending||poisoned||lease.epoch!==epoch)throw Error('locked');
    return db.transaction(()=>{
      const row=read(),secret=db.readSecret();
      if(!row||row.revision!==lease.revision||row.vault!==lease.vault)throw Error('stale vault');
      return secret && secret.revision===row.revision && secret.vault===row.vault ? secret.opaque : null;
    });
  }
  return Object.freeze({read,unlock,lock:close,oldPut,saveSecret,readSecret});
}
