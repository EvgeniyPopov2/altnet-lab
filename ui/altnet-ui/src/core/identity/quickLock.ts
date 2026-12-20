import {base64url} from "jose";
import {bytes,headerOf,open,passwordLock,requireValue,type Lock} from "./accountCrypto";
import {workspaceRecords} from "../nativeWorkspaceRecords";

// No persistent verifier. The wrapping key requires both a process-local secret and user input.
type Bio={provider:"linux"|"platform";id:string;salt:Uint8Array<ArrayBuffer>};
type Envelope={wrapped:ArrayBuffer;pepper:CryptoKey;salt:string;bio?:Bio};
export type Method="pin"|"bio";
const rand=()=>crypto.getRandomValues(new Uint8Array(32));
const expired="Быстрый вход закрыт. Введите пароль.";
const denied="Не удалось подтвердить вход на этом устройстве.";
export function bioSupport(){
  if(workspaceRecords()?.linuxSites)return "linux";
  if(typeof window!=="undefined"&&window.isSecureContext&&window.top===window&&window.PublicKeyCredential&&
    location.protocol==="https:"&&navigator.credentials)return "platform";
}

async function biometrics(signal:AbortSignal,existing?:Bio){
  const bio=existing??{provider:bioSupport(),id:"",salt:rand()};
  if(!bio.provider||bio.provider!==bioSupport())throw Error(denied);
  if(bio.provider==="linux"){
    const [result]=await workspaceRecords()!.batch("local-fingerprint",[{op:existing?"read":"add",key:bio.id}]);
    signal.throwIfAborted();
    requireValue(result instanceof ArrayBuffer&&result.byteLength===64,denied);
    const raw=new Uint8Array(result);
    try{
      const id=base64url.encode(raw.subarray(0,32));
      requireValue(!existing||id===existing.id,denied);
      return {bio:{...bio,id,provider:bio.provider},input:raw.slice(32)};
    }finally{raw.fill(0);}
  }
  // Request only platform credentials. A user presence assertion alone cannot release the key.
  if(!existing){
    const c=await navigator.credentials.create({signal,publicKey:{
      challenge:rand(),rp:{name:"AltNet"},user:{id:rand(),name:"AltNet",displayName:"AltNet"},
      pubKeyCredParams:[{alg:-7,type:"public-key"},{alg:-257,type:"public-key"}],attestation:"none",
      authenticatorSelection:{authenticatorAttachment:"platform",residentKey:"discouraged",userVerification:"required"},
      timeout:60000,extensions:{prf:{}} as AuthenticationExtensionsClientInputs}});
    requireValue(c instanceof PublicKeyCredential&&c.authenticatorAttachment==="platform"&&
      (c.getClientExtensionResults() as {prf?:{enabled?:boolean}}).prf?.enabled===true,denied);
    bio.id=base64url.encode(new Uint8Array(c.rawId));
  }
  const assertion=await navigator.credentials.get({signal,publicKey:{
    challenge:rand(),allowCredentials:[{type:"public-key",id:Uint8Array.from(base64url.decode(bio.id)),transports:["internal"]}],
    userVerification:"required",timeout:60000,extensions:{prf:{eval:{first:bio.salt}}} as AuthenticationExtensionsClientInputs}});
  requireValue(assertion instanceof PublicKeyCredential&&assertion.authenticatorAttachment==="platform"&&
    base64url.encode(new Uint8Array(assertion.rawId))===bio.id&&assertion.response instanceof AuthenticatorAssertionResponse,denied);
  const auth=new Uint8Array(assertion.response.authenticatorData);
  const key=(assertion.getClientExtensionResults() as {prf?:{results?:{first?:ArrayBuffer}}}).prf?.results?.first;
  requireValue(auth.length>=37&&(auth[32]&5)===5&&key instanceof ArrayBuffer&&key.byteLength===32,denied);
  return {bio:{...bio,provider:bio.provider},input:new Uint8Array(key)};
}
async function factor(pepper:CryptoKey,salt:string,pin:string|undefined,signal:AbortSignal,existing?:Bio,provided?:Awaited<ReturnType<typeof biometrics>>){
  if(pin!==undefined)requireValue(/^[0-9]{6,12}$/.test(pin),"Нужно от 6 до 12 цифр.");
  const {input,bio}=pin===undefined?provided??await biometrics(signal,existing):{input:bytes(pin),bio:undefined};
  try{
    signal.throwIfAborted();
    const mixed=new Uint8Array(await crypto.subtle.sign("HMAC",pepper,input));
    try{
      const material=await crypto.subtle.importKey("raw",mixed,"PBKDF2",false,["deriveKey"]);
      const key=await crypto.subtle.deriveKey({name:"PBKDF2",iterations:600000,hash:"SHA-256",
        salt:bytes("AltNet quick v1|"+salt)},material,{name:"AES-KW",length:256},false,["wrapKey","unwrapKey"]);
      return {key,bio};
    }finally{mixed.fill(0);}
  }finally{input.fill(0);}
}

