import {createRoot} from "react-dom/client";
import {accountService as account} from "../../src/core/identity/accountService";
import {GroupAlerts,WatchButton} from "../../src/screens/GroupAlerts";
import {GroupChat} from "../../src/screens/GroupChats";
import {GroupCouncil} from "../../src/screens/GroupCouncil";
import {AdminTools,PostActions} from "../../src/screens/GroupGovernance";
import {ManagementPanel} from "../../src/screens/GroupManagement";
import {defaults} from "../../src/core/communities/alerts";
import "../../src/index.css";

export function mount(){
  const profile="fast",owner=account.getSnapshot().profiles.fast;
  const members=owner.contacts.map(c=>({id:c.id,device:c.devices[0].id,role:"moderator"}));
  const tag="c123456789012345",id=owner.id+":"+tag;
  const row={id,tag,person:owner,device:owner.deviceId,joined:true,mine:true,name:"Скрытое название"};
  const target={id:owner.id,tag,channel:1};
  const trace=window.trace=[];
  const send=action=>trace.push(action);
  const open=(id,group)=>send({id,group});
  const now=Date.now(),expires=now+60000;
  const desk={allow:["admit","review","restrict"],requests:[{name:"Участник",role:"reader",expires,id:1}],
    reports:[{reason:"spam",id:2,post:3,author:"Юг",excerpt:"Текст"}],revision:5};
  const root=createRoot(document.body.appendChild(document.createElement("main")));
  let seen=0;
  account.rooms=async(_profile,_id,cmd)=>{
    send(cmd);
    if(cmd.op==="watch"){seen=cmd.seen;window.renderGroups({n:3});}
    if(cmd.op==="prepare")return {prepared:{peer:cmd.peer,send:()=>send("dispatch")}};
  };
  window.renderGroups=({n=0,mode="all",preview=false,invitation=true,expired=false,hide=false}={})=>{
    const room={tag,seq:7,channels:[{id:1,name:"Зал"}],members,council:{members},
      posts:hide?[]:Array.from({length:n},(_,i)=>({id:i+1,channel:1,text:"Секрет "+(i+1),author:"Запад"}))};
    const hub={profile,owner,scope:profile,rows:[row],channels:{state:{hosted:[room],
      inbox:[{...members[0],packet:{kind:"board",tag,epoch:6,role:"writer"}}],
      watches:[{...target,seen,settings:{...defaults,mode,preview}}]}}};
    const invite={...row,person:owner.contacts[0],device:members[0].device,group:{icon:0},joined:false,mine:false};
    root.render(<>
      <GroupAlerts hub={hub} open={open}/>
      <WatchButton hub={hub} target={target} feed={room}/>
      <GroupChat hub={hub} row={invitation?invite:undefined} open={open}/>
      <GroupCouncil hub={hub} row={row} open={open}/>
      <ManagementPanel room={room} owner={owner} edit={send} busy={false}/>
      <AdminTools desk={desk} send={send} busy={false} pending={[]} erase={false}/>
      <PostActions board={{desk,expires:expired?now-1:expires}} post={{id:3,restrictable:true}}
        busy={false} pending={false} send={send} now={now}/>
    </>);
  };
  window.renderGroups();
}
