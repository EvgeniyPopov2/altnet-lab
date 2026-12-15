/* Синтетическая проверка снимка секрета, не подключена к пользовательскому профилю. */
import {strict as assert} from 'node:assert';
import {DatabaseSync} from 'node:sqlite';
import {createEncryptedTorTable} from '../browser/tor-browser/native/EncryptedTorTable.experimental.mjs';
import {createTorSecretRuntime} from '../browser/tor-browser/native/TorSecretRuntime.experimental.mjs';

const sql=new DatabaseSync(':memory:');
sql.exec('CREATE TABLE account(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,book TEXT);CREATE TABLE secret(slot INTEGER PRIMARY KEY,revision INTEGER,vault TEXT,opaque TEXT);CREATE TABLE anchor(slot INTEGER PRIMARY KEY,counter INTEGER,digest TEXT)');
const db={
  readAccount:()=>sql.prepare('SELECT revision,vault,book FROM account WHERE slot=1').get()??null,
  writeAccount:r=>sql.prepare('INSERT OR REPLACE INTO account VALUES (1,?,?,?)').run(r.revision,r.vault,r.book),
  readSecret:()=>sql.prepare('SELECT revision,vault,opaque FROM secret WHERE slot=1').get()??null,
  writeSecret:r=>sql.prepare('INSERT OR REPLACE INTO secret VALUES (1,?,?,?)').run(r.revision,r.vault,r.opaque),
  readAnchor:()=>sql.prepare('SELECT counter,digest FROM anchor WHERE slot=1').get()??null,
  writeAnchor:r=>sql.prepare('INSERT OR REPLACE INTO anchor VALUES (1,?,?)').run(r.counter,r.digest),
  transaction:fn=>{sql.exec('BEGIN IMMEDIATE');try{const result=fn();sql.exec('COMMIT');return result;}catch(e){sql.exec('ROLLBACK');throw e;}},
};
const pass='synthetic password only';let prompt=async()=>pass;
const table=createEncryptedTorTable({db,verify:async(v,p)=>v==='vault'&&p===pass?'account':null,stopNetwork:async()=>{}});
const owner={};
const runtime=createTorSecretRuntime({table,isOwner:(who,inner)=>who===owner&&inner===11,
  currentContext:()=>({profile:'anon',panic:false}),promptPassword:()=>prompt()});
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
await runtime.legacyPut(0,{revision:1,vault:'vault',book:'book'});
assert.equal(await runtime.unlock(owner,11),true);
const entered=deferred(),resume=deferred();
prompt=()=>{entered.resolve();return resume.promise;};
const supplied=new TextEncoder().encode('original synthetic secret');
const replacement=runtime.replaceFromNative(owner,11,supplied);
await entered.promise;supplied.fill(65);resume.resolve(pass);await replacement;
const token=await table.unlock(pass);
assert.equal(new TextDecoder().decode(await table.read(token,pass)),'original synthetic secret');

const shared=new Uint8Array(new SharedArrayBuffer(2));
Object.defineProperty(shared,'buffer',{value:new ArrayBuffer(2)});
await assert.rejects(table.store(token,pass,shared));
const huge=new Uint8Array(65537);
Object.defineProperty(huge,'length',{value:1});
await assert.rejects(table.store(token,pass,huge));
sql.close();
console.log('experimental secret snapshots reject mutation and spoofed views');
