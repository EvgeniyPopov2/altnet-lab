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

export async function run(storage,timeStorage,child,timers,presetDER,mode='normal'){
  if(typeof presetDER!=='string'||presetDER.length<128||presetDER.length>10923)throw Error('test certificate unavailable');
  if(!['normal','mismatch','lock-during-commit','changed-after-commit'].includes(mode))throw Error('invalid test mode');
  storage.executeSimpleSQL('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER NOT NULL,vault TEXT NOT NULL,book TEXT NOT NULL,reputation TEXT)');
  const password='synthetic test password 42!',now=Math.floor(Date.now()/1000),owner={},inner=11;
  const own=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'QA'});
  let duplex,gate,networkStarted=false,ackRequests=0;const stopped=deferred(),entered=deferred(),release=deferred();
  try{
    const root=await keypair(),writer=await keypair(),peerKey=await keypair(),peerDevice=await device(peerKey.x,'Peer');
    const row={v:1,profile:'anon',root:root.x,writer:writer.x,revision:1,prev:null,kind:'create',name:'Друг',callsign:'Луч',devices:[peerDevice]};
    const card=await signedCard([],row,root),peer=await history(card,'anon'),recipient=own.session.personas.anon.id,ownDevice=own.session.deviceIds.anon;
    const route=await makeAnonymousMailboxRoute(card,peerDevice.id,recipient,onion(),1,now-1,now+3600,p=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,p,peerKey));
    const bytes=crypto.getRandomValues(new Uint8Array(32)),auth={privateKey:base64url.encode(bytes),publicKey:base64url.encode(x25519.getPublicKey(bytes))};bytes.fill(0);
    const intro=await sealAnonymousMailboxIntro(card,peerDevice.id,invitation(own.session,'anon'),ownDevice,route,presetDER,auth,now,peerKey,p=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,p,peerKey));
    const checked=await inspectAnonymousIntroForNativeQa(own.session,intro,card,peerDevice.id,now);
    const secret=new TextEncoder().encode(JSON.stringify({v:1,entries:[{issuer:peer.persona.id,device:peerDevice.id,token:intro,generation:1,signatureHash:checked.signatureHash}]}));
    const record={revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]})),
      reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
    const floor=createTestNativeClockFloor({storage:timeStorage,clock:()=>Math.floor(Date.now()/1000)});
    gate=createTestTorGate({storage,isOwner:(who,id)=>who===owner&&id===inner,readContext:()=>({profile:'anon',panic:false}),
      applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
      promptPassword:async()=>password,stopNetwork:()=>networkStarted?stopped.promise:Promise.resolve(),clock:()=>floor.now(),inspectIntroStored:inspectStoredIntroForNativeQa,
      prepareMerge:async(current,pass,message,signal)=>{
        if(mode==='lock-during-commit'){entered.resolve();await release.promise;signal.throwIfAborted();}
        const session=await unlockAccount(current.vault,pass);try{return await prepareAnonymousReputationMerge(session,current,message,signal);}finally{lockAccount(session);}}});
    if(!await gate.legacyPut(owner,inner,0,record)||!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
    try{await gate.runtime.replaceFromNative(owner,inner,secret);}finally{secret.fill(0);}
    if(!await gate.runtime.unlock(owner,inner))throw Error('setup failed');
    const registry=createTestNativePeerBinding({bindTimeoutMs:30000,onBindTimeout:conn=>{conn.active=false;void duplex.lock().catch(()=>{});},isOwner:(who,id)=>who===owner&&id===inner,isConnectionCurrent:conn=>conn.active,
      connectionSnapshot:conn=>conn.lease+':'+conn.generation+':'+conn.certificate,
      inspectStoredIntro:(...args)=>gate.inspectIntroFromNativeStorage(...args),observedCertificate:async conn=>conn.certificate,
      merge:(...args)=>gate.mergeFromNative(...args),readSnapshot:(...args)=>gate.captureNativeState(...args),clock:()=>floor.now()});
    const observedChild=Object.freeze({...child,write:line=>{if(JSON.parse(line).op==='ack')ackRequests++;return child.write(line);}});
    duplex=createTestDuplexLease({child:observedChild,timeoutMs:350000,timers,allowQaInjection:true,requireAckGuard:true,ownerCurrent:()=>true,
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
          if(!entry||entry.token!==wire.token)throw Error('signed token not saved');
          const validated=await inspectReputationStatement(entry.token,'anon',card);
          if(validated.issuer!==peer.persona.id||validated.device!==peerDevice.id)throw Error('wrong author');
        }finally{lockAccount(session);}
        if(mode==='changed-after-commit')storage.executeSimpleSQL("UPDATE account_v1 SET reputation='synthetic-race' WHERE slot=1");
        return receipt;
      }});
    networkStarted=true;
    if(mode==='mismatch'){
      let rejected=false;try{await duplex.open();}catch{rejected=true;}
      if(!rejected||!await duplex.lock())throw Error('certificate mismatch not rejected');
      const q=storage.createStatement('SELECT revision FROM account_v1 WHERE slot=1');let revision;try{if(!q.executeStep())throw Error('missing');revision=q.row.revision;}finally{q.finalize();}
      if(revision!==1)throw Error('unexpected write');
      return {realGecko:true,realPython:true,realTor:true,mismatchRejected:true,noWrite:true,ownedTorClosed:true,productEnabled:false,threeVM:false};
    }
    if(!await duplex.open())throw Error('open failed');
    const token=await makeReputationStatement(card,peerDevice.id,{kind:'person',id:'a'.repeat(64),mark:'caution'},payload=>sign(REPUTATION_STATEMENT_TYPE,payload,peerKey));
    if(!await duplex.injectForQa({id:await digest(token),token}))throw Error('injection failed');
    if(mode==='lock-during-commit'){
      const receipt=duplex.waitForReceipt().then(()=>false,()=>true);await entered.promise;
      const locking=duplex.lock();release.resolve();
      if(!await locking||!await receipt||ackRequests!==0)throw Error('lock did not cancel');
      const q=storage.createStatement('SELECT revision FROM account_v1 WHERE slot=1');let revision;try{if(!q.executeStep())throw Error('missing');revision=q.row.revision;}finally{q.finalize();}
      if(revision!==1)throw Error('cancelled write committed');
      return {realGecko:true,realPython:true,realTor:true,lockCancelledCommit:true,noAck:true,noWrite:true,ownedTorClosed:true,productEnabled:false,threeVM:false};
    }
    if(mode==='changed-after-commit'){
      let rejected=false;try{await duplex.waitForReceipt();}catch{rejected=true;}
      if(!rejected||ackRequests!==0||!await duplex.lock())throw Error('stale receipt not rejected');
      return {realGecko:true,realPython:true,realTor:true,staleReceiptRejected:true,noAck:true,ownedTorClosed:true,productEnabled:false,threeVM:false};
    }
    if(!await duplex.waitForReceipt()||ackRequests!==1)throw Error('delivery unconfirmed');
    const q=storage.createStatement('SELECT revision FROM account_v1 WHERE slot=1');let revision;try{if(!q.executeStep())throw Error('missing');revision=q.row.revision;}finally{q.finalize();}
    if(revision!==2||!await duplex.lock())throw Error('closure unconfirmed');
    return {realGecko:true,realPython:true,realTor:true,authenticatedTLS:true,signedIntro:true,encryptedNativeStorage:true,
      signedReputation:true,atomicCAS:true,ackSameLease:true,ownedTorClosed:true,userData:false,productEnabled:false,
      introDistributionSynthetic:true,routeSynthetic:true,syntheticOwner:true,realUILock:false,threeVM:false};
  }finally{
    if(duplex)try{await duplex.lock();}catch{};
    lockAccount(own.session);
  }
}
