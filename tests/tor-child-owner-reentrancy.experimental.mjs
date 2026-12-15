/* Отдельная проверка синхронного повторного входа в блокировку при запуске. */
import {strict as assert} from 'node:assert';
import {createTestTorChildOwner} from '../browser/tor-browser/native/TorChildOwner.experimental.mjs';

let resolveHandle;const pending=new Promise(resolve=>{resolveHandle=resolve;});
let owner,locking,killed=false,waited=false,locked=false;
owner=createTestTorChildOwner({timeoutMs:1000,openOwned:()=>{
  locking=owner.lock();locking.then(()=>{locked=true;});return pending;
}});
const opened=owner.open().then(()=>false,()=>true);
await Promise.resolve();assert(locking);await Promise.resolve();await Promise.resolve();
assert.equal(locked,false,'блокировка подтверждена до получения дочернего процесса');
resolveHandle({kill(){killed=true;},async wait(){assert.equal(killed,true);waited=true;return {terminated:true,eof:true,clean:false};}});
assert.equal(await locking,true);assert.equal(await opened,true);
assert.equal(killed,true);assert.equal(waited,true);assert.equal(locked,true);
console.log('PASS: повторный вызов lock ожидает остановки позднего дочернего процесса');
