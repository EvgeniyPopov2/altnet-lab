/* Privileged synthetic QA sender driver. The child owns Tor and mTLS; this
 * closure owns the signing result and sends its token only through child stdin.
 * No product profile, no trust in webpage input. */
import {prepareSyntheticSender} from './gecko-tor-sender-fixture.mjs';
const hex=/^[a-f0-9]{64}$/;
export function createSyntheticSenderDriver({child,recipientCard,recipientDevice,timers=globalThis,timeoutMs=350000}){
 if(!child||!['write','onData','onExit','wait','kill'].every(name=>typeof child[name]==='function')||
  typeof recipientCard!=='string'||typeof recipientDevice!=='string'||!Number.isInteger(timeoutMs)||timeoutMs<100||timeoutMs>360000)throw Error('invalid sender');
 let state='new',sequence=0,buffer='',pending=null,exited=false,peer,closeReply=false;
 function fail(){if(state==='failed')return;state='failed';if(pending){timers.clearTimeout(pending.timer);pending.reject(Error('sender failed'));pending=null;}try{child.kill();}catch{}}
 child.onExit(()=>{exited=true;if(!closeReply&&state!=='closed')fail();});
 child.onData(chunk=>{
  if(closeReply||typeof chunk!=='string'||chunk.length>70000){fail();return;}buffer+=chunk;if(buffer.length>140000){fail();return;}
  while(buffer.includes('\n')){
   const end=buffer.indexOf('\n'),raw=buffer.slice(0,end),line=raw.endsWith('\r')?raw.slice(0,-1):raw;buffer=buffer.slice(end+1);
   let value;try{value=JSON.parse(line);if(JSON.stringify(value)!==line)throw Error();}catch{fail();return;}
   if(!pending||value.id!==pending.id){fail();return;}
   const job=pending;pending=null;timers.clearTimeout(job.timer);const keys=Object.keys(value).sort().join(',');
   if(job.op==='identity'){
    if(keys!=='authPublic,certificate,id,status'||value.status!=='ready'||typeof value.certificate!=='string'||value.certificate.length>10923||!(/^[A-Za-z0-9_-]+$/).test(value.certificate)||!(/^[a-z2-7]{52}$/).test(value.authPublic)){job.reject(Error('invalid identity'));fail();return;}
   }else if(job.op==='connect'){
    if(keys!=='id,status'||value.status!=='connected'){job.reject(Error('invalid connection'));fail();return;}
   }else if(job.op==='send'){
    if(keys!=='id,status'||value.status!=='sent'){job.reject(Error('unconfirmed send'));fail();return;}
   }else if(job.op==='lock'){
    if(keys!=='id,status'||value.status!=='closed'||buffer.length){job.reject(Error('invalid close'));fail();return;}closeReply=true;
   }else {job.reject(Error('invalid reply'));fail();return;}
   job.resolve(value);
  }
 });
 function request(op,payload={}){
  if(pending||exited||sequence>=2147483647)throw Error('sender unavailable');const id=++sequence;
  const result=new Promise((resolve,reject)=>{const timer=timers.setTimeout(()=>{if(pending?.id===id)pending=null;reject(Error('timeout'));fail();},timeoutMs);pending={id,op,resolve,reject,timer};});
  try{Promise.resolve(child.write(JSON.stringify({id,op,...payload})+'\n')).catch(fail);}catch{fail();}return result;
 }
 return Object.freeze({
  async prepare(){
   if(state!=='new')throw Error('sender unavailable');state='preparing';
   try{const id=await request('identity');peer=await prepareSyntheticSender(recipientCard,recipientDevice,id.certificate);
    if(state!=='preparing')throw Error('sender closed');state='prepared';
    // token and all signing secrets stay in this privileged Gecko process.
    return Object.freeze({card:peer.card,intro:peer.intro,issuer:peer.issuer,device:peer.device,wireId:peer.wireId,certificate:id.certificate,authPublic:id.authPublic});
   }catch(error){fail();throw error;}
  },
  async connect(onion,serverDER){
   if(state!=='prepared'||typeof onion!=='string'||!(/^[a-z2-7]{56}\.onion$/).test(onion)||typeof serverDER!=='string'||serverDER.length>10923||!(/^[A-Za-z0-9_-]+$/).test(serverDER))throw Error('invalid endpoint');
   state='connecting';try{await request('connect',{onion,serverDER});if(state!=='connecting')throw Error('sender closed');state='connected';return true;}catch(error){fail();throw error;}
  },
  async send(){
   if(state!=='connected'||!peer||!hex.test(peer.wireId))throw Error('sender unavailable');state='sending';
   try{await request('send',{wireId:peer.wireId,token:peer.token});if(state!=='sending')throw Error('sender closed');state='sent';peer=null;return true;}catch(error){peer=null;fail();throw error;}
  },
  async lock(){
   if(!['prepared','connected','sent'].includes(state))throw Error('lock unconfirmed');state='closing';peer=null;
   try{await request('lock');const status=await child.wait(timeoutMs);if(state!=='closing'||!exited||!closeReply||buffer.length||status?.terminated!==true||status?.eof!==true||status?.clean!==true)throw Error('lock unconfirmed');state='closed';return true;}
   catch(error){fail();throw error;}
  }
 });
}
