/* Synthetic actual-format vault + experimental storage; no live IPC or Tor. */
import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {createAccount,lockAccount} from '../src/core/identity/account.ts';
import {identifyFullNativeAccount} from '../../../browser/tor-browser/native/AccountFullVerifier.experimental.ts';
import {createEncryptedTorTable} from '../../../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
import {createTorSecretRuntime} from '../../../browser/tor-browser/native/TorSecretRuntime.experimental.mjs';

describe('Изолированное Tor-хранилище с настоящим форматом аккаунта',()=>{
  it('проверяет полный vault и сохраняет зашифрованный тестовый секрет',async()=>{
    const sql=new DatabaseSync(':memory:');
    sql.exec('CREATE TABLE account(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT);CREATE TABLE secret(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,opaque TEXT);CREATE TABLE anchor(slot INTEGER PRIMARY KEY,counter INTEGER,digest TEXT)');
    const db={
      readAccount:()=>sql.prepare('SELECT revision,vault,book FROM account WHERE slot=1').get()??null,
      writeAccount:r=>sql.prepare('INSERT OR REPLACE INTO account VALUES (1,?,?,?)').run(r.revision,r.vault,r.book),
      readSecret:()=>sql.prepare('SELECT revision,vault,opaque FROM secret WHERE slot=1').get()??null,
      writeSecret:r=>sql.prepare('INSERT OR REPLACE INTO secret VALUES (1,?,?,?)').run(r.revision,r.vault,r.opaque),
      readAnchor:()=>sql.prepare('SELECT counter,digest FROM anchor WHERE slot=1').get()??null,
      writeAnchor:r=>sql.prepare('INSERT OR REPLACE INTO anchor VALUES (1,?,?)').run(r.counter,r.digest),
      transaction:f=>{sql.exec('BEGIN IMMEDIATE');try{const result=f();sql.exec('COMMIT');return result;}catch(e){sql.exec('ROLLBACK');throw e;}},
    };
    const password='только-синтетический-пароль-42';
    const made=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'Устройство'});
    lockAccount(made.session);
    const owner={},secret=new TextEncoder().encode('synthetic secret only');
    let supplied=password,context={profile:'anon',panic:false};
    const table=createEncryptedTorTable({db,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
    const runtime=createTorSecretRuntime({table,currentContext:()=>context,isOwner:(who,inner)=>who===owner&&inner===11,promptPassword:async()=>supplied});
    try{
      expect(await runtime.legacyPut(0,{revision:1,vault:made.vault,book:'sealed'})).toBe(true);
      supplied='неверный-пароль-42';expect(await runtime.unlock(owner,11)).toBe(false);
      supplied=password;expect(await runtime.unlock(owner,11)).toBe(true);
      await runtime.replaceFromNative(owner,11,secret);
      expect(db.readSecret().opaque).not.toContain('synthetic secret only');
      expect(await runtime.unlock(owner,11)).toBe(true);
      expect(await runtime.verifyStoredSecret(owner,11)).toBe(true);
      await runtime.lock();await expect(runtime.verifyStoredSecret(owner,11)).rejects.toThrow();
      supplied='неверный-пароль-42';expect(await runtime.unlock(owner,11)).toBe(false);
      context={profile:'fast',panic:false};supplied=password;expect(await runtime.unlock(owner,11)).toBe(false);
    } finally {secret.fill(0);await runtime.lock();sql.close();}
  },30000);
});
