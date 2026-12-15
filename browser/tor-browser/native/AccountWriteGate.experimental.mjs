/* Experimental only: not wired into the live client or native IPC. */
/* `db` must be a privileged synchronous mozStorage connection, owned by this
 * event thread. No callback or page-supplied SQL can run inside `run`.
 * Account unlock authentication and trusted owner/inner lookup belong to the
 * native bridge. No gate may be exposed to untrusted site content.
 */
export function createAccountWriteGate(db) {
  if(!db || typeof db.executeSimpleSQL!=="function" || typeof db.createStatement!=="function")throw Error("gate unavailable");
  const active=new Map(),used=new Set();let profile=null,panic=true,busy=false,locked=true,waiters=[],closing=0;
  const ownerValid=(owner,inner)=>owner!==null && (typeof owner==="object" || typeof owner==="function") && Number.isSafeInteger(inner) && inner>0;
  const field=x=>typeof x==="string" && x.length<=8*1024*1024 && /^[\w-]+\.[\w-]*\.[\w-]+\.[\w-]+\.[\w-]+$/.test(x);
  function ticketValid(owner,inner,token) {const v=active.get(token);return ownerValid(owner,inner) && v?.owner===owner && v.inner===inner && profile==="anon" && !panic && !locked;}
  function idle(){if(busy)throw Error("write in progress");}
  // Аcknowledgement must wait even if a nested callback requests a lock while
  // SQLite is committing.  Revocation is immediate; success is reported only
  // after the in-flight transaction has completed or rolled back.
  function afterIdle(){return busy ? new Promise(resolve=>waiters.push(resolve)) : Promise.resolve();}
  function settled(){busy=false;const pending=waiters;waiters=[];for(const resolve of pending)resolve();}
  function acknowledgeAfterIdle(){closing++;return afterIdle().then(()=>{closing--;});}
  return Object.freeze({
    // Native invokes after verifying credentials; sites never receive this API.
    verifiedUnlock(owner,inner) {
      idle();if(closing || !ownerValid(owner,inner) || profile!=="anon" || panic || used.size>=4096)throw Error("gate unavailable");
      const token=Array.from(crypto.getRandomValues(new Uint8Array(32)),b=>b.toString(16).padStart(2,"0")).join("");
      if(used.has(token))throw Error("gate unavailable");used.add(token);locked=false;active.set(token,{owner,inner});return token;
    },
    close() {locked=true;active.clear();return acknowledgeAfterIdle();},
    // Native changes context synchronously before reporting panic/profile change.
    setContext(nextProfile,nextPanic) {
      if(!["anon","fast"].includes(nextProfile) || typeof nextPanic!=="boolean")throw Error("invalid context");
      const revoke=profile!==nextProfile || nextPanic || busy;
      if(revoke){locked=true;active.clear();}profile=nextProfile;panic=nextPanic;
      return revoke ? acknowledgeAfterIdle() : Promise.resolve();
    },
    run(owner,inner,token,expected,next) {
      idle();
      if(!ticketValid(owner,inner,token) || !Number.isSafeInteger(expected) || expected<0 ||
          !Number.isSafeInteger(next?.revision) || next.revision!==expected+1 || !field(next.vault) || !field(next.book) ||
          (next.reputation!==undefined && !field(next.reputation)))throw Error("gate closed");
      busy=true;let started=false;
      try {
        db.executeSimpleSQL("BEGIN IMMEDIATE");started=true;
        if(!ticketValid(owner,inner,token))throw Error("gate closed");
        const statement=db.createStatement(expected===0
          ? "INSERT OR IGNORE INTO account_v1(slot,revision,vault,book,reputation) VALUES (1,:revision,:vault,:book,:reputation)"
          : "UPDATE account_v1 SET revision=:revision,vault=:vault,book=:book,reputation=:reputation WHERE slot=1 AND revision=:expected");
        try {
          if(expected!==0)statement.params.expected=expected;
          statement.params.revision=next.revision;statement.params.vault=next.vault;statement.params.book=next.book;
          statement.params.reputation=next.reputation??null;statement.execute();
        } finally {statement.finalize();}
        const changed=db.affectedRows===1;
        if(!ticketValid(owner,inner,token))throw Error("gate closed");
        db.executeSimpleSQL("COMMIT");started=false;return changed;
      } catch(error) {
        if(started)try{db.executeSimpleSQL("ROLLBACK");}catch{/* preserve original failure */}
        throw error;
      } finally {settled();}
    }
  });
}
