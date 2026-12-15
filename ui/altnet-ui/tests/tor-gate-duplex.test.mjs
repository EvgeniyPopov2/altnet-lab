/* Local test only: real Python loopback mTLS + synthetic signed intro/CAS.
 * QA injects a peer frame through the real TLS socket; no Tor or Gecko. */
import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {spawn} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {createHash,randomBytes} from 'node:crypto';
import {base64url} from 'jose';
import {x25519} from '@noble/curves/ed25519.js';
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,inspectAnonymousIntroForNativeQa,unlockAccount} from '../src/core/identity/account.ts';
import {digest,keypair,sign} from '../src/core/identity/accountCrypto.ts';
import {device,history,signedCard} from '../src/core/identity/accountRoster.ts';
import {ANONYMOUS_MAILBOX_ROUTE_TYPE,makeAnonymousMailboxRoute} from '../src/core/identity/anonymousMailboxRoute.ts';
import {ANONYMOUS_MAILBOX_INTRO_TYPE,sealAnonymousMailboxIntro} from '../src/core/identity/anonymousMailboxIntro.ts';
import {makeReputationStatement,REPUTATION_STATEMENT_TYPE} from '../src/core/identity/reputationStatement.ts';
import {prepareAnonymousReputationMerge} from '../src/core/identity/anonymousReputationMerge.experimental.ts';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../../../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {verifyOrdinaryAccountTransition} from '../../../browser/tor-browser/native/AccountTransitionVerifier.experimental.ts';
import {inspectStoredIntroForNativeQa} from '../../../browser/tor-browser/native/AccountStoredIntroVerifier.experimental.ts';
import {createTestTorGate} from '../../../browser/tor-browser/native/TorGateOverlay.experimental.mjs';
import {createTestNativePeerBinding} from '../../../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
import {createTestDuplexLease} from '../../../browser/tor-browser/native/NativeDuplexLease.experimental.mjs';

const now=1800000000;
function onion(){const pub=randomBytes(32),v=Buffer.from([3]),sum=createHash('sha3-256').update('.onion checksum').update(pub).update(v).digest().subarray(0,2);
  const raw=Buffer.concat([pub,sum,v]);let bits=0,n=0,out='';for(const b of raw){n=(n<<8)|b;bits+=8;while(bits>=5){bits-=5;out+='abcdefghijklmnopqrstuvwxyz234567'[(n>>>bits)&31];n&=(1<<bits)-1;}}return out+'.onion';}
function childProcess(){
  const path=fileURLToPath(new URL('../../../tests/local-mtls-ingress-child.experimental.py',import.meta.url));
  const proc=spawn(process.platform==='win32'?'python':'python3',['-B',path],{stdio:['pipe','pipe','pipe'],windowsHide:true});
  proc.stdout.setEncoding('utf8');let done=false,exitListener=()=>{},stderr=false;
  proc.stderr.on('data',()=>{stderr=true;});proc.stdin.on('error',()=>{});
  const exited=new Promise(resolve=>proc.once('close',(code,signal)=>{done=true;exitListener();resolve({terminated:true,eof:true,clean:code===0&&signal===null&&!stderr});}));
  return {write:line=>new Promise((resolve,reject)=>proc.stdin.write(line,error=>error?reject(error):resolve())),
    onData:fn=>proc.stdout.on('data',fn),onExit:fn=>{exitListener=fn;if(done)fn();},kill:()=>proc.kill(),
    wait:ms=>Promise.race([exited,new Promise((_,reject)=>setTimeout(()=>reject(Error('timeout')),ms))]),exited:()=>done};
}

