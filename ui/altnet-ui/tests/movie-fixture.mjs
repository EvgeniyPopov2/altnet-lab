import {execFileSync} from "node:child_process";
import {mkdtempSync,readFileSync,rmSync,existsSync,rmdirSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
const dir=mkdtempSync(join(tmpdir(),"altnet-film-"));
function movie(width,height,rate){
  const path=join(dir,height+".webm");
  try{
    execFileSync(process.env.ALTNET_TEST_FFMPEG||"ffmpeg",[
      "-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=size="+width+"x"+height+":rate=24:duration=20",
      "-f","lavfi","-i","sine=frequency=440:sample_rate=48000:duration=20",
      "-c:v","libvpx","-g","48","-threads","2","-b:v",rate+"k","-deadline","realtime",
      "-c:a","libopus","-b:a","40k",path
    ],{windowsHide:true});
    return readFileSync(path).toString("base64");
  }finally{if(existsSync(path))rmSync(path);}
}
try{
  const variants=[movie(320,180,210),movie(640,360,600)];
  if(process.argv.includes("--three"))variants.splice(1,0,movie(480,270,380));
  process.stdout.write(JSON.stringify(variants));
}
finally{rmdirSync(dir);}
