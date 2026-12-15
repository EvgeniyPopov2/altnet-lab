/* Test-only connection binding. All callbacks and the connection object must
 * be created by privileged native code; do not expose this API to content.
 * observedCertificate must be bound to the exact active TLS connection, not
 * supplied by its peer's wire message. This model does not itself send ACK.
 */
const hex=/^[a-f0-9]{64}$/;
const fields=['issuer','device','recipient','recipientDevice','onion','generation','issued','expires','certificate','senderCardHash','recipientCardHash','signatureHash'];
const snapshot=value=>JSON.stringify(fields.map(name=>value[name]));

export function createTestNativePeerBinding({isOwner,isConnectionCurrent,connectionSnapshot,inspectStoredIntro,observedCertificate,merge,clock,readSnapshot,onBindTimeout,bindTimeoutMs=5000,timers=globalThis}){
  if(![isOwner,isConnectionCurrent,connectionSnapshot,inspectStoredIntro,observedCertificate,merge,clock,readSnapshot,onBindTimeout,timers?.setTimeout,timers?.clearTimeout].every(f=>typeof f==='function')||
     !Number.isInteger(bindTimeoutMs)||bindTimeoutMs<50||bindTimeoutMs>30000)throw Error('binding unavailable');
  let generation=0,bindingPending=0;const active=new Map();
  const valid=(owner,inner,connection,start)=>{
    if(generation!==start||isOwner(owner,inner)!==true||generation!==start||isConnectionCurrent(connection)!==true)return false;
    return generation===start;
  };
  function check(owner,inner,connection,start){if(!valid(owner,inner,connection,start))throw Error('connection closed');}
  async function inspect(owner,inner,connection,issuer,device,start){
    check(owner,inner,connection,start);
    const intro=await inspectStoredIntro(owner,inner,issuer,device);check(owner,inner,connection,start);
    if(!intro||intro.issuer!==issuer||intro.device!==device||typeof intro.certificate!=='string'||
       !Number.isSafeInteger(intro.expires)||!Number.isSafeInteger(intro.generation)||intro.generation<1)throw Error('unverified peer');
    const time=clock();check(owner,inner,connection,start);if(!Number.isSafeInteger(time)||time<0||time>=intro.expires)throw Error('expired peer');
    // Both strings are canonical unpadded base64url encodings of the exact DER
    // bytes: one is signed in intro, the other comes from the live TLS socket.
    const observed=await observedCertificate(connection);check(owner,inner,connection,start);
    if(typeof observed!=='string'||observed.length>10923||observed!==intro.certificate||!/^[A-Za-z0-9_-]+$/.test(observed))throw Error('TLS pin mismatch');
    const after=clock();check(owner,inner,connection,start);if(!Number.isSafeInteger(after)||after<time||after>=intro.expires)throw Error('expired peer');
    return {expected:snapshot(intro),expires:intro.expires,lastClock:after};
  }
  return Object.freeze({
    invalidate(){generation++;active.clear();},
    release(owner,inner,token){const binding=active.get(token);
      if(!binding||binding.owner!==owner||binding.inner!==inner)throw Error('invalid peer');active.delete(token);},
    async bind(owner,inner,connection,issuer,device){
      if(!owner||!connection||!hex.test(issuer)||!hex.test(device)||active.size+bindingPending>=64)throw Error('invalid peer');
      bindingPending++;let abandoned=false,timer;
      const task=(async()=>{
        const start=generation,state=readSnapshot(owner,inner),socket=connectionSnapshot(connection);
        if(typeof socket!=='string'||!socket||socket.length>16384)throw Error('invalid connection');
        const intro=await inspect(owner,inner,connection,issuer,device,start);
        check(owner,inner,connection,start);if(abandoned||state!==readSnapshot(owner,inner)||socket!==connectionSnapshot(connection))throw Error('peer changed');check(owner,inner,connection,start);const token=Object.freeze({});
        active.set(token,{owner,inner,connection,issuer,device,start,state,socket,...intro});return token;
      })();
      // Keep the reservation until the underlying task settles. A stream of
      // permanently hung callbacks must not create unlimited orphan tasks.
      task.then(()=>{bindingPending--;},()=>{bindingPending--;});
      try{return await Promise.race([task,new Promise((_,reject)=>{timer=timers.setTimeout(()=>{
        abandoned=true;try{Promise.resolve(onBindTimeout(connection)).catch(()=>{});}catch{}reject(Error('binding timeout'));
      },bindTimeoutMs);})]);}finally{timers.clearTimeout(timer);}
    },
    async receive(owner,inner,token,wire){
      const binding=active.get(token);
      if(!binding||binding.owner!==owner||binding.inner!==inner)throw Error('invalid message');
      if(binding.receiving)throw Error('connection busy');binding.receiving=true;
      try {
      if(!wire||typeof wire!=='object'||Object.keys(wire).sort().join(',')!=='id,token')throw Error('invalid message');
      const descriptors=Object.getOwnPropertyDescriptors(wire);
      if(!['id','token'].every(key=>descriptors[key]&&Object.hasOwn(descriptors[key],'value')&&typeof descriptors[key].value==='string'))throw Error('invalid message');
      const id=descriptors.id.value,document=descriptors.token.value;
      if(!hex.test(id)||document.length>60000)throw Error('invalid message');
      const {connection,issuer,device,start,expected,expires,socket}=binding;
      const guard=()=>{check(owner,inner,connection,start);if(active.get(token)!==binding)throw Error('connection closed');
        if(connectionSnapshot(connection)!==socket)throw Error('connection changed');
        const time=clock();if(!Number.isSafeInteger(time)||time<binding.lastClock||time>=expires)throw Error('expired peer');binding.lastClock=time;
        check(owner,inner,connection,start);if(active.get(token)!==binding)throw Error('connection closed');};
      const beforeCommit=()=>{guard();if(readSnapshot(owner,inner)!==binding.state)throw Error('peer changed');guard();};
      guard();if((await inspect(owner,inner,connection,issuer,device,start)).expected!==expected)throw Error('peer changed');beforeCommit();
      // The merge verifies the original wire hash and the author's signature;
      // issuer/device come only from the verified native connection binding.
      const result=await merge(owner,inner,{id,token:document,sender:issuer,device},guard,beforeCommit);guard();
      if(!result||result.wireId!==id||typeof result.committed!=='boolean'||typeof result.state!=='string'||
         (!result.committed&&result.state!==binding.state)||readSnapshot(owner,inner)!==result.state)throw Error('invalid receipt');
      if((await inspect(owner,inner,connection,issuer,device,start)).expected!==expected||result.state!==readSnapshot(owner,inner))throw Error('peer changed');guard();
      binding.state=result.state;
      // The exact receipt is rechecked synchronously by the native owner at
      // the last point before it starts a write on this same connection.
      const state=result.state;
      return Object.freeze({wireId:id,committed:result.committed,checkBeforeAck(){
        guard();if(binding.state!==state||readSnapshot(owner,inner)!==state)throw Error('receipt changed');guard();
      }});
      } finally {binding.receiving=false;}
    },
  });
}
