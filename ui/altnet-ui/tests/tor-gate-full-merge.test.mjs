/* Synthetic native CAS test with real signatures; no real Tor or product IPC. */
import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,signReputationStatement,unlockAccount} from '../src/core/identity/account.ts';
import {digest} from '../src/core/identity/accountCrypto.ts';
import {readBook} from '../src/core/identity/accountService.ts';
import {prepareAnonymousReputationMerge} from '../src/core/identity/anonymousReputationMerge.experimental.ts';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../../../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {verifyOrdinaryAccountTransition} from '../../../browser/tor-browser/native/AccountTransitionVerifier.experimental.ts';
import {createTestTorGate} from '../../../browser/tor-browser/native/TorGateOverlay.experimental.mjs';

describe('Изолированное сохранение подписанной оценки',()=>{
  it('отменяет входящую запись при блокировке и затем сохраняет её атомарно',async()=>{
    const raw=new DatabaseSync(':memory:');raw.exec('CREATE TABLE account_v1(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT,reputation TEXT)');
    let onAccount=null;
    const storage={executeSimpleSQL:sql=>raw.exec(sql),createStatement(sql){const stmt=raw.prepare(sql),params={};let row;
      const bindings=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));
      return {params,execute:()=>{stmt.run(bindings());if(onAccount&&sql.startsWith('INSERT OR REPLACE INTO account_v1'))onAccount();},executeStep:()=>{row=stmt.get(bindings());return !!row;},get row(){return row;},finalize(){}};}};
    const password='изолированный тестовый пароль 42',opts={password,name:'Тест',callsign:'Линия',deviceName:'QA'};
    const recipient=await createAccount(opts),sender=await createAccount(opts),owner={};
    const card=invitation(sender.session,'anon');
    const row={revision:1,vault:recipient.vault,
      book:await sealAccountData(recipient.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]})),
      reputation:await sealReputationData(recipient.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
    const token=await signReputationStatement(sender.session,'anon',{kind:'person',id:'a'.repeat(64),mark:'caution',label:''});
    const message={id:await digest(token),sender:sender.session.personas.anon.id,device:sender.session.deviceIds.anon,token};
    const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
    let hold=null,holdVerify=null,stops=0;
    const gate=createTestTorGate({storage,isOwner:(who,inner)=>who===owner&&inner===11,readContext:()=>({profile:'anon',panic:false}),
      applyContext:()=>{},verify:async(v,p)=>{if(holdVerify){holdVerify.enter.resolve();await holdVerify.release.promise;}return identifyFullNativeAccount(v,p);},verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
      promptPassword:async()=>password,stopNetwork:async()=>{stops++;},prepareMerge:async(current,pass,incoming,signal)=>{
        if(hold){hold.enter.resolve();await hold.release.promise;}signal.throwIfAborted();
        const session=await unlockAccount(current.vault,pass);
        try{return await prepareAnonymousReputationMerge(session,current,incoming,signal);}finally{lockAccount(session);}
      }});
    try{
      expect(await gate.legacyPut(owner,11,0,row)).toBe(true);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      await gate.runtime.replaceFromNative(owner,11,new TextEncoder().encode('test onion secret'));
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      const original=raw.prepare('SELECT revision,vault,book,reputation FROM account_v1').get();
      hold={enter:deferred(),release:deferred()};
      const pending=gate.mergeFromNative(owner,11,message);await hold.enter.promise;await gate.lock(owner,11);hold.release.resolve();
      await expect(pending).rejects.toThrow();hold=null;
      expect(raw.prepare('SELECT revision,vault,book,reputation FROM account_v1').get()).toEqual(original);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      holdVerify={enter:deferred(),release:deferred()};
      const duringCrypto=gate.mergeFromNative(owner,11,message);await holdVerify.enter.promise;await gate.lock(owner,11);holdVerify.release.resolve();
      await expect(duringCrypto).rejects.toThrow();holdVerify=null;
      expect(raw.prepare('SELECT revision,vault,book,reputation FROM account_v1').get()).toEqual(original);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      let nested;onAccount=()=>{nested=gate.lock(owner,11);};
      await expect(gate.mergeFromNative(owner,11,message)).rejects.toThrow();onAccount=null;await nested;
      expect(raw.prepare('SELECT revision,vault,book,reputation FROM account_v1').get()).toEqual(original);
      expect(await gate.runtime.unlock(owner,11)).toBe(true);
      const beforeStops=stops;
      expect(await gate.mergeFromNative(owner,11,message)).toMatchObject({committed:true,wireId:message.id});
      expect(stops).toBe(beforeStops);
      const saved=raw.prepare('SELECT revision,vault,book,reputation FROM account_v1').get();
      expect(saved.revision).toBe(2);expect(saved.book).toBe(row.book);
      const loaded=await readBook(recipient.session,saved);
      expect(loaded.book.anon).toEqual([{token:card,removed:false}]);
      expect(loaded.book.receivedReputation.anon).toEqual([{id:message.id,sender:message.sender,token}]);
      expect(await gate.runtime.verifyStoredSecret(owner,11)).toBe(true);
      expect(await gate.mergeFromNative(owner,11,message)).toMatchObject({committed:false,wireId:message.id});
    } finally {await gate.lock(owner,11);lockAccount(recipient.session);lockAccount(sender.session);raw.close();}
  },60000);
});
