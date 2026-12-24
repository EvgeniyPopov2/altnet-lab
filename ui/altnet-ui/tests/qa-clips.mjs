import {execFileSync} from "node:child_process";
import {adapt} from "./qa-stage.mjs";

export const clip=execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
  "-loglevel","error","-f","lavfi","-i","sine=frequency=550:duration=8","-ac","1","-c:a","libopus","-f","ogg","pipe:1"
],{windowsHide:true});

export async function mediaStage(p){
  await p.addInitScript(base64=>{
    window.qaBridge={linuxSites:true,batch:async(db,[x])=>{
      if(db!=="document-cdr"||!["sanitize","sanitize-transfer"].includes(x.op))throw Error(db);
      return [x.key==="music-cut"?window.sound.slice().buffer:x.value.slice(0)];
    }};
    window.clip="data:audio/ogg;base64,"+base64;
    window.sound=Uint8Array.from(atob(base64),c=>c.charCodeAt(0));
  },clip.toString("base64"));
  await adapt(p,"core/nativeWorkspaceRecords",`workspaceRecords=()=>window.qaBridge;`);
  await adapt(p,"core/identity/fileTransfer","fileTransfer=(...args)=>window.files(...args);");
}
