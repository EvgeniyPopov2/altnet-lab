/* Test-only privileged Gecko fixture. Synthetic identities and intro only;
 * no user data, account UI, or product integration. */
import {base64url} from 'jose';
import {x25519} from '@noble/curves/ed25519.js';
import {sha3_256} from '@noble/hashes/sha3.js';
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,inspectAnonymousIntroForNativeQa,unlockAccount} from '../ui/altnet-ui/src/core/identity/account.ts';
import {digest,keypair,sign} from '../ui/altnet-ui/src/core/identity/accountCrypto.ts';
import {device,history,signedCard} from '../ui/altnet-ui/src/core/identity/accountRoster.ts';
import {ANONYMOUS_MAILBOX_ROUTE_TYPE,makeAnonymousMailboxRoute} from '../ui/altnet-ui/src/core/identity/anonymousMailboxRoute.ts';
import {ANONYMOUS_MAILBOX_INTRO_TYPE,sealAnonymousMailboxIntro} from '../ui/altnet-ui/src/core/identity/anonymousMailboxIntro.ts';
import {makeReputationStatement,REPUTATION_STATEMENT_TYPE} from '../ui/altnet-ui/src/core/identity/reputationStatement.ts';
import {prepareAnonymousReputationMerge} from '../ui/altnet-ui/src/core/identity/anonymousReputationMerge.experimental.ts';
import {readBook} from '../ui/altnet-ui/src/core/identity/accountService.ts';
import {inspectReputationStatement} from '../ui/altnet-ui/src/core/identity/reputationStatement.ts';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {verifyOrdinaryAccountTransition} from '../browser/tor-browser/native/AccountTransitionVerifier.experimental.ts';
import {inspectStoredIntroForNativeQa} from '../browser/tor-browser/native/AccountStoredIntroVerifier.experimental.ts';
import {createTestTorGate} from '../browser/tor-browser/native/TorGateOverlay.experimental.mjs';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
import {createTestNativeClockFloor} from '../browser/tor-browser/native/NativeClockFloor.experimental.mjs';
import {createTestDuplexLease} from '../browser/tor-browser/native/NativeDuplexLease.experimental.mjs';

function onion(){
  const pub=crypto.getRandomValues(new Uint8Array(32)),version=new Uint8Array([3]),prefix=new TextEncoder().encode('.onion checksum');
  const material=new Uint8Array(prefix.length+33);material.set(prefix);material.set(pub,prefix.length);material[material.length-1]=3;
  const checksum=sha3_256(material),raw=new Uint8Array(35);raw.set(pub);raw.set(checksum.subarray(0,2),32);raw[34]=3;
  let bits=0,n=0,out='';for(const b of raw){n=(n<<8)|b;bits+=8;while(bits>=5){bits-=5;out+='abcdefghijklmnopqrstuvwxyz234567'[(n>>>bits)&31];n&=(1<<bits)-1;}}return out+'.onion';
}
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};

