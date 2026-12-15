/* Ошибка pipe не является доказательством завершения процесса; без Tor. */
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const defer=()=>{let resolve;const promise=new Promise(r=>resolve=r);return {promise,resolve};};
const actualExit=defer(),stderrEnd=defer();let exited=false;
globalThis.Services={appinfo:{OS:'Linux'}};
globalThis.__syntheticGeckoSubprocess={call:async()=>({
  stdin:{write:async()=>{}},stdout:{readString:async()=>{throw Error('synthetic read failure');}},
  stderr:{readString:()=>stderrEnd.promise},wait:()=>actualExit.promise,kill:async()=>{},
})};
const source=await readFile(new URL('../browser/tor-browser/native/TorChildGeckoAdapter.experimental.mjs',import.meta.url),'utf8');
const transformed=source
  .replace("import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';","const Subprocess=globalThis.__syntheticGeckoSubprocess;")
  .replace("import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';",'');
assert.notEqual(source,transformed);
const {spawnTestGeckoChild}=await import('data:text/javascript;base64,'+Buffer.from(transformed).toString('base64'));
const child=await spawnTestGeckoChild({script:'/dev/shm/altnet-synthetic/tor-ack-child.experimental.py',verify:async()=>true});
child.onExit(()=>{exited=true;});
try {
  const result=await child.wait(80).then(()=> 'returned',()=> 'timeout');
  assert.equal(result,'timeout');assert.equal(exited,false);
} finally {
  actualExit.resolve({exitCode:1});stderrEnd.resolve('');
}
console.log('pipe error cannot masquerade as an exited Gecko child');
