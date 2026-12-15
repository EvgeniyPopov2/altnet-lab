/* Test-only duplex owner for one Python-owned loopback mTLS connection.
 * No Tor/product IPC. child, bind, commit and ownerCurrent are privileged
 * dependencies, never supplied by content or the incoming wire message.
 * The child must bind its random lease to its exact TLS writer.
 */
const hex=/^[a-f0-9]{64}$/;
export function createTestDuplexLease({child,bind,commit,ownerCurrent,invalidate,onTerminated=()=>{},timeoutMs=5000,timers=globalThis,allowQaInjection=false,requireAckGuard=false}){
  if(!child||!['write','onData','onExit','kill','wait'].every(k=>typeof child[k]==='function')||
    ![bind,commit,ownerCurrent,invalidate,onTerminated,timers?.setTimeout,timers?.clearTimeout].every(f=>typeof f==='function')||
    !Number.isInteger(timeoutMs)||timeoutMs<100||timeoutMs>360000)throw Error('owner unavailable');
  if(typeof allowQaInjection!=='boolean'||typeof requireAckGuard!=='boolean')throw Error('owner unavailable');
  let state='new',generation=0,sequence=0,buffer='',exited=false,closeAck=false,connection=null,binding=null,closing=null,received=false,injected=false,api;
  let resolveReceipt,rejectReceipt;
  const receipt=new Promise((resolve,reject)=>{resolveReceipt=resolve;rejectReceipt=reject;});receipt.catch(()=>{});
  const pending=new Map(),work=new Set();let invalidation=Promise.resolve();
  function revoke(){generation++;if(connection)connection.active=false;rejectReceipt(Error('connection closed'));
    let result;try{result=Promise.resolve(invalidate());}catch{result=Promise.reject(Error('native revoke failed'));}
    invalidation=Promise.all([invalidation,result]);invalidation.catch(()=>{});
  }
  function fail(){if(state==='failed')return;state='failed';revoke();rejectReceipt(Error('connection closed'));
    for(const job of pending.values()){timers.clearTimeout(job.timer);job.reject(Error('child unavailable'));}pending.clear();try{child.kill();}catch{}}
  child.onExit(()=>{exited=true;if(state!=='closed'&&!closeAck)fail();});
  child.onData(chunk=>{
    if(closeAck||typeof chunk!=='string'||chunk.length>80000){fail();return;}buffer+=chunk;if(buffer.length>160000){fail();return;}
    while(buffer.includes('\n')){
      const end=buffer.indexOf('\n'),raw=buffer.slice(0,end),line=raw.endsWith('\r')?raw.slice(0,-1):raw;buffer=buffer.slice(end+1);
      if(line.length>80000){fail();return;}
      let value;try{value=JSON.parse(line);if(JSON.stringify(value)!==line)throw Error();}catch{fail();return;}
      if(value?.event==='revoked'){
        if(Object.keys(value).sort().join(',')!=='event,generation,lease'||!connection||value.lease!==connection.lease||value.generation!==connection.generation){fail();return;}
        fail();return;
      }
      if(value?.event==='received'){
        if(Object.keys(value).sort().join(',')!=='event,generation,id,lease,peerDER,token'||!connection||state!=='ready'||
          value.lease!==connection.lease||value.generation!==connection.generation||value.peerDER!==connection.certificate||
          typeof value.id!=='string'||!hex.test(value.id)||typeof value.token!=='string'||value.token.length>60000){fail();return;}
        try{Promise.resolve(api.receive({id:value.id,token:value.token})).then(resolveReceipt,()=>{rejectReceipt(Error('receipt unavailable'));if(state!=='closing')fail();});}
        catch{fail();}continue;
      }
      if(!value||typeof value!=='object'||Array.isArray(value)||!Number.isSafeInteger(value.id)){fail();return;}
      const job=pending.get(value.id);if(!job){fail();return;}pending.delete(value.id);timers.clearTimeout(job.timer);
      const keys=Object.keys(value).sort().join(',');
      if(job.kind==='open'){
        if(keys==='id,status'&&value.status==='cancelled'&&state==='closing'){job.reject(Error('open cancelled'));continue;}
        if(keys!=='fixtureDER,generation,id,lease,peerDER,status'||value.status!=='ready'||!hex.test(value.lease)||value.generation!==1||
          typeof value.peerDER!=='string'||value.peerDER.length>10923||!/^[A-Za-z0-9_-]+$/.test(value.peerDER)||value.fixtureDER!==value.peerDER){job.reject(Error('invalid peer'));fail();return;}
        job.resolve(value);
      } else if(job.kind==='ack'){
        if(keys!=='id,status'||!['sent','cancelled'].includes(value.status)){job.reject(Error('invalid reply'));fail();return;}
        if(value.status==='sent'&&state==='ready')job.resolve(true);else job.reject(Error('send cancelled'));
      } else if(job.kind==='inject'){
        if(keys!=='id,status'||value.status!=='inject-triggered'||state!=='ready'){job.reject(Error('invalid reply'));fail();return;}job.resolve(true);
      } else {
        if(keys!=='id,status'||value.status!=='closed'||state!=='closing'||pending.size||buffer.length){job.reject(Error('invalid reply'));fail();return;}
        closeAck=true;job.resolve(true);
      }
    }
  });
  function request(kind,payload={}){
    if(exited||sequence>=2147483647)throw Error('child unavailable');const id=++sequence;
    const result=new Promise((resolve,reject)=>{const timer=timers.setTimeout(()=>{pending.delete(id);reject(Error('timeout'));fail();},timeoutMs);pending.set(id,{kind,resolve,reject,timer});});
    try{Promise.resolve(child.write(JSON.stringify({id,op:kind,...payload})+'\n')).catch(fail);}catch{fail();}
    return result;
  }
  function track(fn){let done;const promise=new Promise(resolve=>{done=resolve;});work.add(promise);
    return (async()=>{try{return await fn();}finally{work.delete(promise);done();}})();}
  async function bounded(promise){let timer;try{return await Promise.race([promise,new Promise((_,reject)=>{timer=timers.setTimeout(()=>reject(Error('timeout')),timeoutMs);})]);}finally{timers.clearTimeout(timer);}}
  function valid(start){
    if(generation!==start||state!=='ready'||connection?.active!==true||ownerCurrent()!==true)return false;
    return generation===start&&state==='ready'&&connection?.active===true;
  }
  api=Object.freeze({
    async open(){
      if(state!=='new')throw Error('owner unavailable');state='opening';const start=generation;
      try{if(ownerCurrent()!==true||state!=='opening'||generation!==start)throw Error('owner unavailable');}
      catch(error){if(state!=='closing')fail();throw error;}
      return track(async()=>{try{
        const reply=await request('open');if(state!=='opening'||generation!==start||ownerCurrent()!==true)throw Error('owner changed');
        connection={lease:reply.lease,generation:reply.generation,certificate:reply.peerDER,active:true};state='binding';
        const result=await bind(connection);if(state!=='binding'||generation!==start||ownerCurrent()!==true||!connection.active)throw Error('owner changed');
        if(!result||typeof result!=='object')throw Error('binding unavailable');binding=result;state='ready';return true;
      }catch(error){
        // A rejected peer binding can still be closed gracefully by the
        // owned child. Do not await here: lock also waits for this work item.
        if(state==='opening'||state==='binding')void api.lock().catch(()=>{});
        else if(state!=='closing')fail();
        throw error;
      }});
    },
    // Called only by the privileged transport event handler; the wire has no
    // sender/device fields. commit resolves only after its native CAS.
    receive(wire,delayMs=0){
      if(state!=='ready'||received)throw Error('invalid message');
      // Reserve before *any* operation on the input: Proxy traps may re-enter.
      received=true;const start=generation;let id,token;
      try {
        if(!wire||typeof wire!=='object'||Object.keys(wire).sort().join(',')!=='id,token'||
          !Number.isInteger(delayMs)||delayMs<0||delayMs>2000)throw Error('invalid message');
        const descriptors=Object.getOwnPropertyDescriptors(wire);
        if(!['id','token'].every(name=>descriptors[name]&&Object.hasOwn(descriptors[name],'value')&&typeof descriptors[name].value==='string'))throw Error('invalid message');
        id=descriptors.id.value;token=descriptors.token.value;if(!hex.test(id)||token.length>60000)throw Error('invalid message');
        if(!valid(start))throw Error('owner changed');
      }catch(error){if(state!=='closing')fail();throw error;}
      return track(async()=>{try{
        const result=await commit(binding,{id,token});
        if(!valid(start)||!result||result.wireId!==id||typeof result.committed!=='boolean')throw Error('unconfirmed commit');
        if(requireAckGuard&&typeof result.checkBeforeAck!=='function')throw Error('unconfirmed receipt');
        if(result.checkBeforeAck!==undefined){if(typeof result.checkBeforeAck!=='function')throw Error('unconfirmed receipt');result.checkBeforeAck();}
        if(!valid(start))throw Error('owner changed');
        const sent=await request('ack',{lease:connection.lease,generation:connection.generation,wireId:id,delayMs});
        if(!sent||!valid(start))throw Error('owner changed');return true;
      }catch(error){
        // A rejected receipt/commit must not send ACK. Ask the owned child to
        // close cleanly; do not await lock from within the tracked operation.
        if(state==='ready')void api.lock().catch(()=>{});
        else if(state!=='closing')fail();
        throw error;
      }});
    },
    injectForQa(wire){
      if(!allowQaInjection||state!=='ready'||received||injected)throw Error('invalid injection');injected=true;const start=generation;
      try {
        if(!wire||typeof wire!=='object'||Object.keys(wire).sort().join(',')!=='id,token')throw Error('invalid injection');
        const descriptors=Object.getOwnPropertyDescriptors(wire);
        if(!['id','token'].every(name=>descriptors[name]&&Object.hasOwn(descriptors[name],'value')&&typeof descriptors[name].value==='string'))throw Error('invalid injection');
        const id=descriptors.id.value,token=descriptors.token.value;if(!hex.test(id)||token.length>60000||!valid(start))throw Error('invalid injection');
        return request('inject',{wireId:id,token});
      }catch(error){if(state!=='closing')fail();throw error;}
    },
    waitForReceipt(){return receipt;},
    // Failure is not a successful lock. A new owner may be considered only
    // after its privileged supervisor separately verifies this cleanup.
    async joinAfterFailure(){
      if(state!=='failed')throw Error('cleanup unavailable');
      const [status]=await bounded(Promise.all([child.wait(timeoutMs),invalidation,...work]));
      if(status?.terminated!==true||status?.eof!==true)throw Error('cleanup unconfirmed');
      return Object.freeze({terminated:true,lockConfirmed:false});
    },
    lock(){
      if(closing)return closing;if(!['new','opening','binding','ready'].includes(state))return Promise.reject(Error('lock unconfirmed'));
      let resolveClosing,rejectClosing;closing=new Promise((resolve,reject)=>{resolveClosing=resolve;rejectClosing=reject;});
      state='closing';revoke();
      void (async()=>{try{
        await request('lock');const status=await child.wait(timeoutMs);
        if(state!=='closing'||!closeAck||!exited||buffer.length||status?.terminated!==true||status?.eof!==true||status?.clean!==true)throw Error('closure unconfirmed');
        await bounded(Promise.resolve().then(()=>onTerminated()));await bounded(Promise.all([...work,invalidation]));
        state='closed';resolveClosing(true);
      }catch{fail();try{await child.wait(timeoutMs);}catch{}rejectClosing(Error('lock unconfirmed'));}})();
      return closing;
    },
  });
  return api;
}
