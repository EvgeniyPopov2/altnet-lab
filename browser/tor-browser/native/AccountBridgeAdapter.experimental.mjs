/* Test-only adapter for the existing Windows and Linux account IPC shapes.
 * It must not be loaded by a product build. promptPassword is a privileged
 * native dialog, never a message field or a callback supplied by content.
 * Construction/recovery and lifecycle wiring are deliberately not implemented.
 */
export function createExperimentalAccountBridge({authority,read,promptPassword,isOwner}) {
  if(!authority || ![read,promptPassword,isOwner].every(x=>typeof x==='function'))throw Error('bridge unavailable');
  const tickets=new WeakMap();let generation=0;
  async function lock(){generation++;await authority.lock();}
  async function unlock(owner,inner){
    if(isOwner(owner,inner)!==true)return false;
    const started=generation;
    const password=await promptPassword(owner,inner);
    if(typeof password!=='string' || started!==generation)return false;
    const token=await authority.unlock(owner,inner,password);
    if(!token)return false;
    if(started!==generation){await lock();return false;}
    tickets.set(owner,{inner,token});return true;
  }
  function operation(owner,inner,op,expected,next){
    if(isOwner(owner,inner)!==true)throw Error('invalid owner');
    if(op==='read')return read();
    if(op!=='put')throw Error('unsupported account operation');
    const ticket=tickets.get(owner);
    if(!ticket || ticket.inner!==inner)throw Error('locked');
    return authority.write(owner,inner,ticket.token,expected,next);
  }
  return Object.freeze({
    unlock,lock,
    async context(profile,panic){generation++;await authority.setContext(profile,panic);},
    async pagehide(){await lock();},
    windows(owner,inner,{op,expected,next}){return operation(owner,inner,op,expected,next);},
    linux(owner,inner,changes){
      if(!Array.isArray(changes)||changes.length!==1 || changes[0]?.key!=='current')throw Error('bad account request');
      const {op,value}=changes[0];return [operation(owner,inner,op,value?.expected,value?.next)];
    },
  });
}
