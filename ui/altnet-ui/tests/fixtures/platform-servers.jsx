import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import {initialServer} from "../../src/core/communities/server";
import {CommunityRoom} from "../../src/screens/Community";
import RoomChannels from "../../src/screens/RoomChannels";
import {DutyActions,ServerPost} from "../../src/screens/ServerStudio";
import "../../src/index.css";

export function mount(){
  const profile="fast",owner=accountService.getSnapshot().profiles.fast,now=Date.now();
  const members=owner.contacts.map((c,i)=>({id:c.id,device:c.devices[0].id,epoch:i+2,role:"writer"}));
  const tag="c123456789012345",channels=[{id:1,name:"Зал",min:"reader"},{id:2,name:"Кино",min:"reader"}];
  const server={...initialServer(now),cases:[1,2].map(n=>({id:n,by:3,post:5,reason:"Тема "+n})),
    events:[{id:7,title:"Премьера",channel:2,kind:1,guests:[],duration:60,start:now+60000}]};
  const item={id:5,text:"Тема",channel:1,author:"Юг",subject:3};
  const room={tag,seq:now,channels,server,members:[...members,{id:"a".repeat(64),device:"b".repeat(64),epoch:4,role:"writer"}],posts:[item]};
  const post={epoch:2,channels,posts:[item],links:[{epoch:3,channels:[1]}],
    portal:{rev:now-1,targets:[5],allow:["mute","erase"],duty:{expires:now+60000,grants:[{actor:2,targets:[3],erase:true,mute:true}]}}};
  const [peer,friend]=members;
  const packet={kind:"board",role:"writer",epoch:2,tag,channels,posts:[],chat:1,links:[{...friend,channels:[1]}]};
  const keeper={...friend,tag,root:peer,saved:[],seen:true,target:3,epoch:2};
  const stream={...peer,tag,host:false,epoch:2,pending:[],unsent:[{id:21,channel:1,text:"Не пересылать"}]};
  const root=createRoot(document.body.appendChild(document.createElement("main")));
  const trace=window.trace=[];
  const send=e=>trace.push(e);
  window.altNetVoice={air:true};
  window.addEventListener("altnet-open-contact-air",e=>send({call:e.detail===friend.id}));
  window.files=(_p,id)=>({list:async()=>[],send:async(_file,_report,caption,clean)=>{
    if(!clean||!clean.size)throw Error();
    const dest=id===peer.id?1:2;
    if(window.offline&&dest===2)throw Error();
    send({dest,caption});return "id00000"+dest;
  }});
  window.servers=(scene="host")=>{
    const mine=scene==="host";
    const person=mine?owner:owner.contacts[0];
    const state=mine?{hosted:[room],inbox:[]}:{hosted:[],inbox:[{...peer,packet}],keepers:[keeper],streams:[stream]};
    const row={tag,mine,id:person.id+":"+tag,person,joined:true,name:"Сообщество",cid:"sample",topic:"games"};
    const hub={channels:{state},owner,profile,scope:profile,rows:[row],change:async()=>send("change")};
    accountService.rooms=async(_profile,_id,cmd)=>{
      if(cmd)send(cmd);
      if(!cmd&&mine&&window.revoked){
        const members=room.members.map(m=>m.id===friend.id?{...m,role:"removed",epoch:99}:m);
        return {state:{...state,hosted:[{...room,members}]}};
      }
      return {state};
    };
    root.render(scene==="posts"?<section>
      <ServerPost board={post} id={5} send={send} busy={false}/>
      <DutyActions board={post} channel={1} subject={3} id={5} now={now} send={send} busy={false}/>
      <DutyActions board={post} channel={1} subject={3} id={5} now={now+61000} send={send} busy={false}/>
    </section>:mine?<RoomChannels hub={hub} row={row} owner={owner}/>:
      <CommunityRoom hub={hub} row={row} contact={()=>send("card")} explore={()=>send("exit")}/>);
  };
  window.servers();
}
