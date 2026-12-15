/* Синтетическая проверка подтверждения смерти дочернего процесса; без Tor. */
import assert from 'node:assert/strict';
import {createTestTorChildOwner} from '../browser/tor-browser/native/TorChildOwner.experimental.mjs';

const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const entered=defer(),started=defer();let alive=true,kills=0;
// false может означать ошибку чтения pipe, а не наблюдённый выход процесса.
const broken={kill:()=>{kills++;},wait:async()=>false,
  write:()=>{},onData:()=>{},onExit:()=>{}};
const owner=createTestTorChildOwner({timeoutMs:1000,openOwned:()=>{entered.resolve();return started.promise;}});
const opening=owner.open();const openingResult=opening.catch(()=>null);
await entered.promise;
const locking=owner.lock();started.resolve(broken);
await openingResult;
await assert.rejects(locking);
assert.equal(kills,1);assert.equal(alive,true);
console.log('unconfirmed child termination is not acknowledged');
