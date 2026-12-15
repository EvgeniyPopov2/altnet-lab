import {describe,it,expect} from 'vitest';
import {createLinuxNativeSecurityAdapter} from './linuxNativeSecurityAdapter.experimental';
const deferred=()=>{let resolve!:(v:unknown)=>void;const promise=new Promise<unknown>(r=>{resolve=r;});return {promise,resolve};};
describe('Linux native security QA adapter',()=>{
 it('does not publish the new profile or permit network before native confirmation',async()=>{
  const waiting=deferred();const calls:string[]=[];
  const model=createLinuxNativeSecurityAdapter({async batch(bucket,changes){
   expect(bucket).toBe('tor-lifecycle-qa');const op=(changes[0] as {op:string}).op;calls.push(op);
   if(op==='status')return [{profile:'anon',panic:false,revision:0,sessionLocked:false}];
   if(op==='context'){expect((changes[0] as {value:unknown}).value).toEqual({profile:'fast',panic:false,expectedRevision:0});return await waiting.promise;}
   if(op==='lock')return [true];throw Error('unexpected');}});
  await model.start();const guard=model.guard('anon');const task=model.change('fast',false);
  expect(model.getSnapshot().status).toBe('pending');expect(model.canUse('anon')).toBe(false);expect(()=>guard()).toThrow();
  waiting.resolve([{profile:'fast',panic:false,revision:1,sessionLocked:true}]);await task;
  expect(model.canUse('fast')).toBe(false);await model.lock();expect(model.getSnapshot().status).toBe('locked');
  expect(calls).toEqual(['status','context','lock']);
 });
 it('ignores a late profile reply after a lock',async()=>{
  const waiting=deferred();const model=createLinuxNativeSecurityAdapter({async batch(_bucket,changes){
   const op=(changes[0] as {op:string}).op;if(op==='status')return [{profile:'anon',panic:false,revision:0,sessionLocked:false}];
   if(op==='context')return await waiting.promise;if(op==='lock')return [true];throw Error('unexpected');}});
  await model.start();const change=model.change('fast',false);const result=change.then(()=>false,()=>true);
  await model.lock();waiting.resolve([{profile:'fast',panic:false,revision:1,sessionLocked:true}]);expect(await result).toBe(true);
  expect(model.getSnapshot().status).toBe('locked');expect(model.canUse('fast')).toBe(false);
 });
 it('fails closed when the native revision did not advance',async()=>{
  const model=createLinuxNativeSecurityAdapter({async batch(_bucket,changes){
   const op=(changes[0] as {op:string}).op;return [{profile:op==='status'?'anon':'fast',panic:false,revision:0,sessionLocked:op!=='status'}];}});
  await model.start();await expect(model.change('fast',false)).rejects.toThrow();expect(model.getSnapshot().status).toBe('error');
 });
 it('fails closed without bridge or with invalid native reply',async()=>{
  const missing=createLinuxNativeSecurityAdapter();await expect(missing.start()).rejects.toThrow();expect(missing.canUse('anon')).toBe(false);
  const invalid=createLinuxNativeSecurityAdapter({async batch(){return [];}});await expect(invalid.start()).rejects.toThrow();expect(invalid.canUse('anon')).toBe(false);
 });
 it('invalidates the ready snapshot when native reports owner loss',async()=>{
  const model=createLinuxNativeSecurityAdapter({async batch(){return [{profile:'anon',panic:false,revision:0,sessionLocked:false}];}});
  await model.start();const guard=model.guard('anon');model.invalidate();expect(model.canUse('anon')).toBe(false);expect(()=>guard()).toThrow();
 });
});
