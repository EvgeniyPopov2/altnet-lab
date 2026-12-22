import {digest} from "../ui/altnet-ui/src/core/identity/accountCrypto.ts";
import {invitation,signReputationV2,createAccount,createEnrollment,finishEnrollment,approveEnrollment,sealAccountData,sealReputationData,lockAccount,renameAccount} from "../ui/altnet-ui/src/core/identity/account.ts";
import heart from "../ui/altnet-ui/src/components/identity/motion/heart.gif";
import dawn from "../ui/altnet-ui/src/components/identity/motion/dawn.gif";
import moon from "../ui/altnet-ui/src/components/identity/motion/moon.gif";
const sample=i=>[heart,dawn,moon][i-1].split(",")[1];
const password="mailbox-only-fixture-81";
let pending;

import {communityData,unlockAccount,checkRead} from "../ui/altnet-ui/src/core/identity/account.ts";
import {captureChat,captureLook,collectMail,space,viewSpace} from "../ui/altnet-ui/src/core/identity/deviceSpace.ts";
import {captureChannels,captureFile,captureLink} from "../ui/altnet-ui/src/core/identity/deviceContent.ts";
import {fileDigest} from "../ui/altnet-ui/src/core/identity/attachmentCrypto.ts";
import {defaults} from "../ui/altnet-ui/src/core/mail/organizer.ts";
// Only used inside the isolated VM guest. No archive or login keys leave this guest.
export async function replica(vault,index,encrypted,archive,parts={}){
  const session=await unlockAccount(vault,password);
  let name,value=encrypted;
  try{
    const st=await space(session,"anon",{getItem:k=>{if(k.includes("device-part"))return parts[k]??null;name=k;return value;},setItem:(k,v)=>{if(k.includes("device-part"))parts[k]=v;else value=v;}},()=>{});
    const {s,device}=st;
    if(index){
      const id=String(index).repeat(64),expires=Date.now()+86400000;
      s.enabled=true;s.media=true;s.library=true;
      const slot="altnet.motion.v1."+await digest("anon|"+session.personas.anon.id+"|"+device)+".0";
      parts[slot]=await communityData(session,"anon","write",JSON.stringify({
        slot,kind:"animated",name:"Спутник "+index,pack:"Космос",favorite:true,
        data:sample(index).replace(/=+$/,"").replace(/\+/g,"-").replace(/\//g,"_")
      }),"motion");
      const data=new TextEncoder().encode("Attachment "+index);
      captureChannels(s,device,{hosted:[{tag:"c"+id.slice(0,15),channels:[{id:1,name:"Зал",min:"reader"}],
        posts:[{channel:1,id:1,text:"Канал "+index,author:"Тест"}]}],inbox:[]},session.personas.anon.id,()=>"Станция");
      captureFile(s,device,{id,device:id,contact:id,kind:"txt",scope:"dm",sent:true,expires,
        size:data.length,cid:await fileDigest(data),caption:"Тест"},data);
      captureLink(s,device,{id:String(index+3).repeat(64),device:id,contact:id,kind:"film",scope:"dm",
        sent:true,expires,size:2*1024**3+index,cid:await fileDigest(data),caption:"Запись "+index},
        btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/=/g,"").replace(/\+/g,"-").replace(/\//g,"_"));
      captureChat(s,device,[{id,contact:id,device:id,sent:true,expires,note:true,text:"Строка "+index}]);
      const book={rows:[{id,device:id,issuer:id,read:false,sent:false,expires,files:[],subject:"Письмо "+index,text:"Встреча"}],
        drafts:[{key:crypto.randomUUID(),updated:Date.now(),subject:"Ответ "+index,text:"Да",address:"",device:""}],settings:defaults()};
      collectMail(s,device,book);
      if(index===1)captureLook(s,device,{appearance:"pulse",accent:"amber"});
      await st.save();
      return {name,value,parts};
    }
    const v=viewSpace(s),rows=Object.values(s.records).map(r=>r.value);
    const mail=archive?JSON.parse(await communityData(session,"anon","read",archive,"profile-mail")):null;
    const checked=[];
    const linked=[];
    for(const f of Object.values(s.links??{})){
      if(f.by===device)continue;
      await checkRead(session,"anon",f);
      if(f.size===2*1024**3+Number(f.contact[0])&&v.files.some(x=>x.linked&&x.id===f.id&&!x.parts&&!("contentKey" in x)&&!("grant" in x)))linked.push(Number(f.contact[0]));
    }
    for(const f of v.files.filter(x=>!x.linked)){
      const i=Number(f.id[0]);
      const part=(await st.files.extra(f.by,{media:true},112000,device)).file;
      if(part?.body===btoa("Attachment "+i).replace(/=+$/,"")&&v.channels.some(r=>r.by===f.by&&r.posts[0].text==="Канал "+i))checked.push(i);
    }
    const expected=await Promise.all([1,2,3].map(i=>fileDigest(Uint8Array.from(atob(sample(i)),x=>x.charCodeAt(0)))));
    const shelf=v.shared.length===2&&new Set(v.shared.map(x=>x.id)).size===2&&v.shared.every(x=>
      x.ready&&x.favorite&&x.pack==="Космос"&&x.kind==="animated"&&expected.includes(x.id)&&x.name==="Спутник "+(expected.indexOf(x.id)+1));
    return {checked,shelf,linked:linked.length,partCount:Object.keys(parts).length,mail:[1,2,3].filter(i=>mail?.rows.some(r=>r.subject==="Письмо "+i)&&mail?.drafts.some(d=>d.subject==="Ответ "+i)),
      ok:v.enabled,login:v.login>0,peers:Object.values(s.peers).filter(p=>p.login>0).length,
      accent:v.look?.accent==="amber",received:[1,2,3].filter(i=>v.lines.some(l=>l.text==="Строка "+i)&&
        rows.some(r=>r?.subject==="Письмо "+i)&&rows.some(r=>r?.subject==="Ответ "+i))};
  }finally{lockAccount(session);}
}

export async function begin(){
  pending=await createEnrollment({password,deviceName:"Синхронизация"});
  return {request:pending.request,code:pending.pairingCode};
}
async function seal(account,index){
  const {session,vault}=account;
  try{
    const marks={reputation:{anon:[{kind:"person",id:String(index).repeat(64),mark:"trusted",label:"Узел "+index}],fast:[]}};
    const book={anon:[],fast:[]};
    if(index===2){
      const source=await createAccount({password,name:"Сигнал",callsign:"Кедр",deviceName:"Станция"});
      const author=await renameAccount(source.session,{profile:"anon",name:"Сигнал",callsign:"Кедр",
        showcase:{glyph:"comet",palette:"frost",bio:"Обсерватория на Севере",
          items:[{title:"Звёздная карта",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"}]}});
      lockAccount(source.session);
      try {
        const card=invitation(author.session,"anon"),sender=author.session.personas.anon.id;
        const token=await signReputationV2(author.session,"anon",{kind:"person",id:session.personas.anon.id},"trusted",[]);
        book.anon.push({token:card,removed:false,trustedSince:1});
        marks.receivedReputation={anon:[{id:await digest(token),sender,token}],fast:[]};
      } finally {lockAccount(author.session);}
    }
    return {device:session.deviceIds.anon,row:{revision:1,vault,book:await sealAccountData(session,JSON.stringify(book)),
      reputation:await sealReputationData(session,JSON.stringify(marks))}};
  }finally{lockAccount(session);}
}
export async function primary(requests,role){
  if(role && (requests.length!==1 || !["dial","listen"].includes(role)))throw Error();
  // Роли определяет обычное сравнение идентификаторов в клиенте. Для
  // воспроизводимости выбираем только среди новых одноразовых профилей.
  for(let trial=0;trial<14;trial++){
    const result=await enrollPrimary(requests,role);
    if(result)return result;
  }
  throw Error("Нет тестовой пары с выбранным направлением");
}
async function enrollPrimary(requests,role){
  let account=await createAccount({password,name:"Север",callsign:"Полюс",deviceName:"Главное"});
  const replies=[];
  for(let pass=0;pass<2;pass++)for(const req of requests){
    const next=await approveEnrollment(account.session,req.request,req.code);
    lockAccount(account.session);account=next;
    if(role && pass===0){
      const local=account.session.deviceIds.anon;
      const peer=account.session.personas.anon.devices.find(d=>d.id!==local&&!d.revoked);
      if(!peer || (local<peer.id)!==(role==="listen")){
        lockAccount(account.session);
        return null;
      }
    }
    if(pass===1)replies.push(next.response);
  }
  return {replies:replies.slice(-2),id:account.session.personas.fast.id,...await seal(account,1)};
}
export async function secondary(response,id,index){
  const account=await finishEnrollment(pending.pending,password,response,id);
  pending=null;
  return seal(account,index);
}