export class QuickLock {
  private entries:Partial<Record<Method,Envelope>>={};
  private end=0;
  private until=0;
  private failures=0;
  private version=0;
  private timer?:ReturnType<typeof setTimeout>;
  private waiting=false;
  clear(){
    if(this.timer!==undefined){clearTimeout(this.timer);this.timer=undefined;}
    this.version++;this.entries={};this.failures=0;this.end=this.until=0;
  }
  private deadline(ms:number){
    clearTimeout(this.timer);
    this.until=Math.min(this.end,Date.now()+ms);
    this.timer=setTimeout(()=>this.clear(),Math.max(0,this.until-Date.now()));
    (this.timer as unknown as {unref?:()=>void}).unref?.();
  }
  status(){
    if(this.until&&Date.now()>=this.until)this.clear();
    return {pin:!!this.entries.pin,bio:!!this.entries.bio,until:this.until,left:5-this.failures};
  }
  suspend(){
    requireValue(this.status().until,expired);
    this.deadline(15*60000);
  }
  async configure(vault:string,password:string,pin:string|undefined,signal:AbortSignal,check:()=>Promise<void>){
    if(this.waiting)throw Error("Проверка уже выполняется.");
    requireValue(password.length>=12&&password.length<=256,"Проверьте пароль.");
    this.waiting=true;
    const version=this.version;
    try{
      const salt=headerOf(vault,"altnet-account-v1+jwe",true).salt as string;
      // Start the OS gesture before yielding. The password must independently open the current vault.
      const [input,lock,pepper]=await Promise.all([pin===undefined?biometrics(signal):undefined,
        passwordLock(password,salt,true),crypto.subtle.generateKey({name:"HMAC",hash:"SHA-256"},false,["sign"])]);
      const {key,bio}=await factor(pepper,salt,pin,signal,undefined,input);
      await open("altnet-account-v1+jwe",vault,lock.key,true);
      const wrapped=await crypto.subtle.wrapKey("raw",lock.key,key,"AES-KW");
      await check();
      signal.throwIfAborted();
      requireValue(this.version===version,expired);
      this.entries[pin===undefined?"bio":"pin"]={wrapped,pepper,salt,bio};
      this.end=Date.now()+8*3600000;
      this.deadline(8*3600000);
    }finally{this.waiting=false;}
  }
  async release(method:Method,pin:string,signal:AbortSignal):Promise<Lock>{
    const status=this.status(),entry=this.entries[method],version=this.version;
    requireValue(status.until&&entry&&!this.waiting,expired);
    this.waiting=true;
    try{
      const factorKey=await factor(entry.pepper,entry.salt,method==="pin"?pin:undefined,signal,entry.bio);
      const key=await crypto.subtle.unwrapKey("raw",entry.wrapped,factorKey.key,"AES-KW","AES-GCM",false,["encrypt","decrypt"]);
      signal.throwIfAborted();
      requireValue(this.status().until&&version===this.version,expired);
      this.failures=0;this.deadline(8*3600000);
      return {key,salt:entry.salt};
    }catch{
      if(version!==this.version||++this.failures>=5){this.clear();throw Error(expired);}
      throw Error(denied+" Осталось попыток — "+(5-this.failures)+".");
    }finally{this.waiting=false;}
  }
}
