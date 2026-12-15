/* Отдельные испытания IPC-парсера, без Gecko, реального Tor и профилей. */
import {strict as assert} from 'node:assert';
import {createTestTorChildControl} from '../browser/tor-browser/native/TorChildControl.experimental.mjs';

async function malformed(suffix){
  let data,exit,kills=0;
  const child={onData:f=>data=f,onExit:f=>exit=f,
    kill:()=>{kills++;exit();},wait:async()=>{exit();return {terminated:true,eof:true,clean:true};},
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>{
      data(JSON.stringify({id:message.id,status:'closed'})+'\n'+suffix);
    });}};
  const gate=await createTestTorChildControl({openOwned:async()=>child});
  await assert.rejects(gate.lock());
  assert(kills>0);
}

await malformed(JSON.stringify({id:999,status:'sent'})+'\n');
await malformed('{');
{
  let data,exit;
  const child={onData:f=>data=f,onExit:f=>exit=f,kill:()=>{},wait:async()=>{exit();return {terminated:true,eof:true,clean:true};},
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>data(JSON.stringify({id:message.id,status:'closed'})+'\n'));}};
  const gate=await createTestTorChildControl({openOwned:async()=>child});
  assert.equal(await gate.lock(),true);
}
{
  let data,exit;
  const child={onData:f=>data=f,onExit:f=>exit=f,kill:()=>{},wait:async()=>{exit();return {terminated:true,eof:true,clean:false};},
    write:line=>{const message=JSON.parse(line);queueMicrotask(()=>data(JSON.stringify({id:message.id,status:'closed'})+'\n'));}};
  const gate=await createTestTorChildControl({openOwned:async()=>child});
  await assert.rejects(gate.lock());
}
console.log('PASS: чужой ответ и неполная рамка после закрытия отклонены');
