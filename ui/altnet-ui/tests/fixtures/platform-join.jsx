import {createRoot} from "react-dom/client";
import {accountService} from "../../src/core/identity/accountService";
import IdentityAccess from "../../src/components/identity/IdentityAccess";
import NetworkInvitation from "../../src/components/identity/NetworkInvitation";
import {InvitationQrReader} from "../../src/components/identity/InvitationQr";
import "../../src/index.css";

export async function mount(){
  await accountService.initialize();
  let active=false;
  window.altNetVoice={air:async op=>{
    if(op==="airEntryStart")active=true;
    if(op==="airEntryStop")active=false;
    return {state:active?"ready":"off",canControl:true,generation:null};
  }};
  Object.defineProperty(navigator,"mediaDevices",{value:{getUserMedia:async()=>{
    const canvas=document.createElement("canvas");
    canvas.getContext("2d").fillRect(0,0,50,50);
    const stream=canvas.captureStream(1);
    window.testTrack=stream.getVideoTracks()[0];
    return stream;
  }}});
  createRoot(document.body.appendChild(document.createElement("main"))).render(<>
    <NetworkInvitation/>
    <IdentityAccess locked={false} saved={()=>{}}/>
    <InvitationQrReader step="request" onRead={()=>window.trace.push("read")}/>
  </>);
}
