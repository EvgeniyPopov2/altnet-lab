import {describe,it,expect} from 'vitest';
import {base64url} from 'jose';
import {createAccount,invitation,lockAccount} from '../src/core/identity/account.ts';
import {createSyntheticSenderDriver} from '../../../tests/gecko-tor-sender-external-driver.mjs';
function fakeChild(badClose=false){
 let cb,onExit,resolveExit,tokenSeen=false;const ended=new Promise(resolve=>{resolveExit=resolve;}),cert=base64url.encode(crypto.getRandomValues(new Uint8Array(256)));
 const emit=record=>queueMicrotask(()=>cb(JSON.stringify(record)+'\n'));
 return {onData:fn=>{cb=fn;},onExit:fn=>{onExit=fn;},kill(){},wait:()=>ended,getTokenSeen:()=>tokenSeen,
  async write(line){const msg=JSON.parse(line);
   if(msg.op==='identity')emit({id:msg.id,status:'ready',certificate:cert,authPublic:'a'.repeat(52)});
   else if(msg.op==='connect')emit({id:msg.id,status:'connected'});
   else if(msg.op==='send'){tokenSeen=typeof msg.token==='string'&&msg.token.length>0;emit({id:msg.id,status:'sent'});}
   else if(msg.op==='lock'){if(badClose)queueMicrotask(()=>cb(JSON.stringify({id:msg.id,status:'closed'})+'\n'+JSON.stringify({id:999,status:'sent'})+'\n'));else emit({id:msg.id,status:'closed'});queueMicrotask(()=>{onExit();resolveExit({terminated:true,eof:true,clean:true});});}
   else throw Error('unexpected');}};
}
describe('Synthetic independent sender driver',()=>{
 it('keeps token in privileged closure until send to its owned child',async()=>{
  const recipient=await createAccount({password:'test password number forty two',name:'Test',callsign:'Test',deviceName:'QA'}),child=fakeChild();
  try{const sender=createSyntheticSenderDriver({child,recipientCard:invitation(recipient.session,'anon'),recipientDevice:recipient.session.deviceIds.anon});
   const peer=await sender.prepare();expect(Object.keys(peer).sort()).toEqual(['authPublic','card','certificate','device','intro','issuer','wireId']);
   expect(child.getTokenSeen()).toBe(false);await sender.connect('a'.repeat(56)+'.onion',peer.certificate);expect(child.getTokenSeen()).toBe(false);
   expect(await sender.send()).toBe(true);expect(child.getTokenSeen()).toBe(true);expect(await sender.lock()).toBe(true);
  }finally{lockAccount(recipient.session);}
 });
 it('never acknowledges lock after extra child output',async()=>{
  const recipient=await createAccount({password:'test password number forty two',name:'Test',callsign:'Test',deviceName:'QA'}),child=fakeChild(true);
  try{const sender=createSyntheticSenderDriver({child,recipientCard:invitation(recipient.session,'anon'),recipientDevice:recipient.session.deviceIds.anon});
   await sender.prepare();await expect(sender.lock()).rejects.toThrow();
  }finally{lockAccount(recipient.session);}
 });
});
