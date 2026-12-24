// Component fixture for the native-only thread. Uses real account storage, with no transport.
import {createRoot} from "react-dom/client";
import DirectChat from "../../src/components/identity/DirectChat";
import {accountService} from "../../src/core/identity/accountService";
import "../../src/components/identity/messagesMedia.css";
export function mount(){
  const profile="anon";
  const node=document.createElement("main");
  node.className="an-preferences";
  document.body.appendChild(node);
  const view=createRoot(node);
  const contacts=accountService.getSnapshot().profiles![profile].contacts;
  return (index:number)=>{
    const peer=contacts[index];
    view.render(<DirectChat key={peer.id} profile={profile} name={peer.callsign}
      to={{contact:peer.id,device:peer.devices[0].id}}/>);
  };
}
