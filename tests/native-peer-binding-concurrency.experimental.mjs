/* Проверка только ограничения конкурентных bind; TLS и интро имитируются. */
import {strict as assert} from 'node:assert';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';

const issuer='a'.repeat(64),device='b'.repeat(64),owner={};
const binding=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'synthetic-lease',clock:()=>1,
  inspectStoredIntro:async()=>({issuer,device,certificate:'YWJj',generation:1,expires:100}),
  observedCertificate:async()=> 'YWJj',merge:async()=>({}),readSnapshot:()=> 'synthetic-state'});
const attempts=await Promise.allSettled(Array.from({length:65},()=>binding.bind(owner,1,{},issuer,device)));
assert.equal(attempts.filter(x=>x.status==='fulfilled').length,64);
assert.equal(attempts.filter(x=>x.status==='rejected').length,1);
await assert.rejects(binding.bind(owner,1,{},issuer,device));
binding.invalidate();
await binding.bind(owner,1,{},issuer,device);
console.log('PASS: лимит связывания соединений соблюдается при конкурентном запуске');
