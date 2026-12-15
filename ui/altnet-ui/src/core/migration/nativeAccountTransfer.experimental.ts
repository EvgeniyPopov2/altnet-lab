/* Experimental, privileged-only native account/Tor transfer.
 * Not connected to browser snapshots, account UI, or user profiles. This is
 * a synthetic same-device restore only: new devices need explicit enrollment
 * and credential rotation; this format must not be used to clone a device.
 * verifySnapshot must decrypt/authenticate the complete account and Tor secret
 * with native-owned credentials. Claims or validators from content are forbidden.
 */
import {decryptTransfer,encryptTransfer} from './encryptedTransfer';
import {base64url} from 'jose';

type Account={revision:number;vault:string;book:string;reputation?:string};
type Secret={revision:number;vault:string;opaque:string};
type Anchor={counter:number;digest:string};
type Snapshot={account:Account;secret:Secret;anchor:Anchor};
type DB={readAccount():Account|null;readSecret():Secret|null;readAnchor():Anchor|null;
 writeAccount(value:Account):void;writeSecret(value:Secret):void;writeAnchor(value:Anchor):void;
 transaction<T>(work:()=>T):T};
const limit=24*1024*1024;
const own=(o:object,k:string)=>Object.prototype.hasOwnProperty.call(o,k);
function parse(value:unknown):Snapshot{
 if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).sort().join(',')!=='account,anchor,secret')throw Error('invalid transfer');
 const {account,secret,anchor}=value as Snapshot;
 if(!account||!secret||!anchor||Object.keys(account).sort().join(',')!==(own(account,'reputation')?'book,reputation,revision,vault':'book,revision,vault')||
  Object.keys(secret).sort().join(',')!=='opaque,revision,vault'||Object.keys(anchor).sort().join(',')!=='counter,digest'||
  !Number.isSafeInteger(account.revision)||account.revision<1||typeof account.vault!=='string'||account.vault.length>4*1024*1024||
  typeof account.book!=='string'||account.book.length>8*1024*1024||(own(account,'reputation')&&(typeof account.reputation!=='string'||account.reputation.length>8*1024*1024))||
  secret.revision!==account.revision||secret.vault!==account.vault||typeof secret.opaque!=='string'||secret.opaque.length>131072||
  !Number.isSafeInteger(anchor.counter)||anchor.counter<1||typeof anchor.digest!=='string'||anchor.digest.length>128)throw Error('invalid transfer');
 const copy=JSON.parse(JSON.stringify({account,secret,anchor})) as Snapshot;
 Object.freeze(copy.account);Object.freeze(copy.secret);Object.freeze(copy.anchor);return Object.freeze(copy);
}
function snapshot(db:DB):Snapshot{return parse({account:db.readAccount(),secret:db.readSecret(),anchor:db.readAnchor()});}
function empty(db:DB){return db.readAccount()===null&&db.readSecret()===null&&db.readAnchor()===null;}
export function createNativeAccountTransferForQa(db:DB,verifySnapshot:(value:Snapshot,password:string)=>Promise<boolean>,guard:()=>void){
 if(!db||typeof db.transaction!=='function'||typeof verifySnapshot!=='function'||typeof guard!=='function')throw Error('transfer unavailable');
 const current=()=>db.transaction(()=>{guard();const value=snapshot(db);guard();return value;});
 return Object.freeze({
  async export(password:string,key:Uint8Array){
   guard();const value=current(),original=JSON.stringify(value);
   if(await verifySnapshot(value,password)!==true)throw Error('verification failed');
   guard();if(JSON.stringify(current())!==original)throw Error('account changed');
   const bytes=new TextEncoder().encode(JSON.stringify({version:1,kind:'altnet-native-account-tor-qa',scope:'same-device-qa',data:value}));
   if(bytes.length>limit){bytes.fill(0);throw Error('transfer too large');}
   try{const result=await encryptTransfer(bytes,key);guard();if(JSON.stringify(current())!==original)throw Error('account changed');guard();return result;}
   finally{bytes.fill(0);}
  },
  async import(envelope:string,password:string,key:Uint8Array){
   guard();if(!db.transaction(()=>{guard();const result=empty(db);guard();return result;}))throw Error('destination not empty');
   // JWE is accepted only in its unique canonical representation: alternate
   // trailing base64url bits must not produce the same authenticated bytes.
   if(typeof envelope!=='string'||envelope.length>Math.ceil(limit*4/3)+2048)throw Error('invalid transfer');
   const parts=envelope.split('.');
   if(parts.length!==5||parts[1]!==''||parts.some((part,index)=>index!==1&&(!part||!/^[A-Za-z0-9_-]+$/.test(part)||base64url.encode(base64url.decode(part))!==part)))throw Error('invalid transfer');
   const bytes=await decryptTransfer(envelope,key);let value:Snapshot;
   try{
    if(bytes.length>limit)throw Error('invalid transfer');
    const parsed:unknown=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
    if(!parsed||typeof parsed!=='object'||Array.isArray(parsed)||Object.keys(parsed).sort().join(',')!=='data,kind,scope,version'||
      (parsed as {version:unknown}).version!==1||(parsed as {kind:unknown}).kind!=='altnet-native-account-tor-qa'||
      (parsed as {scope:unknown}).scope!=='same-device-qa')throw Error('invalid transfer');
    value=parse((parsed as {data:unknown}).data);
   }catch{throw Error('invalid transfer');}finally{bytes.fill(0);}
   guard();if(await verifySnapshot(value,password)!==true)throw Error('verification failed');guard();
   return db.transaction(()=>{
    guard();if(!empty(db))throw Error('destination not empty');guard();
    db.writeAccount(value.account);guard();db.writeSecret(value.secret);guard();db.writeAnchor(value.anchor);guard();
    if(JSON.stringify(snapshot(db))!==JSON.stringify(value))throw Error('write mismatch');guard();return true;
   });
  },
 });
}
