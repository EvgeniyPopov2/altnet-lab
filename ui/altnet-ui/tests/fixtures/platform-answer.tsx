// Local test data. Delay the arrival of a real signed answer until the user checks mail.
import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {createAccount, setMailName, signMailIntroduction} from "../../src/core/identity/account";
import {random} from "../../src/core/identity/accountCrypto";
import {FIND_WINDOW, type Challenge} from "../../src/core/identity/mailIntroduction";
import {openMail} from "../../src/core/mail/mailbox";
import {mailDiscovery} from "../../src/core/mail/discovery";
import MailDiscovery from "../../src/screens/MailDiscovery";
import "../../src/index.css";

export async function setup(profile:"anon"|"fast"){
  const me=accountService.getSnapshot().profiles![profile];
  const relay=me.contacts[0];
  await accountService.setReputation(profile,"person",relay.id,"trusted");
  const controller=new AbortController();
  const self={id:me.id,device:me.deviceId};
  const real=await openMail(profile,self.id,self.device,controller.signal,()=>{});
  const question:Challenge={profile,name:"iceberg",nonce:random(24),until:Date.now()+FIND_WINDOW,
    via:{id:relay.id,device:relay.devices[0].id},requester:self};
  const temp=await createAccount({name:"Лёд",callsign:"Айсберг",deviceName:"Станция",password:crypto.randomUUID()});
  const {session:other}=await setMailName(temp.session,profile,question.name);
  const proof=await signMailIntroduction(other,"answer",question);
  const peer={id:other.personas[profile].id,device:other.deviceIds[profile]};
  let data=real.snapshot(),polling=false,status="",accepted=false,requests=0;
  const snapshot=()=>data;
  const discovery=mailDiscovery({profile,self,signal:controller.signal,check:()=>controller.signal.throwIfAborted(),
    snapshot,update:async edit=>{data=edit(data);render();}});
  const session={...real,snapshot,discovery};
  const node=document.createElement("main");
  document.body.appendChild(node);
  const root=createRoot(node);
  function refresh(){requests++;polling=true;render();}
  function render(){
    root.render(<MailDiscovery {...{session,profile,polling,status,refresh}} live
      close={()=>controller.abort()} done={(p,name)=>{accepted=p.id===peer.id&&name===question.name;}}/>);
  }
  render();
  return {peer,receive:()=>{
    if(!polling)throw Error("Expected an explicit refresh");
    polling=false;
    if(requests===1)status="Устройство вне связи";
    else {
      status="Проверено устройств — 1";
      data={...data,searches:[{question,state:"found",peer,proof,display:"Айсберг"},
        {question:{...question,nonce:random(24),name:"empty"},state:"waiting"}]};
    }
    render();
  },verify:()=>({accepted,requests,pinned:data.pins.some(p=>p.name===question.name&&p.id===peer.id),
    trusted:accountService.getSnapshot().profiles![profile].contacts.some(c=>c.id===peer.id),
    isolated:!accountService.getSnapshot().profiles![profile==="anon"?"fast":"anon"].contacts.some(c=>c.id===peer.id)})};
}
