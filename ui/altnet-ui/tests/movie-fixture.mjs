import {execFileSync} from "node:child_process";
import {mkdtempSync,readFileSync,rmSync,existsSync,rmdirSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
const dir=mkdtempSync(join(tmpdir(),"altnet-film-"));
const song=process.argv.includes("--song");
const tone=song?Number(process.argv.find(arg=>arg.startsWith("--tone="))?.slice(7)??440):440;
if(!Number.isInteger(tone)||tone<200||tone>2000)throw Error("Invalid test frequency");
const short=process.argv.includes("--short-clip")||song;
const feature=process.argv.includes("--feature");
const continuity=process.argv.includes("--continuity");
const duration=continuity?(song?132:76):feature?96:short?6:process.argv.includes('--buffer')?44:20;
function movie(width,height,rate){
  const path=join(dir,height+".webm");
  try{
    execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
      "-nostdin","-loglevel","error",...(song?[]:["-f","lavfi","-i","testsrc2=size="+width+"x"+height+":rate="+(feature?2:24)+":duration="+duration]),
      "-f","lavfi","-i","sine=frequency="+tone+":sample_rate=48000:duration="+duration,
      ...(song?[]:["-c:v",process.argv.includes("--vp9")?"libvpx-vp9":"libvpx","-g","48","-threads","2","-b:v",rate+"k","-deadline","realtime"]),
      "-c:a","libopus","-b:a",continuity&&song?"192k":"40k","-metadata","title=source-only-metadata",
      "-metadata","comment=private-comment","-metadata:s:v:0","title=private-video","-metadata:s:a:0","title=private-sound",path
    ],{windowsHide:true});
    return readFileSync(path).toString("base64");
  }finally{if(existsSync(path))rmSync(path);}
}
try{
  const encode=process.argv.includes("--encode");
  const variants=continuity?[process.argv.includes("--hd")&&!song?movie(1280,720,1600):movie(640,360,600)]:short?[movie(320,180,210)]:encode?[]:feature?[movie(320,180,90)]:process.argv.includes("--auto-hd")?
    [movie(640,360,650),movie(1280,720,2000),movie(1920,1080,4200)]:
    [movie(320,180,210),movie(640,360,600)];
  if(encode){
    const path=join(dir,"input.mp4");
    const streaming=process.argv.includes("--stream-hd");
    const seconds=streaming?52:16;
    const resolution=process.argv.includes("--hd")?"1280x720":"1920x1080";
    try{
      execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
        "-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=size="+resolution+":rate=24:duration="+seconds,
        "-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration="+seconds,
        "-c:v","libx264","-g","48","-threads","2","-b:v",streaming?"275k":"1030k","-preset","veryfast",
        "-c:a","aac","-b:a","80k","-metadata","title=source-only-metadata",path
      ],{windowsHide:true});
      variants.push(readFileSync(path).toString("base64"));
    }finally{if(existsSync(path))rmSync(path);}
  }
  if(process.argv.includes("--three"))variants.splice(1,0,movie(480,270,380));
  process.stdout.write(JSON.stringify(variants));
}
finally{rmdirSync(dir);}
