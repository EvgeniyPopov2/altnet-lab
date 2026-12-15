/* QA ONLY. Run in the sender's isolated Gecko. Synthetic identity and keys;
 * output contains a signed card, encrypted intro and signed reputation token,
 * never the signing keys or clientAuth private key outside the encrypted intro.
 * Synthetic return-route is not a test of outbound mailbox discovery. */
import {base64url} from 'jose';
import {x25519} from '@noble/curves/ed25519.js';
import {sha3_256} from '@noble/hashes/sha3.js';
import {digest,keypair,sign} from '../ui/altnet-ui/src/core/identity/accountCrypto.ts';
import {device,history,signedCard} from '../ui/altnet-ui/src/core/identity/accountRoster.ts';
import {ANONYMOUS_MAILBOX_ROUTE_TYPE,makeAnonymousMailboxRoute} from '../ui/altnet-ui/src/core/identity/anonymousMailboxRoute.ts';
import {ANONYMOUS_MAILBOX_INTRO_TYPE,sealAnonymousMailboxIntro} from '../ui/altnet-ui/src/core/identity/anonymousMailboxIntro.ts';
import {makeReputationStatement,REPUTATION_STATEMENT_TYPE} from '../ui/altnet-ui/src/core/identity/reputationStatement.ts';
function syntheticOnion(){
 const pub=crypto.getRandomValues(new Uint8Array(32)),prefix=new TextEncoder().encode('.onion checksum');
 const material=new Uint8Array(prefix.length+33);material.set(prefix);material.set(pub,prefix.length);material[material.length-1]=3;
 const raw=new Uint8Array(35);raw.set(pub);raw.set(sha3_256(material).subarray(0,2),32);raw[34]=3;
 let bits=0,n=0,out='';for(const b of raw){n=(n<<8)|b;bits+=8;while(bits>=5){bits-=5;out+='abcdefghijklmnopqrstuvwxyz234567'[(n>>>bits)&31];n&=(1<<bits)-1;}}return out+'.onion';
}
export async function prepareSyntheticSender(recipientCard,recipientDevice,certificate){
 if(typeof recipientCard!=='string'||typeof recipientDevice!=='string'||typeof certificate!=='string'||certificate.length<128||certificate.length>10923)throw Error('invalid fixture');
 const now=Math.floor(Date.now()/1000),recipient=await history(recipientCard,'anon');
 const root=await keypair(),writer=await keypair(),peerKey=await keypair(),peerDevice=await device(peerKey.x,'Peer');
 const row={v:1,profile:'anon',root:root.x,writer:writer.x,revision:1,prev:null,kind:'create',name:'Друг',callsign:'Луч',devices:[peerDevice]};
 const card=await signedCard([],row,root),peer=await history(card,'anon');
 const route=await makeAnonymousMailboxRoute(card,peerDevice.id,recipient.persona.id,syntheticOnion(),1,now-1,now+3600,p=>sign(ANONYMOUS_MAILBOX_ROUTE_TYPE,p,peerKey));
 const bytes=crypto.getRandomValues(new Uint8Array(32));let intro;
 try{const auth={privateKey:base64url.encode(bytes),publicKey:base64url.encode(x25519.getPublicKey(bytes))};
  intro=await sealAnonymousMailboxIntro(card,peerDevice.id,recipientCard,recipientDevice,route,certificate,auth,now,peerKey,p=>sign(ANONYMOUS_MAILBOX_INTRO_TYPE,p,peerKey));
 }finally{bytes.fill(0);}
 const token=await makeReputationStatement(card,peerDevice.id,{kind:'person',id:'a'.repeat(64),mark:'caution'},payload=>sign(REPUTATION_STATEMENT_TYPE,payload,peerKey));
 return Object.freeze({card,intro,token,wireId:await digest(token),issuer:peer.persona.id,device:peerDevice.id});
}
