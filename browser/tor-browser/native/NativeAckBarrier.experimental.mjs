/* Test-only lifetime model. No real Tor, subprocess, IPC or product wiring.
 * Dependencies must belong to native code and the actual connection. Closing
 * must close every owned stream; startWrite must observe signal cancellation.
 * No ACK authorisation can be handed to page content.
 */
export function createNativeAckBarrier({wireId,isCurrent,startWrite,closeConnection}) {
  if(typeof wireId!=='string'||!/^[a-f0-9]{64}$/.test(wireId)||
      ![isCurrent,startWrite,closeConnection].every(f=>typeof f==='function'))throw Error('invalid owner');
  let state='open',generation=0,closing=null,started=false;const pending=new Set(),controller=new AbortController();
  function lock(){
      if(closing)return closing;
      let resolveClosing,rejectClosing;
      closing=new Promise((resolve,reject)=>{resolveClosing=resolve;rejectClosing=reject;});
      state='closing';generation++;controller.abort();
      // No new send can register after state changes. A failed or hung close
      // never becomes a successful lock acknowledgement.
      const writes=[...pending];
      void (async()=>{
        const results=await Promise.allSettled([Promise.resolve().then(()=>closeConnection()),...writes]);
        if(results.some(item=>item.status==='rejected')){state='failed';throw Error('connection closure unconfirmed');}
        state='closed';
      })().then(resolveClosing,rejectClosing);
      return closing;
  }
  return Object.freeze({
    async send(){
      try {if(state!=='open'||started||isCurrent()!==true)throw Error('connection closed');}
      catch(error){void lock().catch(()=>{});throw error;}
      started=true;const start=generation;let settled;
      // Register before invoking native write: it may synchronously request lock.
      const completion=new Promise(resolve=>{settled=resolve;});pending.add(completion);
      try {
        if(state!=='open'||generation!==start||isCurrent()!==true)throw Error('connection closed');
        await startWrite(wireId,controller.signal);
        if(state!=='open'||generation!==start||isCurrent()!==true)throw Error('connection closed');
        return true;
      } catch(error) {
        // A partial frame cannot be withdrawn. Do not retry on this stream;
        // request closure and let a later connection retry the delivery.
        void lock().catch(()=>{});throw error;
      } finally {pending.delete(completion);settled();}
    },
    lock,
  });
}
