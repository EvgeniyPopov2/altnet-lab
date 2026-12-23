// Ephemeral Playwright fixture. No native bridge and no external network.
import React from "react";
import {createRoot} from "react-dom/client";
import {accountService as account,AccountService} from "../src/core/identity/accountService";
import {enqueue,receive} from "../src/core/identity/dialog";
import {bytes,random} from "../src/core/identity/accountCrypto";
import {ProfileCard} from "../src/components/identity/ProfileCard";
import StoryFeed from "../src/components/identity/StoryFeed";
import DirectChat from "../src/components/identity/DirectChat";
import MotionLibrary from "../src/components/identity/MotionLibrary";
import "../src/components/identity/messagesMedia.css";
import MessageRecorder from "../src/components/identity/MessageRecorder";
import PersonalStickers from "../src/components/identity/PersonalStickers";
import "../src/index.css";
import "../src/components/identity/contactFiles.css";
import "../src/components/identity/dialogs.css";
async function fixture(){
  // Two independent test identities share this page only for the card exchange.
  window.BroadcastChannel=undefined;
  const profile="fast";
  localStorage.setItem("altnet.profile.v1",profile);
  const store=()=>{let snapshot=null;return {read:async()=>structuredClone(snapshot),write:async(_,next)=>{snapshot=structuredClone(next);}}};
  account.store=store();
  const second=new AccountService(store());
  for(const [i,service] of [account,second].entries())
    await service.register({name:"Ветер"+i,fastName:"Север"+i,fastCallsign:"Маяк"+i,callsign:"Луна"+i,deviceName:"Станция",password:crypto.randomUUID()});
  const peer=second.getSnapshot().profiles.fast;
  await account.trustContact(profile,await second.exportCard(profile),peer.id);
  const to={contact:peer.id,device:peer.deviceId};
  await account.deviceSpace(profile,(s,origin)=>{
    const id=random();
    receive(s,origin,to,bytes(JSON.stringify({v:1,through:0,receipt:"",moment:{pinned:true,cover:{title:"Эфир",theme:1,icon:5},status:"Слушаю музыку",story:"Собираю плейлист для ночного эфира",issued:Date.now(),access:{token:random(),react:true,reply:true}},items:[
      {id,seq:1,kind:"text",text:"Собираемся сегодня в Эфире?",time:Date.now()-62000,target:""}
    ]})));
    enqueue(s,origin,to,{kind:"text",text:"Да, подключусь к восьми!",target:id});
  });
  const pick=file=>document.querySelector("output").textContent=file.name;
  createRoot(document.querySelector("main")).render(<section className="cf cf-thread">
    <h2>Маяк <small>Yggdrasil</small></h2>
    <StoryFeed profile={profile}/>
    <DirectChat profile={profile} to={to} name="Маяк"/>
    <div className="dm-clips">
      <MessageRecorder profile={profile} busy={false} pick={pick}/>
      <MotionLibrary profile={profile} busy={false} pick={pick}/>
    </div>
    <PersonalStickers profile={profile} busy={false} pick={pick}/><output/>
    <ProfileCard profile={profile} person={account.getSnapshot().profiles.fast} mode="self"/>
    <ProfileCard profile={profile} person={peer} mode="contact"/>
    <ProfileCard profile={profile} person={peer} mode="preview"/>
  </section>);
}
fixture().catch(e=>{document.body.dataset.error=e.name;throw e;});
