import assert from "node:assert/strict";
import {build} from "esbuild";
import {execFileSync} from "node:child_process";
const result=await build({entryPoints:["src/core/security/mediaCdr.ts"],bundle:true,format:"esm",platform:"node",write:false});
const {cleanMedia,movieType}=await import("data:text/javascript;base64,"+Buffer.from(result.outputFiles[0].contents).toString("base64"));
const tool=process.env.ALTNET_TEST_FFMPEG||"ffmpeg";
const signal=new AbortController().signal;
const tag="private-test-location";
const ff=args=>execFileSync(tool,["-nostdin","-loglevel","error",...args],{windowsHide:true});
for(const [type,container,codec,encoder] of [["video/mp4","mp4","aac"],["video/webm","webm","libopus"],["video/webm","webm","libopus","libvpx-vp9"],
    ["audio/ogg","ogg","libopus"],["audio/wav","wav","pcm_s16le"],["audio/mpeg","mp3","libmp3lame"]]){
  const video=type.startsWith("video/");
  const original=ff([...(video?["-f","lavfi","-i","testsrc2=size=128x72:rate=15:duration=2"]:[]),
    "-f","lavfi","-i","sine=frequency=210:sample_rate=48000:duration=2",
    ...(container==="mp4"?["-c:v","libx264","-movflags","frag_keyframe+empty_moov"]:
      container==="webm"?["-c:v",encoder??"libvpx","-deadline","realtime"]:[]),
    "-c:a",codec,"-metadata","title="+tag,"-metadata","comment="+tag,"-metadata:s:a:0","title="+tag,
    "-f",container,"pipe:1"]);
  assert(original.includes(tag),type);
  const input=new File([original],"personal."+container,{type});
  const cleaned=await cleanMedia(input,type,signal);
  const bytes=Buffer.from(await cleaned.arrayBuffer());
  assert(!bytes.includes(tag)&&!bytes.includes("x264 - core"),type);
  if(encoder==="libvpx-vp9"){
    const cues=Buffer.from("1c53bb6b","hex"),cluster=Buffer.from("1f43b675","hex");
    const start=bytes.indexOf(cues,bytes.indexOf(cues)+4);
    assert(start>0&&start<bytes.indexOf(cluster),"VP9 index before first cluster");
  }
  assert(!cleaned.name.includes("personal")&&cleaned.lastModified===0);
  execFileSync(tool,["-loglevel","error","-xerror","-i","pipe:0","-map","0:a:0",...(video?["-map","0:v:0"]:[]),"-f","null","-"],{input:bytes,windowsHide:true});
  const again=await cleanMedia(input,type,signal);
  assert(bytes.equals(Buffer.from(await again.arrayBuffer())),type+" repeat");
  const reimported=await cleanMedia(cleaned,type,signal);
  assert(bytes.equals(Buffer.from(await reimported.arrayBuffer())),type+" reimport");
  await assert.rejects(cleanMedia(input,type,signal,16));
  console.log(type,original.length,bytes.length,"tags removed, repeated bytes identical, decoded");
}
assert.throws(()=>movieType(new File(["x"],"x.mp4",{type:"video/webm"})));
await assert.rejects(cleanMedia(new Blob(["not a video!"]),"video/webm",signal));
await assert.rejects(cleanMedia(new Blob(["x"]),"application/pdf",signal));
await assert.rejects(cleanMedia(new Blob(["x"]),"audio/mpeg",AbortSignal.abort()),{name:"AbortError"});
