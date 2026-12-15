import {describe,it,expect} from 'vitest';
import {base64url} from 'jose';
import {createAccount,invitation,lockAccount,inspectAnonymousIntroForNativeQa} from '../src/core/identity/account.ts';
import {inspectReputationStatement} from '../src/core/identity/reputationStatement.ts';
import {digest} from '../src/core/identity/accountCrypto.ts';
import {prepareSyntheticSender} from '../../../tests/gecko-tor-sender-fixture.mjs';
describe('Synthetic sender identity for independent Gecko QA',()=>{
 it('signs intro and reputation bound to recipient and certificate',async()=>{
  const recipient=await createAccount({password:'test password number forty two',name:'Test',callsign:'Test',deviceName:'QA'});
  try{
   const certificate=base64url.encode(crypto.getRandomValues(new Uint8Array(256)));
   const result=await prepareSyntheticSender(invitation(recipient.session,'anon'),recipient.session.deviceIds.anon,certificate);
   const intro=await inspectAnonymousIntroForNativeQa(recipient.session,result.intro,result.card,result.device,Math.floor(Date.now()/1000));
   expect(intro.certificate).toBe(certificate);expect(intro.issuer).toBe(result.issuer);expect(intro.device).toBe(result.device);
   const statement=await inspectReputationStatement(result.token,'anon',result.card);
   expect(statement.issuer).toBe(result.issuer);expect(statement.device).toBe(result.device);expect(await digest(result.token)).toBe(result.wireId);
   expect(Object.keys(result).sort()).toEqual(['card','device','intro','issuer','token','wireId']);
  }finally{lockAccount(recipient.session);}
 });
});
