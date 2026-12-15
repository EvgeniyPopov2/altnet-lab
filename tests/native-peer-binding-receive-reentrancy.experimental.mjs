import assert from 'node:assert/strict';
import {createTestNativePeerBinding} from '../browser/tor-browser/native/NativePeerBinding.experimental.mjs';
const issuer='a'.repeat(64),device='b'.repeat(64),id='c'.repeat(64),owner={},connection={};let writes=0,nested;
const registry=createTestNativePeerBinding({onBindTimeout:()=>{},isOwner:()=>true,isConnectionCurrent:()=>true,connectionSnapshot:()=> 'socket',readSnapshot:()=> 'state',clock:()=>1,
 inspectStoredIntro:async()=>({issuer,device,certificate:'YWJj',generation:1,expires:100}),observedCertificate:async()=> 'YWJj',
 merge:async(_o,_i,_m,_guard,before)=>{before();writes++;return {wireId:id,committed:false,state:'state'};}});
const binding=await registry.bind(owner,1,connection,issuer,device);
const wire=new Proxy({id,token:'value'},{ownKeys(target){nested=registry.receive(owner,1,binding,{id,token:'value'});nested.catch(()=>{});return Reflect.ownKeys(target);}});
await registry.receive(owner,1,binding,wire);await assert.rejects(nested,/connection busy/);assert.equal(writes,1);
await assert.rejects(registry.receive(owner,1,binding,{wrong:'value'}),/invalid message/);
await registry.receive(owner,1,binding,{id,token:'value'});assert.equal(writes,2);
console.log('reentrant receive rejected, invalid input releases reservation');
