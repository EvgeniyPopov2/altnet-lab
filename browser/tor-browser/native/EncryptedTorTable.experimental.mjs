/* Used by the privileged account module. Format pending independent review.
 * verify(vault,password) must be privileged, validate the entire vault and
 * return a stable, verified account identity string; page claims are forbidden.
 * db.transaction must be synchronous and roll back on every exception.
 */
// Предел всей зашифрованной книги. Один ввод через старый API по-прежнему
// ограничен 64 КиБ. В книге до 64 контактов, у каждого два конверта и очередь.
export const MAILBOX_BYTES=2*1024*1024;
const MAX_CIPHERTEXT=MAILBOX_BYTES+16;
const MAX_BASE64=4*Math.ceil(MAX_CIPHERTEXT/3);
const enc=new TextEncoder();
const typedArrayPrototype=Object.getPrototypeOf(Uint8Array.prototype);
const byteBuffer=Object.getOwnPropertyDescriptor(typedArrayPrototype,'buffer').get;
const byteLength=Object.getOwnPropertyDescriptor(typedArrayPrototype,'length').get;
const byteKind=Object.getOwnPropertyDescriptor(typedArrayPrototype,Symbol.toStringTag).get;
const sharedLength=typeof SharedArrayBuffer==='undefined'?null:Object.getOwnPropertyDescriptor(SharedArrayBuffer.prototype,'byteLength').get;
const isShared=buffer=>{if(!sharedLength)return false;try{sharedLength.call(buffer);return true;}catch{return false;}};
const copyBytes=(bytes,limit=65536)=>{if(byteKind.call(bytes)!=='Uint8Array')throw Error('invalid secret');
  const buffer=byteBuffer.call(bytes),length=byteLength.call(bytes);
  if(!length||length>limit||isShared(buffer))throw Error('invalid secret');
  const copy=new Uint8Array(length);Uint8Array.prototype.set.call(copy,bytes);return copy;};
