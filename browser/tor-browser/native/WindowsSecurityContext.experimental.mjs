/* Test-only authority for a future Windows panel. Not wired to real IPC.
 * UI reads and writes must both use this authority; localStorage is not an
 * input. read and compareAndSet must be synchronous native operations, and
 * compareAndSet must atomically test the exact previous row and guard.
 */
export function createWindowsSecurityContext({read,compareAndSet,stopTor,isOwner}) {
  if(![read,compareAndSet,stopTor,isOwner].every(f=>typeof f==='function'))throw Error('unavailable');
  let epoch=0,pending=false,closed=false;
  function validRow(row) {
    return row && Object.getPrototypeOf(row)===Object.prototype &&
      Object.keys(row).sort().join(',')==='panic,profile,revision,sessionLocked' &&
      (row.profile==='fast'||row.profile==='anon') && typeof row.panic==='boolean' &&
      typeof row.sessionLocked==='boolean' && Number.isSafeInteger(row.revision) && row.revision>=0;
  }
  function allowed(owner,inner) {
    return !closed && owner!==null && (typeof owner==='object'||typeof owner==='function') &&
      Number.isSafeInteger(inner) && inner>0 && isOwner(owner,inner)===true;
  }
  function snapshot(owner,inner) {
    if(!allowed(owner,inner)||pending)throw Error('locked');
    const row=read();if(!validRow(row))throw Error('unavailable');
    return Object.freeze({profile:row.profile,panic:row.panic,revision:row.revision,sessionLocked:row.sessionLocked});
  }
  return Object.freeze({
    snapshot,
    // The owner discards all leases before awaiting this barrier. Failed or
    // stale updates never tell the UI that a new profile has been applied.
    async change(owner,inner,expectedRevision,desired) {
      if(!allowed(owner,inner)||pending)throw Error('invalid context');
      const old=snapshot(owner,inner);
      // Check the client's snapshot before stopping or changing anything.
      // CAS below also catches changes after this point and before commit.
      if(!Number.isSafeInteger(expectedRevision) || expectedRevision!==old.revision)throw Error('stale revision');
      if(old.revision===Number.MAX_SAFE_INTEGER)throw Error('revision exhausted');
      pending=true;const generation=++epoch;
      try {
        // Set pending before examining untrusted values so a proxy trap cannot
        // re-enter change. Reject accessors and snapshot primitives before any
        // asynchronous work; later mutations cannot affect the decision.
        if(!desired || Object.getPrototypeOf(desired)!==Object.prototype ||
           Object.keys(desired).sort().join(',')!=='panic,profile')throw Error('invalid context');
        const descriptors=Object.getOwnPropertyDescriptors(desired);
        if(!descriptors.profile || !descriptors.panic || !('value' in descriptors.profile) ||
           !('value' in descriptors.panic))throw Error('invalid context');
        const desiredProfile=descriptors.profile.value,desiredPanic=descriptors.panic.value;
        if(!['fast','anon'].includes(desiredProfile)||typeof desiredPanic!=='boolean')throw Error('invalid context');
        await stopTor();
        const guard=()=>!closed && generation===epoch && allowed(owner,inner);
        if(!guard())throw Error('locked');
        const next={profile:desiredProfile,panic:desiredPanic,revision:old.revision+1,sessionLocked:true};
        if(compareAndSet(old,next,guard)!==true)throw Error('state changed');
        if(!guard())throw Error('locked');
        return Object.freeze({...next});
      } catch(error) {
        // A failed shutdown or an uncertain commit must never re-enable a
        // route. Only a fresh owner, after an independently verified shutdown,
        // may construct another authority from persistent state.
        closed=true;epoch++;throw error;
      } finally {pending=false;}
    },
    // Also called for lock, pagehide and when the owner process disappears.
    revoke(){closed=true;epoch++;},
    close(){closed=true;epoch++;},
  });
}
