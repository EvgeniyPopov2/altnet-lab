import {binaryString,digest,fields,fingerprint,readUnverified,requireValue,sign,verify,type SecretKey} from "./accountCrypto";
import type {Profile} from "./accountRoster";
import {validMailName} from "./mailClaim";
import type {MailPeer} from "./mailIntroduction";

const TYPE="altnet-name-vote-v1+jws";
export const NAME_WINDOW=12*3600*1000;
export type Witness=MailPeer&{key:string};
export type Roster={profile:Profile;domain:string;members:Witness[]};
export type NameVote={profile:Profile;domain:string;name:string;owner:string;witness:string;device:string;
  kind:"ready"|"bound";until:number};
export type Ballot={vote:NameVote;token:string};
export const quorum=(r:Roster)=>Math.floor(2*r.members.length/3)+1;
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);

export async function makeRoster(profile:Profile,selection:Witness[]):Promise<Roster>{
  requireValue((profile==="anon"||profile==="fast")&&Array.isArray(selection)&&selection.length>=4&&selection.length<=7,
    "Выберите от четырёх до семи разных профилей.");
  const members:Witness[]=[];
  for(const item of selection){
    fields(item,["id","device","key"]);
    const {id,device,key}=item;
    binaryString(key,32);
    requireValue(hash(id)&&hash(device)&&device===await fingerprint(key)&&!members.some(p=>p.device===device||p.id===id),
      "Для каждого участника нужно отдельное устройство.");
    members.push({id,device,key});
  }
  members.sort((a,b)=>a.id<b.id?-1:1);
  const domain=await digest(JSON.stringify(["altnet-mail-registry-v1",profile,members]));
  return {profile,domain,members};
}
function validate(v:NameVote){
  fields(v,["profile","domain","name","owner","witness","device","kind","until"]);
  requireValue((v.profile==="anon"||v.profile==="fast")&&validMailName(v.name)&&
    [v.domain,v.owner,v.witness,v.device].every(hash)&&
    (v.kind==="bound"?v.until===0:v.kind==="ready"&&Number.isSafeInteger(v.until)&&v.until>0));
}
export async function signNameVote(v:NameVote,key:SecretKey){
  validate(v);
  requireValue(await fingerprint(key.x)===v.device);
  return sign(TYPE,v,key);
}
export async function inspectNameVote(r:Roster,token:string):Promise<Ballot>{
  requireValue(typeof token==="string"&&token.length<=1200);
  const raw=readUnverified(token) as NameVote;
  const signer=r.members.find(m=>m.id===raw.witness);
  requireValue(signer);
  const vote=await verify(TYPE,token,signer.key) as NameVote;
  validate(vote);
  requireValue(vote.profile===r.profile&&vote.domain===r.domain&&vote.device===signer.device&&vote.witness===signer.id);
  return {vote,token};
}
export async function verifyReady(r:Roster,tokens:string[],owner:string,name:string,until:number){
  requireValue(Array.isArray(tokens)&&tokens.length===quorum(r)&&until>Date.now()&&until<=Date.now()+NAME_WINDOW+60000);
  const seen=new Set<string>();
  for(const token of tokens){
    const {vote:v}=await inspectNameVote(r,token);
    requireValue((v.kind==="bound"||v.until===until)&&v.name===name&&v.owner===owner&&!seen.has(v.witness));
    seen.add(v.witness);
  }
}