let activeKdfs=0;
async function limited(work){
  if(activeKdfs>=2)throw Error('key derivation busy');activeKdfs++;
  try{return await work();}finally{activeKdfs--;}
}
function to64(bytes){
  let raw="";
  for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(raw);
}
function from64(text,length){
  if(typeof text!=='string'||text.length>(length===undefined?MAX_BASE64:4*Math.ceil(length/3))||!/^[A-Za-z0-9+/]*={0,2}$/.test(text))throw Error('invalid blob');
  const raw=atob(text),bytes=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
  if(to64(bytes)!==text||(length!==undefined&&bytes.length!==length))throw Error('invalid blob');return bytes;
}
const same=(a,b)=>a?.revision===b?.revision && a?.vault===b?.vault && a?.book===b?.book && a?.reputation===b?.reputation && a?.opaque===b?.opaque;
const sameAnchor=(a,b)=>a?.counter===b?.counter && a?.digest===b?.digest;
function accountSnapshot(next){
  if(!next||typeof next!=='object')throw Error('invalid account');
  const {revision,vault,book,reputation}=next;
  if(!Number.isSafeInteger(revision)||revision<1||typeof vault!=='string'||vault.length>4*1024*1024||typeof book!=='string'||book.length>8*1024*1024||
     (reputation!==undefined&&(typeof reputation!=='string'||reputation.length>8*1024*1024)))throw Error('invalid account');
  return Object.freeze({revision,vault,book,...(reputation===undefined?{}:{reputation})});
}
async function digest(text){return to64(new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(text))));}
async function validPair(secret,anchor){
  if(!secret&&!anchor)return;
  if(!secret||!anchor||!Number.isSafeInteger(anchor.counter)||anchor.counter<1||anchor.digest!==await digest(secret.opaque))throw Error('secret anchor mismatch');
}
function nextCounter(anchor){
  const counter=anchor?.counter??0;
  if(!Number.isSafeInteger(counter)||counter<0||counter>=Number.MAX_SAFE_INTEGER)throw Error('secret counter exhausted');
  return counter+1;
}
async function meta(row,id,counter){
  if(!row||!Number.isSafeInteger(row.revision)||row.revision<1||typeof row.vault!=='string'||row.vault.length>4*1024*1024||typeof id!=='string'||id.length<1||id.length>512)throw Error('invalid account');
  if(!Number.isSafeInteger(counter)||counter<1)throw Error('invalid counter');
  return enc.encode(JSON.stringify(['altnet-tor-secret-experimental',1,id,row.revision,await digest(row.vault),counter]));
}
async function keyFor(password,salt){
  if(typeof password!=='string'||password.length<12||password.length>256)throw Error('invalid password');
  return limited(async()=>{
    const material=await crypto.subtle.importKey('raw',enc.encode(password),'PBKDF2',false,['deriveKey']);
    return await crypto.subtle.deriveKey({name:'PBKDF2',hash:'SHA-256',iterations:600000,salt},material,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
  });
}
async function seal(row,id,password,plain,counter){
  if(byteKind.call(plain)!=='Uint8Array'||!byteLength.call(plain)||byteLength.call(plain)>MAILBOX_BYTES||isShared(byteBuffer.call(plain)))throw Error('invalid secret');
  const salt=crypto.getRandomValues(new Uint8Array(16)),iv=crypto.getRandomValues(new Uint8Array(12));
  const aad=await meta(row,id,counter),key=await keyFor(password,salt);
  const ciphertext=new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:aad,tagLength:128},key,plain));
  return JSON.stringify({v:1,salt:to64(salt),iv:to64(iv),ciphertext:to64(ciphertext)});
}
async function prepareCipher(row,id,password,opaque,counter){
  if(typeof opaque!=='string'||opaque.length>MAX_BASE64+256)throw Error('invalid blob');
  const obj=JSON.parse(opaque);
  if(!obj||Object.keys(obj).sort().join(',')!=='ciphertext,iv,salt,v'||obj.v!==1)throw Error('invalid blob');
  const salt=from64(obj.salt,16),iv=from64(obj.iv,12),ciphertext=from64(obj.ciphertext);
  if(ciphertext.length<17||ciphertext.length>MAX_CIPHERTEXT)throw Error('invalid blob');
  const aad=await meta(row,id,counter),key=await keyFor(password,salt);
  return {iv,aad,key,ciphertext,salt};
}
async function decryptCipher({iv,aad,key,ciphertext}){
  return new Uint8Array(await crypto.subtle.decrypt({name:'AES-GCM',iv,additionalData:aad,tagLength:128},key,ciphertext));
}
async function open(row,id,password,opaque,counter){
  return decryptCipher(await prepareCipher(row,id,password,opaque,counter));
}
// Отдельная область замыкания. После проверки пароля остаются шифротекст
// и неизвлекаемый ключ только этой версии записи. Пароль здесь недоступен.
function makeReader(cipher,identity,counter,prior,deviceRows){
  return Object.freeze({
    async read(){
      if(!cipher)throw Error('locked');
      const bytes=await decryptCipher(cipher);
      if(!cipher){bytes.fill(0);throw Error('locked');}
      return bytes;
    },
    // Только для владельца открытой записи. Без повторного ввода пароля,
    // с новым IV и привязкой к следующему счётчику. Запись выполняет CAS.
    async prepare(row,bytes){
      const authorized=deviceRows?.delete(row)===true && row.revision===prior.revision+1;
      if(!cipher || (!authorized && (row.vault!==prior.vault || row.book!==prior.book)) ||
         ![prior.revision,prior.revision+1].includes(row.revision))throw Error('locked');
      const copy=copyBytes(bytes,MAILBOX_BYTES);
      try{
        const n=nextCounter({counter}),{key,salt}=cipher,iv=crypto.getRandomValues(new Uint8Array(12));
        const aad=await meta(row,identity,n);
        const ciphertext=new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:aad,tagLength:128},key,copy));
        const opaque=JSON.stringify({v:1,salt:to64(salt),iv:to64(iv),ciphertext:to64(ciphertext)});
        const anchor={counter:n,digest:await digest(opaque)};
        if(!cipher)throw Error('locked');
        return {secret:{revision:row.revision,vault:row.vault,opaque},anchor,
          reader:makeReader({iv,aad,key,ciphertext,salt},identity,n,row,deviceRows)};
      }finally{copy.fill(0);}
    },
    close(){cipher=null;},
  });
}
export async function openTorReader(row,secret,anchor,identity,password,deviceRows) {
  if(!secret || secret.vault!==row.vault || secret.revision!==row.revision)throw Error('stale vault');
  await validPair(secret,anchor);
  const cipher=await prepareCipher(row,identity,password,secret.opaque,anchor.counter);
  const probe=await decryptCipher(cipher);
  probe.fill(0);
  return makeReader(cipher,identity,anchor.counter,row,deviceRows);
}
export async function sealTorState(row,identity,password,bytes,previous){
  const counter=nextCounter(previous),opaque=await seal(row,identity,password,bytes,counter);
  return {secret:{revision:row.revision,vault:row.vault,opaque},anchor:{counter,digest:await digest(opaque)}};
}
export function createEncryptedTorTable({db,verify,stopNetwork}){
  if(!db||typeof verify!=='function'||typeof stopNetwork!=='function')throw Error('unavailable');
  let epoch=0,pending=0,poisoned=false,failures=0,busy=false,waiters=[];const leases=new Map();
  const verified=(vault,password)=>limited(()=>verify(vault,password));
  const usable=()=>pending===0&&!poisoned;
  function atomic(fn){if(busy)throw Error('transaction busy');busy=true;try{return db.transaction(fn);}finally{busy=false;const all=waiters;waiters=[];for(const done of all)done();}}
  const idle=()=>busy?new Promise(resolve=>waiters.push(resolve)):Promise.resolve();
  async function lock(){epoch++;leases.clear();pending++;const seen=failures;
    const results=await Promise.allSettled([Promise.resolve().then(()=>stopNetwork()),idle()]);pending--;
    if(results.some(result=>result.status==='rejected')){poisoned=true;failures++;throw Error('network stop not confirmed');}
    if(!pending&&failures===seen)poisoned=false;
  }
  async function unlock(password){
    if(!usable())return null;const start=epoch,row=db.readAccount();if(!row)return null;
    const identity=await verified(row.vault,password),current=db.readAccount();
    if(typeof identity!=='string'||!identity||!usable()||epoch!==start||!same(row,current))return null;
    const token=Object.freeze({});leases.set(token,{revision:row.revision,vault:row.vault,book:row.book,reputation:row.reputation,identity,epoch:start});return token;
  }
  function leaseFor(token){const lease=leases.get(token);if(!lease||!usable()||lease.epoch!==epoch)throw Error('locked');return lease;}
  function check(lease,row){if(!row||row.revision!==lease.revision||row.vault!==lease.vault||row.book!==lease.book||row.reputation!==lease.reputation||!usable()||lease.epoch!==epoch)throw Error('stale vault');}
  function checkStopped(lease,row,start){if(!row||row.revision!==lease.revision||row.vault!==lease.vault||row.book!==lease.book||row.reputation!==lease.reputation||!usable()||epoch!==start)throw Error('stale vault');}
  async function oldPut(expected,input,authorize=()=>{}){if(typeof authorize!=='function')throw Error('invalid authority');const next=accountSnapshot(input);const stopping=lock(),start=epoch;await stopping;if(!usable()||epoch!==start)throw Error('network stop not confirmed');return atomic(()=>{
    authorize('before');
    const row=db.readAccount();if((row?.revision??0)!==expected||next?.revision!==expected+1)return false;
    if(db.readSecret()||db.readAnchor())throw Error('secret requires atomic update');db.writeAccount(next);if(!usable()||epoch!==start)throw Error('account changed');authorize('after');return true;});}
  async function putAndRebind(token,expected,input,oldPassword,newPassword,authorize=()=>{},filter=bytes=>bytes){
    if(typeof authorize!=='function')throw Error('invalid authority');
    const next=accountSnapshot(input);
    const lease=leaseFor(token),row=db.readAccount(),secret=db.readSecret(),anchor=db.readAnchor();check(lease,row);
    if(expected!==row.revision||next?.revision!==expected+1||!secret||secret.revision!==row.revision||secret.vault!==row.vault)throw Error('stale vault');
    // Capture the epoch immediately when this operation revokes the lease.
    // A later lock during network teardown must cancel this earlier write,
    // even if both stop operations finish before this continuation runs.
    const stopping=lock(),start=epoch;await stopping;if(!usable()||epoch!==start)throw Error('network stop not confirmed');
    await validPair(secret,anchor);const oldIdentity=await verified(row.vault,oldPassword),newIdentity=await verified(next.vault,newPassword);
    if(oldIdentity!==lease.identity||newIdentity!==lease.identity)throw Error('account mismatch');
    const plain=await open(secret,lease.identity,oldPassword,secret.opaque,anchor.counter);
    try{
      const updated=filter(plain),counter=nextCounter(anchor);
      let opaque;
      try{opaque=await seal(next,lease.identity,newPassword,updated,counter);}
      finally{if(updated!==plain)updated.fill(0);}
      const nextAnchor={counter,digest:await digest(opaque)};
      return atomic(()=>{
        authorize('before');
        if(!usable()||epoch!==start||!same(row,db.readAccount())||!same(secret,db.readSecret())||!sameAnchor(anchor,db.readAnchor()))throw Error('account changed');
        db.writeAccount(next);db.writeSecret({revision:next.revision,vault:next.vault,opaque});db.writeAnchor(nextAnchor);
        if(!usable()||epoch!==start)throw Error('account changed');authorize('after');return true;
      });
    }finally{plain.fill(0);}
  }
  // Experimental reputation-only CAS: keep the owned network running while
  // rebinding the secret to the next revision. The caller must be privileged,
  // and lock revokes the lease synchronously before waiting for this commit.
  async function putReputation(token,expected,input,password,authorize=()=>{}){
    if(typeof authorize!=='function')throw Error('invalid authority');
    const next=accountSnapshot(input),lease=leaseFor(token),row=db.readAccount(),secret=db.readSecret(),anchor=db.readAnchor();
    check(lease,row);
    if(expected!==row.revision||next.revision!==expected+1||next.vault!==row.vault||next.book!==row.book||
       row.reputation===undefined||next.reputation===undefined||!secret||secret.revision!==row.revision||secret.vault!==row.vault)throw Error('invalid reputation update');
    await validPair(secret,anchor);if(await verified(row.vault,password)!==lease.identity)throw Error('invalid password');
    const plain=await open(secret,lease.identity,password,secret.opaque,anchor.counter);
    try{
      const counter=nextCounter(anchor),opaque=await seal(next,lease.identity,password,plain,counter),nextAnchor={counter,digest:await digest(opaque)};
      const result=atomic(()=>{
        authorize('before');check(lease,db.readAccount());
        if(!same(secret,db.readSecret())||!sameAnchor(anchor,db.readAnchor()))throw Error('secret changed');
        db.writeAccount(next);db.writeSecret({revision:next.revision,vault:next.vault,opaque});db.writeAnchor(nextAnchor);
        if(!usable()||lease.epoch!==epoch)throw Error('locked');authorize('after');
        // Captured inside this same transaction, before COMMIT. It is an
        // opaque native-only receipt, not data to expose to content.
        return JSON.stringify([db.readAccount(),db.readSecret(),db.readAnchor()]);
      });
      if(!usable()||lease.epoch!==epoch||leases.get(token)!==lease)throw Error('locked');
      // Earlier leases refer to the old revision. Only the authenticated
      // owner that committed may continue using its existing network session.
      lease.revision=next.revision;lease.vault=next.vault;lease.book=next.book;lease.reputation=next.reputation;
      leases.clear();leases.set(token,lease);authorize('after');return {state:result};
    }finally{plain.fill(0);}
  }
  async function store(token,password,bytes,authorize=()=>{}){
    if(typeof authorize!=='function')throw Error('invalid authority');
    const copy=copyBytes(bytes);
    try{
      const lease=leaseFor(token),row=db.readAccount(),prior=db.readSecret(),anchor=db.readAnchor();check(lease,row);
      // Replacing a key must first close streams using the previous key.
      // A new lock during teardown invalidates this operation as well.
      const stopping=lock(),start=epoch;await stopping;checkStopped(lease,db.readAccount(),start);await validPair(prior,anchor);
      if(await verified(row.vault,password)!==lease.identity)throw Error('invalid password');
      const counter=nextCounter(anchor),opaque=await seal(row,lease.identity,password,copy,counter),nextAnchor={counter,digest:await digest(opaque)};
      return atomic(()=>{authorize();checkStopped(lease,db.readAccount(),start);if(!same(prior,db.readSecret())||!sameAnchor(anchor,db.readAnchor()))throw Error('secret changed');db.writeSecret({revision:row.revision,vault:row.vault,opaque});db.writeAnchor(nextAnchor);checkStopped(lease,db.readAccount(),start);authorize();return true;});
    }finally{copy.fill(0);}
  }
  async function read(token,password){
    const lease=leaseFor(token),row=db.readAccount(),secret=db.readSecret(),anchor=db.readAnchor();check(lease,row);await validPair(secret,anchor);
    if(!secret||secret.revision!==row.revision||secret.vault!==row.vault)throw Error('secret unavailable');
    if(await verified(row.vault,password)!==lease.identity)throw Error('invalid password');
    const plain=await open(secret,lease.identity,password,secret.opaque,anchor.counter);
    try{check(lease,db.readAccount());if(!same(secret,db.readSecret())||!sameAnchor(anchor,db.readAnchor()))throw Error('secret changed');return plain;}catch(e){plain.fill(0);throw e;}
  }
  async function rebind(token,oldPassword,newPassword){
    const lease=leaseFor(token),row=db.readAccount(),secret=db.readSecret(),anchor=db.readAnchor();check(lease,row);
    const stopping=lock(),start=epoch;await stopping;checkStopped(lease,db.readAccount(),start);await validPair(secret,anchor);
    if(!secret||secret.revision>=row.revision)throw Error('nothing to rebind');
    const oldIdentity=await verified(secret.vault,oldPassword),newIdentity=await verified(row.vault,newPassword);
    if(oldIdentity!==lease.identity||newIdentity!==lease.identity)throw Error('account mismatch');
    const plain=await open(secret,lease.identity,oldPassword,secret.opaque,anchor.counter);
    try{
      const counter=nextCounter(anchor),opaque=await seal(row,lease.identity,newPassword,plain,counter),nextAnchor={counter,digest:await digest(opaque)};
      return atomic(()=>{checkStopped(lease,db.readAccount(),start);if(!same(secret,db.readSecret())||!sameAnchor(anchor,db.readAnchor()))throw Error('secret changed');db.writeSecret({revision:row.revision,vault:row.vault,opaque});db.writeAnchor(nextAnchor);checkStopped(lease,db.readAccount(),start);return true;});
    }finally{plain.fill(0);}
  }
  return Object.freeze({lock,unlock,oldPut,putAndRebind,putReputation,store,read,rebind});
}
