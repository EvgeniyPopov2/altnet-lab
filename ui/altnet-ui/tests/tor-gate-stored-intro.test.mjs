/* Synthetic native storage lookup only; no live IPC, Tor, or TLS. */
import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {createHash,randomBytes} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {base64url} from 'jose';
import {x25519} from '@noble/curves/ed25519.js';
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,inspectAnonymousIntroForNativeQa,unlockAccount} from '../src/core/identity/account.ts';
import {digest,keypair,sign,unpack} from '../src/core/identity/accountCrypto.ts';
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
import {createTestNativeClockFloor} from '../../../browser/tor-browser/native/NativeClockFloor.experimental.mjs';

const now=1800000000;
function onion(){const pub=randomBytes(32),v=Buffer.from([3]),sum=createHash('sha3-256').update('.onion checksum').update(pub).update(v).digest().subarray(0,2);
  const raw=Buffer.concat([pub,sum,v]);let bits=0,n=0,out='';for(const b of raw){n=(n<<8)|b;bits+=8;while(bits>=5){bits-=5;out+='abcdefghijklmnopqrstuvwxyz234567'[(n>>>bits)&31];n&=(1<<bits)-1;}}return out+'.onion';}
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};

describe('Изолированное чтение intro из зашифрованного native blob',()=>{
  it('использует актуальную карточку и отменяет результат при блокировке',async()=>{
    const raw=new DatabaseSync(':memory:');raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT)');
    const timeRaw=new DatabaseSync(':memory:');let timeAffected=0;
    const timeStorage={executeSimpleSQL:sql=>timeRaw.exec(sql),get affectedRows(){return timeAffected;},createStatement(sql){const stmt=timeRaw.prepare(sql),params={};
      return {params,execute(){timeAffected=Number(stmt.run({':floor':params.floor}).changes);},finalize(){}};}};
    let affected=0;
    const storage={executeSimpleSQL:sql=>raw.exec(sql),get affectedRows(){return affected;},createStatement(sql){const stmt=raw.prepare(sql),params={};let row;
      const bindings=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));return {params,execute:()=>{affected=Number(stmt.run(bindings()).changes);},
        executeStep:()=>{row=stmt.get(bindings());return !!row;},get row(){return row;},finalize(){}};}};
    const password='изолированный тестовый пароль 42',own=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'QA'});
    const root=await keypair(),writer=await keypair(),peerKey=await keypair(),peerDevice=await device(peerKey.x,'Peer');
    const first={v:1,profile:'anon',root:root.x,writer:writer.x,revision:1,prev:null,kind:'create',name:'Друг',callsign:'Луч',devices:[peerDevice]};
    const card=await signedCard([],first,root),parts=unpack('alt://contact/v1/',card);
    const revoked=await signedCard(parts,{...first,revision:2,prev:await digest(parts[0]),kind:'edit',devices:[{...peerDevice,revoked:true}]},writer);
    const peer=await history(card,'anon');
    const localCard=invitation(own.session,'anon'),recipient=own.session.personas.anon.id,ownDevice=own.session.deviceIds.anon;
    const route=await makeAnonymousMailboxRoute(card,peerDevice.id,recipient,onion(),1,now-1,now+3600,p=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,p,peerKey));
    const authRaw=randomBytes(32),auth={privateKey:base64url.encode(authRaw),publicKey:base64url.encode(x25519.getPublicKey(authRaw))};authRaw.fill(0);
    // Generate a disposable public X.509 certificate in memory only.
    const python=process.platform==='win32'?'python':'python3';
    const certScript=`from cryptography import x509\nfrom cryptography.hazmat.primitives import serialization\nfrom cryptography.hazmat.primitives.asymmetric import ed25519\nfrom cryptography.x509.oid import NameOID\nfrom datetime import datetime,timedelta,timezone\nimport base64\nk=ed25519.Ed25519PrivateKey.generate(); n=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'synthetic')]); t=datetime.now(timezone.utc)\nc=x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(x509.random_serial_number()).not_valid_before(t-timedelta(minutes=1)).not_valid_after(t+timedelta(days=1)).sign(k,None)\nprint(base64.urlsafe_b64encode(c.public_bytes(serialization.Encoding.DER)).decode().rstrip('='))`;
    const certificate=execFileSync(python,['-B','-c',certScript],{encoding:'utf8'}).trim();
    const token=await sealAnonymousMailboxIntro(card,peerDevice.id,localCard,ownDevice,route,certificate,auth,now,peerKey,p=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,p,peerKey));
    const verified=await inspectAnonymousIntroForNativeQa(own.session,token,card,peerDevice.id,now);
    const blob=new TextEncoder().encode(JSON.stringify({v:1,entries:[{issuer:peer.persona.id,device:peerDevice.id,token,generation:1,signatureHash:verified.signatureHash}]}));
    const record={revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]})),
      reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
    const owner={};let hold=null,holdTransition=null,retained=null,clockNow=now;
    const floor=createTestNativeClockFloor({storage:timeStorage,clock:()=>clockNow});
    const gate=createTestTorGate({storage,isOwner:(who,inner)=>who===owner&&inner===11,readContext:()=>({profile:'anon',panic:false}),
      applyContext:()=>{},verify:identifyFullNativeAccount,verifyRecord:verifyNativeRecordIntegrity,
      verifyTransition:async(...args)=>{if(holdTransition){holdTransition.enter.resolve();await holdTransition.release.promise;}return verifyOrdinaryAccountTransition(...args);},
      promptPassword:async()=>password,stopNetwork:async()=>{},clock:()=>floor.now(),
      prepareMerge:async(row,pass,message,signal)=>{const session=await unlockAccount(row.vault,pass);try{return await prepareAnonymousReputationMerge(session,row,message,signal);}finally{lockAccount(session);}},
      inspectIntroStored:async(...args)=>{
        retained=args[2];if(hold){hold.enter.resolve();await hold.release.promise;}return inspectStoredIntroForNativeQa(...args);}});
    try{
      expect(await gate.legacyPut(owner,11,0,record)).toBe(true);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);await gate.runtime.replaceFromNative(owner,11,blob);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      const result=await gate.inspectIntroFromNativeStorage(owner,11,peer.persona.id,peerDevice.id);
      expect(result.certificate).toBe(certificate);expect(result.issuer).toBe(peer.persona.id);
      expect(JSON.stringify(result)).not.toContain(auth.privateKey);expect(Object.hasOwn(result,'clientAuth')).toBe(false);
      const connection={active:true,certificate,lease:'synthetic-lease'};
      const binding=createTestNativePeerBinding({onBindTimeout:conn=>{conn.active=false;},isOwner:(who,inner)=>who===owner&&inner===11,isConnectionCurrent:conn=>conn.active,
        connectionSnapshot:conn=>conn.lease+':'+conn.certificate,
        inspectStoredIntro:(...args)=>gate.inspectIntroFromNativeStorage(...args),observedCertificate:async conn=>conn.certificate,
        merge:(...args)=>gate.mergeFromNative(...args),readSnapshot:(...args)=>gate.captureNativeState(...args),clock:()=>floor.now()});
      await expect(binding.bind(owner,11,{active:true,certificate:base64url.encode(randomBytes(256))},peer.persona.id,peerDevice.id)).rejects.toThrow();
      const handle=await binding.bind(owner,11,connection,peer.persona.id,peerDevice.id);
      const statement=await makeReputationStatement(card,peerDevice.id,{kind:'person',id:'a'.repeat(64),mark:'caution'},payload=>sign(REPUTATION_STATEMENT_TYPE,payload,peerKey));
      const wire={id:await digest(statement),token:statement};
      await expect(binding.receive(owner,11,handle,{...wire,sender:peer.persona.id})).rejects.toThrow();
      expect(await binding.receive(owner,11,handle,wire)).toMatchObject({wireId:wire.id,committed:true});
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      expect(await binding.receive(owner,11,handle,wire)).toMatchObject({wireId:wire.id,committed:false});
      connection.certificate=base64url.encode(randomBytes(256));await expect(binding.receive(owner,11,handle,wire)).rejects.toThrow();connection.certificate=certificate;
      const later=await makeReputationStatement(card,peerDevice.id,{kind:'person',id:'b'.repeat(64),mark:'trusted'},payload=>sign(REPUTATION_STATEMENT_TYPE,payload,peerKey));
      const laterWire={id:await digest(later),token:later},anchor=raw.prepare('SELECT counter,digest FROM tor_anchor_qa').get();
      holdTransition={enter:deferred(),release:deferred()};
      let race=binding.receive(owner,11,handle,laterWire);await holdTransition.enter.promise;
      raw.prepare('UPDATE tor_anchor_qa SET counter=counter+1').run();holdTransition.release.resolve();await expect(race).rejects.toThrow();
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      raw.prepare('UPDATE tor_anchor_qa SET counter=?,digest=?').run(anchor.counter,anchor.digest);
      holdTransition={enter:deferred(),release:deferred()};race=binding.receive(owner,11,handle,laterWire);await holdTransition.enter.promise;
      connection.active=false;holdTransition.release.resolve();await expect(race).rejects.toThrow();connection.active=true;holdTransition=null;
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      holdTransition={enter:deferred(),release:deferred()};race=binding.receive(owner,11,handle,laterWire);await holdTransition.enter.promise;
      connection.certificate=base64url.encode(randomBytes(256));holdTransition.release.resolve();await expect(race).rejects.toThrow();connection.certificate=certificate;holdTransition=null;
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      holdTransition={enter:deferred(),release:deferred()};race=binding.receive(owner,11,handle,laterWire);await holdTransition.enter.promise;
      binding.release(owner,11,handle);holdTransition.release.resolve();await expect(race).rejects.toThrow();holdTransition=null;
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      binding.invalidate();await expect(binding.receive(owner,11,handle,wire)).rejects.toThrow();
      await expect(gate.inspectIntroFromNativeStorage(owner,11,'f'.repeat(64),peerDevice.id)).rejects.toThrow();
      const corruptFloor=JSON.parse(new TextDecoder().decode(blob));corruptFloor.entries[0].generation++;
      await expect(inspectStoredIntroForNativeQa(record,password,new TextEncoder().encode(JSON.stringify(corruptFloor)),peer.persona.id,peerDevice.id,now,new AbortController().signal)).rejects.toThrow();
      const removedBook=await sealAccountData(own.session,JSON.stringify({anon:[{token:card,removed:true}],fast:[]}));
      await expect(inspectStoredIntroForNativeQa({...record,book:removedBook},password,blob,peer.persona.id,peerDevice.id,now,new AbortController().signal)).rejects.toThrow();
      const revokedBook=await sealAccountData(own.session,JSON.stringify({anon:[{token:revoked,removed:false}],fast:[]}));
      await expect(inspectStoredIntroForNativeQa({...record,book:revokedBook},password,blob,peer.persona.id,peerDevice.id,now,new AbortController().signal)).rejects.toThrow();
      hold={enter:deferred(),release:deferred()};
      const pending=gate.inspectIntroFromNativeStorage(owner,11,peer.persona.id,peerDevice.id);
      await hold.enter.promise;await gate.lock(owner,11);hold.release.resolve();await expect(pending).rejects.toThrow();
      expect([...retained].every(value=>value===0)).toBe(true);hold=null;
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      const expiryHandle=await binding.bind(owner,11,connection,peer.persona.id,peerDevice.id);
      holdTransition={enter:deferred(),release:deferred()};race=binding.receive(owner,11,expiryHandle,laterWire);await holdTransition.enter.promise;
      clockNow=now+3601;holdTransition.release.resolve();await expect(race).rejects.toThrow();holdTransition=null;
      expect(raw.prepare('SELECT revision FROM account_v1').get().revision).toBe(2);
      clockNow=now;await expect(binding.bind(owner,11,connection,peer.persona.id,peerDevice.id)).rejects.toThrow();
    } finally {blob.fill(0);await gate.lock(owner,11);lockAccount(own.session);raw.close();timeRaw.close();}
  },60000);
});
