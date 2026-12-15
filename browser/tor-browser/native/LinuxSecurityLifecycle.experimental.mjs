/* Privileged, isolated Linux lifecycle composition. Not wired to product IPC.
 * Owner/inner and callbacks must come from native, never from a web page.
 * compareAndSet must atomically write profile/panic/sessionLocked/revision in
 * the same trusted transaction as the profile's native settings and must call
 * guard immediately before commit. No registration/recovery/updates here.
 */
import {createWindowsSecurityContext} from './WindowsSecurityContext.experimental.mjs';
export function createTestLinuxSecurityLifecycle({owner,inner,gate,read,compareAndSet,isOwner}){
 if(!gate||typeof gate.lock!=='function'||![read,compareAndSet,isOwner].every(f=>typeof f==='function')||
  !owner||!Number.isSafeInteger(inner)||inner<1)throw Error('unavailable');
 const authority=createWindowsSecurityContext({read,compareAndSet,isOwner,
  stopTor:async()=>{await gate.lock(owner,inner);}});
 return Object.freeze({
  snapshot(){return authority.snapshot(owner,inner);},
  change(expectedRevision,desired){return authority.change(owner,inner,expectedRevision,desired);},
  async lock(){authority.revoke();await gate.lock(owner,inner);return true;},
  close(){authority.close();},
 });
}