// Privileged QA only: state is retained inside Gecko, never returned to page content.
export async function prepareReceiver(){
 const password='synthetic test password 42!';
 const own=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'QA'});
 return {own,password,recipientCard:invitation(own.session,'anon'),recipientDevice:own.session.deviceIds.anon};
}
export async function runExternal(storage,timeStorage,child,timers,prepared,peerData,signalReady){
 if(!prepared?.own||typeof signalReady!=='function'||!peerData||typeof peerData.card!=='string'||typeof peerData.intro!=='string'||
    !/^[a-f0-9]{64}$/.test(peerData.issuer)||!/^[a-f0-9]{64}$/.test(peerData.device)||!/^[a-f0-9]{64}$/.test(peerData.wireId))throw Error('invalid fixture');
 storage.executeSimpleSQL('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
 const own=prepared.own,password=prepared.password,now=Math.floor(Date.now()/1000),owner={},inner=11;
 let duplex,gate,networkStarted=false,ackRequests=0;const stopped=deferred();
 try{
    const card=peerData.card,intro=peerData.intro,peer=await history(card,'anon'),peerDevice={id:peerData.device};
    if(peer.persona.id!==peerData.issuer)throw Error('wrong peer');
    const checked=await inspectAnonymousIntroForNativeQa(own.session,intro,card,peerDevice.id,now);
    const secret=new TextEncoder().encode(JSON.stringify({v:1,entries:[{issuer:peer.persona.id,device:peerDevice.id,token:intro,generation:1,signatureHash:checked.signatureHash}]}));
    const record={revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]})),
      reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
    const floor=createTestNativeClockFloor({storage:timeStorage,clock:()=>Math.floor(Date.now()/1000)});
    gate=createTestTorGate({storage,isOwner:(who,id)=>who===owner&&id===inner,readContext:()=>({profile:'anon',panic:false}),
      applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
      promptPassword:async()=>password,stopNetwork:()=>networkStarted?stopped.promise:Promise.resolve(),clock:()=>floor.now(),inspectIntroStored:inspectStoredIntroForNativeQa,
      prepareMerge:async(current,pass,message,signal)=>{
        const session=await unlockAccount(current.vault,pass);try{return await prepareAnonymousReputationMerge(session,current,message,signal);}finally{lockAccount(session);}}});
    if(!await gate.legacyPut(owner,inner,0,record)||!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
    try{await gate.runtime.replaceFromNative(owner,inner,secret);}finally{secret.fill(0);}
    if(!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
    const registry=createTestNativePeerBinding({bindTimeoutMs:30000,onBindTimeout:conn=>{conn.active=false;void duplex.lock().catch(()=>{});},isOwner:(who,id)=>who===owner&&id===inner,isConnectionCurrent:conn=>conn.active,
      connectionSnapshot:conn=>conn.lease+':'+conn.generation+':'+conn.certificate,
      inspectStoredIntro:(...args)=>gate.inspectIntroFromNativeStorage(...args),observedCertificate:async conn=>conn.certificate,
      merge:(...args)=>gate.mergeFromNative(...args),readSnapshot:(...args)=>gate.captureNativeState(...args),clock:()=>floor.now()});
    const observedChild=Object.freeze({...child,write:line=>{if(JSON.parse(line).op==='ack')ackRequests++;return child.write(line);}});
    duplex=createTestDuplexLease({child:observedChild,timeoutMs:350000,timers,allowQaInjection:false,requireAckGuard:true,ownerCurrent:()=>true,
      invalidate:()=>{registry.invalidate();return gate.lock(owner,inner);},onTerminated:()=>stopped.resolve(),
      bind:connection=>registry.bind(owner,inner,connection,peer.persona.id,peerDevice.id),
      commit:async(binding,wire)=>{
        const receipt=await registry.receive(owner,inner,binding,wire);
        // Inspect the persisted synthetic token and verify its signature and
        // current contact before allowing this QA callback to return an ACK.
        const query=storage.createStatement('SELECT revision,vault,book,reputation FROM account_v1 WHERE slot=1');let saved;
        try{if(!query.executeStep())throw Error('missing');saved={revision:query.row.revision,vault:query.row.vault,book:query.row.book,reputation:query.row.reputation};}
        finally{query.finalize();}
        const session=await unlockAccount(saved.vault,password);
        try{
          const loaded=await readBook(session,saved),entry=loaded.book.receivedReputation?.anon.find(item=>item.id===wire.id&&item.sender===peer.persona.id);
          if(wire.id!==peerData.wireId||!entry||entry.token!==wire.token)throw Error('signed token not saved');
          const validated=await inspectReputationStatement(entry.token,'anon',card);
          if(validated.issuer!==peer.persona.id||validated.device!==peerDevice.id)throw Error('wrong author');
        }finally{lockAccount(session);}
        return receipt;
      }});
    networkStarted=true;
    if(!await duplex.open())throw Error('open failed');
    await signalReady(); // QA controller permits the remote sender to send only after native bind.
    if(!await duplex.waitForReceipt()||ackRequests!==1)throw Error('delivery unconfirmed');
    const q=storage.createStatement('SELECT revision FROM account_v1 WHERE slot=1');let revision;try{if(!q.executeStep())throw Error('missing');revision=q.row.revision;}finally{q.finalize();}
    if(revision!==2||!await duplex.lock())throw Error('closure unconfirmed');
    // Transport and process authenticity are established by the test runner,
    // not by this fixture: its child dependency may also be a local test double.
    return {signedIntro:true,encryptedNativeStorage:true,signedReputation:true,atomicCAS:true,ackSameLease:true,
      ownedChildClosed:true,userData:false,productEnabled:false,introDistributionSynthetic:true,
      routeSynthetic:true,syntheticOwner:true,realUILock:false};
  }finally{
    if(duplex)try{await duplex.lock();}catch{};
    lockAccount(own.session);
  }
}