describe('Изолированное сохранение оценки и ACK через mTLS',()=>{
  it.each(['normal','changed-after-commit'])('проверяет актуальность записи перед ACK: %s',async mode=>{
    const raw=new DatabaseSync(':memory:');raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT)');
    const storage={executeSimpleSQL:sql=>raw.exec(sql),createStatement(sql){const stmt=raw.prepare(sql),params={};let row;
      const bindings=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));return {params,execute:()=>stmt.run(bindings()),
        executeStep:()=>{row=stmt.get(bindings());return !!row;},get row(){return row;},finalize(){}};}};
    const password='изолированный тестовый пароль 42',own=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'QA'});
    const root=await keypair(),writer=await keypair(),peerKey=await keypair(),peerDevice=await device(peerKey.x,'Peer');
    const row={v:1,profile:'anon',root:root.x,writer:writer.x,revision:1,prev:null,kind:'create',name:'Друг',callsign:'Луч',devices:[peerDevice]};
    const card=await signedCard([],row,root),peer=await history(card,'anon'),recipient=own.session.personas.anon.id,ownDevice=own.session.deviceIds.anon;
    const record={revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]})),
      reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
    const owner={},child=childProcess();let registry;
    const gate=createTestTorGate({storage,isOwner:(who,inner)=>who===owner&&inner===11,readContext:()=>({profile:'anon',panic:false}),
      applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
      promptPassword:async()=>password,stopNetwork:async()=>{},clock:()=>now,inspectIntroStored:inspectStoredIntroForNativeQa,
      prepareMerge:async(current,pass,message,signal)=>{const session=await unlockAccount(current.vault,pass);try{return await prepareAnonymousReputationMerge(session,current,message,signal);}finally{lockAccount(session);}}});
    const duplex=createTestDuplexLease({child,timeoutMs:10000,allowQaInjection:true,requireAckGuard:true,ownerCurrent:()=>true,
      invalidate:()=>{registry?.invalidate();return gate.lock(owner,11);},
      bind:async connection=>{
        const route=await makeAnonymousMailboxRoute(card,peerDevice.id,recipient,onion(),1,now-1,now+3600,p=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,p,peerKey));
        const bytes=randomBytes(32),auth={privateKey:base64url.encode(bytes),publicKey:base64url.encode(x25519.getPublicKey(bytes))};bytes.fill(0);
        const intro=await sealAnonymousMailboxIntro(card,peerDevice.id,invitation(own.session,'anon'),ownDevice,route,connection.certificate,auth,now,peerKey,p=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,p,peerKey));
        const checked=await inspectAnonymousIntroForNativeQa(own.session,intro,card,peerDevice.id,now);
        const blob=new TextEncoder().encode(JSON.stringify({v:1,entries:[{issuer:peer.persona.id,device:peerDevice.id,token:intro,generation:1,signatureHash:checked.signatureHash}]}));
        try{await gate.runtime.replaceFromNative(owner,11,blob);}finally{blob.fill(0);}
        if(!await gate.runtime.unlock(owner,11))throw Error('locked');
        registry=createTestNativePeerBinding({bindTimeoutMs:30000,onBindTimeout:conn=>{conn.active=false;void duplex.lock().catch(()=>{});},isOwner:(who,inner)=>who===owner&&inner===11,isConnectionCurrent:conn=>conn.active,
          connectionSnapshot:conn=>conn.lease+':'+conn.generation+':'+conn.certificate,
          inspectStoredIntro:(...args)=>gate.inspectIntroFromNativeStorage(...args),observedCertificate:async conn=>conn.certificate,
          merge:(...args)=>gate.mergeFromNative(...args),readSnapshot:(...args)=>gate.captureNativeState(...args),clock:()=>now});
        return registry.bind(owner,11,connection,peer.persona.id,peerDevice.id);
      },
      commit:async(binding,wire)=>{
        const receipt=await registry.receive(owner,11,binding,wire);
        if(mode==='changed-after-commit')raw.prepare("UPDATE account_v1 SET reputation='tampered' WHERE slot=1").run();
        return receipt;
      }});
    try{
      expect(await gate.legacyPut(owner,11,0,record)).toBe(true);expect(await gate.runtime.unlock(owner,11)).toBe(true);
      expect(await duplex.open()).toBe(true);
      const token=await makeReputationStatement(card,peerDevice.id,{kind:'person',id:'a'.repeat(64),mark:'caution'},payload=>sign(REPUTATION_STATEMENT_TYPE,payload,peerKey));
      const receipt=duplex.waitForReceipt();receipt.catch(()=>{});
      expect(await duplex.injectForQa({id:await digest(token),token})).toBe(true);
      if(mode==='normal')expect(await receipt).toBe(true);else await expect(receipt).rejects.toThrow();
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      if(mode==='normal')expect(await duplex.lock()).toBe(true);
      else expect(await duplex.lock()).toBe(true);
      expect(child.exited()).toBe(true);
    } finally {try{await duplex.lock();}catch{}lockAccount(own.session);raw.close();}
  },60000);
});
