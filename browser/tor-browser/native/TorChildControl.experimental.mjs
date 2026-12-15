/* Test-only stdio protocol for one native-owned child. No real Tor or Gecko
 * binding. openOwned is privileged and must launch a verified fixed binary;
 * content never supplies it, the child, commands, or a connection handle.
 */
export async function createTestTorChildControl({openOwned,timeoutMs=1000,timers=globalThis}) {
  if(typeof openOwned!=='function'||!Number.isInteger(timeoutMs)||timeoutMs<50||timeoutMs>360000||
     typeof timers?.setTimeout!=='function'||typeof timers?.clearTimeout!=='function')throw Error('invalid child');
  const child=await openOwned();
  if(!child||!['write','onData','onExit','kill','wait'].every(k=>typeof child[k]==='function'))throw Error('invalid child');
  let state='open',next=0,buffer='',closing=null,exited=false,closeAck=false,started=false;const pending=new Map();
  function fail(){
    if(state==='failed')return;state='failed';
    for(const job of pending.values()){timers.clearTimeout(job.timer);job.reject(Error('child unavailable'));}pending.clear();
    try{child.kill();}catch{}
  }
  child.onExit(()=>{exited=true;if(state!=='closed'&&!closeAck)fail();});
  child.onData(chunk=>{
    if(closeAck||typeof chunk!=='string'||chunk.length>4096){fail();return;}buffer+=chunk;
    if(buffer.length>8192){fail();return;}
    while(buffer.includes('\n')){
      const end=buffer.indexOf('\n'),raw=buffer.slice(0,end),line=raw.endsWith('\r')?raw.slice(0,-1):raw;buffer=buffer.slice(end+1);
      let value;try{value=JSON.parse(line);if(JSON.stringify(value)!==line)throw Error();}catch{fail();return;}
      if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join(',')!=='id,status'||
         !Number.isSafeInteger(value.id)||!['sent','cancelled','closed'].includes(value.status)){fail();return;}
      const job=pending.get(value.id);if(!job){fail();return;}pending.delete(value.id);timers.clearTimeout(job.timer);
      if(job.kind==='send') {
        if(value.status!=='sent'&&value.status!=='cancelled'){job.reject(Error('invalid reply'));fail();return;}
        if(value.status==='sent'&&state==='open')job.resolve(true);else job.reject(Error('send cancelled'));
      } else {
        if(value.status!=='closed'||state!=='closing'){job.reject(Error('invalid reply'));fail();return;}
        if(pending.size||buffer.length){job.reject(Error('extra child output'));fail();return;}
        closeAck=true;job.resolve(true);
      }
    }
  });
  function request(kind,payload){
    if(exited||next>=2147483647)throw Error('child unavailable');
    const id=++next;
    const result=new Promise((resolve,reject)=>{
      const timer=timers.setTimeout(()=>{pending.delete(id);reject(Error('child timeout'));fail();},timeoutMs);
      pending.set(id,{kind,resolve,reject,timer});
    });
    // Install the pending result before writing; write may synchronously fail.
    try{Promise.resolve(child.write(JSON.stringify({id,op:kind,...payload})+'\n')).catch(fail);}
    catch{fail();}
    return result;
  }
  return Object.freeze({
    send(wireId,delayMs=0){
      if(state!=='open'||started||typeof wireId!=='string'||!/^[a-f0-9]{64}$/.test(wireId)||!Number.isInteger(delayMs)||delayMs<0||delayMs>2000)throw Error('invalid send');
      if([...pending.values()].some(job=>job.kind==='send'))throw Error('send in progress');
      started=true;
      return request('send',{wireId,delayMs});
    },
    lock(){
      if(closing)return closing;
      if(state!=='open')return Promise.reject(Error('lock unconfirmed'));
      state='closing';
      closing=(async()=>{try{
        await request('lock',{});const status=await child.wait(timeoutMs);
        if(state!=='closing'||!closeAck||!exited||buffer.length||status?.terminated!==true||status?.eof!==true||status?.clean!==true)throw Error('child protocol failure');
        state='closed';return true;
      }catch{fail();try{await child.wait(timeoutMs);}catch{}throw Error('lock unconfirmed');}})();
      return closing;
    },
  });
}