// Two senders, one receiver profile and one native SQLite account; each
// lease is closed before the next connection to avoid ambiguous test ordering.
export async function runExternalMany(storage,timeStorage,childFactory,timers,prepared,peers,signalReady){
 if(!prepared?.own||typeof childFactory!=='function'||typeof signalReady!=='function'||!Array.isArray(peers)||peers.length!==2)throw Error('invalid fixture');
 const now=Math.floor(Date.now()/1000),owner={},inner=11,own=prepared.own,password=prepared.password;
 let gate,duplex,activeStopped;const finished=[];
 try{
  const verified=[];
  for(const item of peers){
   if(!item||typeof item.card!=='string'||typeof item.intro!=='string'||!/^[a-f0-9]{64}$/.test(item.issuer)||
      !/^[a-f0-9]{64}$/.test(item.device)||!/^[a-f0-9]{64}$/.test(item.wireId))throw Error('invalid peer fixture');
   const peer=await history(item.card,'anon');if(peer.persona.id!==item.issuer)throw Error('wrong peer');
   const checked=await inspectAnonymousIntroForNativeQa(own.session,item.intro,item.card,item.device,now);
   verified.push({item,checked});
  }
  if(peers[0].issuer===peers[1].issuer||peers[0].device===peers[1].device)throw Error('peers must differ');
  storage.executeSimpleSQL('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
  const secret=new TextEncoder().encode(JSON.stringify({v:1,entries:verified.map(({item,checked})=>({issuer:item.issuer,device:item.device,token:item.intro,generation:1,signatureHash:checked.signatureHash}))}));
  const record={revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify({anon:peers.map(item=>({token:item.card,removed:false})),fast:[]})),
   reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
  const floor=createTestNativeClockFloor({storage:timeStorage,clock:()=>Math.floor(Date.now()/1000)});
  gate=createTestTorGate({storage,isOwner:(who,id)=>who===owner&&id===inner,readContext:()=>({profile:'anon',panic:false}),
   applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
   promptPassword:async()=>password,stopNetwork:()=>activeStopped?.promise||Promise.resolve(),clock:()=>floor.now(),inspectIntroStored:inspectStoredIntroForNativeQa,
   prepareMerge:async(current,pass,message,signal)=>{const session=await unlockAccount(current.vault,pass);try{return await prepareAnonymousReputationMerge(session,current,message,signal);}finally{lockAccount(session);}}});
  if(!await gate.legacyPut(owner,inner,0,record)||!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
  try{await gate.runtime.replaceFromNative(owner,inner,secret);}finally{secret.fill(0);}
  if(!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
  for(let index=0;index<peers.length;index++){
   const item=peers[index],child=await childFactory(index);activeStopped=deferred();let ackRequests=0;
   const registry=createTestNativePeerBinding({bindTimeoutMs:30000,onBindTimeout:conn=>{conn.active=false;void duplex.lock().catch(()=>{});},
    isOwner:(who,id)=>who===owner&&id===inner,isConnectionCurrent:conn=>conn.active,
    connectionSnapshot:conn=>conn.lease+':'+conn.generation+':'+conn.certificate,
    inspectStoredIntro:(...args)=>gate.inspectIntroFromNativeStorage(...args),observedCertificate:async conn=>conn.certificate,
    merge:(...args)=>gate.mergeFromNative(...args),readSnapshot:(...args)=>gate.captureNativeState(...args),clock:()=>floor.now()});
   const observedChild=Object.freeze({...child,write:line=>{if(JSON.parse(line).op==='ack')ackRequests++;return child.write(line);}});
   duplex=createTestDuplexLease({child:observedChild,timeoutMs:350000,timers,allowQaInjection:false,requireAckGuard:true,ownerCurrent:()=>true,
    invalidate:()=>registry.invalidate(),onTerminated:()=>activeStopped.resolve(),
    bind:connection=>registry.bind(owner,inner,connection,item.issuer,item.device),
    commit:async(binding,wire)=>{
     const receipt=await registry.receive(owner,inner,binding,wire);
     const query=storage.createStatement('SELECT revision,vault,book,reputation FROM account_v1 WHERE slot=1');let saved;
     try{if(!query.executeStep())throw Error('missing');saved={revision:query.row.revision,vault:query.row.vault,book:query.row.book,reputation:query.row.reputation};}finally{query.finalize();}
     const session=await unlockAccount(saved.vault,password);
     try{const loaded=await readBook(session,saved),entry=loaded.book.receivedReputation?.anon.find(v=>v.id===wire.id&&v.sender===item.issuer);
      if(wire.id!==item.wireId||!entry||entry.token!==wire.token)throw Error('signed token not saved');
      const valid=await inspectReputationStatement(entry.token,'anon',item.card);
      if(valid.issuer!==item.issuer||valid.device!==item.device)throw Error('wrong author');
     }finally{lockAccount(session);}
     return receipt;
    }});
   if(!await duplex.open())throw Error('open failed');await signalReady(index);
   if(!await duplex.waitForReceipt()||ackRequests!==1||!await duplex.lock())throw Error('delivery unconfirmed');
   finished.push(item.issuer);duplex=null;activeStopped=null;
  }
  const q=storage.createStatement('SELECT revision FROM account_v1 WHERE slot=1');let revision;try{if(!q.executeStep())throw Error('missing');revision=q.row.revision;}finally{q.finalize();}
  if(revision!==3)throw Error('unexpected revision');
  await gate.lock(owner,inner);
  return {twoSenders:true,oneReceiver:true,signedIntros:true,signedReputation:true,atomicCAS:true,ackSameLease:true,ownedChildrenClosed:true,
   userData:false,productEnabled:false,introDistributionSynthetic:true,routeSynthetic:true,syntheticOwner:true,realUILock:false};
 }finally{
  if(duplex)try{await duplex.lock();}catch{};
  lockAccount(own.session);
 }
}

// Verify only an isolated QA database reopened in a new Gecko process.
export async function verifyReopened(storage,timeStorage,expectedIdentity,peers,rotated=false){
 if(!/^[a-f0-9]{64}$/.test(expectedIdentity)||!Array.isArray(peers)||peers.length!==2)throw Error('invalid fixture');
 const query=storage.createStatement('SELECT revision,vault,book,reputation FROM account_v1 WHERE slot=1');let saved;
 try{if(!query.executeStep())throw Error('missing');saved={revision:query.row.revision,vault:query.row.vault,book:query.row.book,reputation:query.row.reputation};}finally{query.finalize();}
 if(saved.revision!==(rotated?5:3))throw Error('unexpected revision');
 const previous='synthetic test password 42!';
 if(rotated){
   let old;
   try{old=await unlockAccount(saved.vault,previous);}catch{}
   if(old){lockAccount(old);throw Error('old password accepted');}
 }
 const password=rotated?'synthetic replacement 43!':previous,session=await unlockAccount(saved.vault,password);
 try{
  if(session.personas.anon.id!==expectedIdentity)throw Error('identity changed');
  if(rotated && (session.personas.anon.name!=="Профиль QA" || session.personas.anon.callsign!=="Маяк-17"))
    throw Error('profile edit lost');
  const loaded=await readBook(session,saved);
  for(const item of peers){
   const entry=loaded.book.receivedReputation?.anon.find(v=>v.id===item.wireId&&v.sender===item.issuer);
   if(!entry)throw Error('missing statement');
   const valid=await inspectReputationStatement(entry.token,'anon',item.card);
   if(valid.issuer!==item.issuer||valid.device!==item.device||await digest(entry.token)!==item.wireId)throw Error('statement changed');
  }
 }finally{lockAccount(session);}
 const owner={},inner=11,floor=createTestNativeClockFloor({storage:timeStorage,clock:()=>Math.floor(Date.now()/1000)});
 const gate=createTestTorGate({storage,isOwner:(who,id)=>who===owner&&id===inner,readContext:()=>({profile:'anon',panic:false}),
  applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
  promptPassword:async()=>password,stopNetwork:async()=>{},clock:()=>floor.now(),inspectIntroStored:inspectStoredIntroForNativeQa,
  prepareMerge:async()=>{throw Error('no merge in verification');}});
 if(!await gate.runtime.unlock(owner,inner))throw Error('unlock failed');
 try{
  for(const item of peers){const intro=await gate.inspectIntroFromNativeStorage(owner,inner,item.issuer,item.device);
   if(intro.issuer!==item.issuer||intro.device!==item.device)throw Error('intro changed');}
 }finally{await gate.lock(owner,inner);}
 return {sameIdentity:true,twoSignedStatements:true,storedIntrosReadable:true,sameSyntheticPassword:!rotated,
   previousPasswordRejected:rotated,rotatedPasswordAccepted:rotated,protectedRenamePersisted:rotated};
}

export async function rejectWrongPassword(storage){
 const query=storage.createStatement('SELECT vault FROM account_v1 WHERE slot=1');let vault;
 try{if(!query.executeStep())throw Error('missing');vault=query.row.vault;}finally{query.finalize();}
 let wrong;try{wrong=await unlockAccount(vault,'wrong synthetic password');}catch{return true;}finally{if(wrong)lockAccount(wrong);}
 throw Error('wrong password accepted');
}
