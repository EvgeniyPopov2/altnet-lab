/* Test-only ownership of asynchronous child launch; not connected to Gecko,
 * Tor, profiles or product IPC. openOwned is privileged, launches a fixed
 * trusted test process, and must return its *actual* process/pipe handle.
 */
import {createTestTorChildControl} from './TorChildControl.experimental.mjs';

export function createTestTorChildOwner({openOwned,timeoutMs=1000,timers=globalThis}){
  if(typeof openOwned!=='function'||!Number.isInteger(timeoutMs)||timeoutMs<50||timeoutMs>360000||
     typeof timers?.setTimeout!=='function'||typeof timers?.clearTimeout!=='function')throw Error('invalid owner');
  let state='idle',generation=0,opening=null,active=null,closing=null,cleanupFailed=false,cancelledClean=false;
  async function terminate(child){
    if(!child||typeof child.kill!=='function'||typeof child.wait!=='function')throw Error('child unavailable');
    child.kill();
    // wait must resolve only after the actual child exited and all its pipes
    // reached EOF; a killed child may legitimately have a nonzero exit code.
    const status=await child.wait(timeoutMs);
    if(status?.terminated!==true||status?.eof!==true)throw Error('child termination unconfirmed');
  }
  function bounded(promise){let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=timers.setTimeout(()=>reject(Error('owner timeout')),timeoutMs);})]).finally(()=>timers.clearTimeout(timer));}
  return Object.freeze({
    open(){
      if(state!=='idle')return Promise.reject(Error('owner unavailable'));
      state='opening';const issued=generation;
      // Register opening before invoking launcher: launcher can re-enter lock.
      opening=Promise.resolve().then(async()=>{
        if(state!=='opening'||generation!==issued){cancelledClean=true;throw Error('opening cancelled');}
        let child;
        try{child=await openOwned();}catch{cleanupFailed=true;throw Error('child creation unconfirmed');}
        if(state!=='opening'||generation!==issued){
          try{await terminate(child);cancelledClean=true;}catch{cleanupFailed=true;throw Error('late child closure unconfirmed');}
          throw Error('opening cancelled');
        }
        let controller;
        try{controller=await createTestTorChildControl({openOwned:()=>child,timeoutMs,timers});}
        catch{try{await terminate(child);}catch{cleanupFailed=true;}throw Error('child setup failed');}
        if(state!=='opening'||generation!==issued){
          try{await terminate(child);cancelledClean=true;}catch{cleanupFailed=true;throw Error('late child closure unconfirmed');}
          throw Error('opening cancelled');
        }
        active=controller;state='active';return true;
      });
      // If process creation never yields a handle, fail closed. The original
      // continuation is retained: any handle that arrives later is terminated.
      return bounded(opening).catch(error=>{
        if(state==='opening'&&generation===issued){state='failed';generation++;}
        throw error;
      });
    },
    send(...args){if(state!=='active'||!active)throw Error('owner unavailable');return active.send(...args);},
    lock(){
      if(closing)return closing;
      if(state==='closed')return Promise.resolve(true);
      if(state==='failed')return Promise.reject(Error('lock unconfirmed'));
      state='closing';generation++;
      closing=(async()=>{
        try{
          if(opening){try{await bounded(opening);}catch{if(cleanupFailed||!cancelledClean)throw Error('child closure unconfirmed');}}
          if(cleanupFailed)throw Error('child closure unconfirmed');
          if(active)await active.lock();
          state='closed';return true;
        }catch{state='failed';throw Error('lock unconfirmed');}
      })();
      return closing;
    },
  });
}
