// Только для изолированной Ubuntu. Собрать esbuild с platform=node и format=esm.
// Запуск без sudo. Собственный синтетический фрагмент, отдельный HOME на tmpfs.
import {spawn,execFileSync} from "node:child_process";
import {existsSync,readFileSync,mkdtempSync,rmSync,statSync} from "node:fs";
import {once} from "node:events";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import assert from "node:assert/strict";
import {previewSession} from "../src/core/identity/privateFilm";

assert.equal(process.platform,"linux");
assert(process.getuid()>0);
const before=process.argv.includes("--baseline");
const root=mkdtempSync("/dev/shm/altnet-film-memory.");
const modulePath=process.env.ALTNET_TEST_CDR??"/opt/altnet-browser/Browser/altnet-linux/document_cdr.py";
const attr=statSync(modulePath);
assert(attr.isFile()&&(attr.uid===0||(before&&attr.uid===process.getuid()))&&!(attr.mode&0o022));
let child,stream,pending,approvals=0;
const report={baseline:before,active:[],idle:[],closures:0};
function scanner(pid){
  // Наблюдаем только за дочерней ветвью собственного обработчика.
  for(let n=0;n<6;n++){
    const path="/proc/"+pid;
    const status=readFileSync(path+"/status","utf8");
    if(/^Name:\s+clamscan$/m.test(status)){
      const memory=key=>Number(status.match(new RegExp("^"+key+":\\s+(\\d+) kB","m"))[1]);
      return {pid,rssKiB:memory("VmRSS"),peakKiB:memory("VmHWM")};
    }
    const ids=readFileSync(path+"/task/"+pid+"/children","utf8").trim().split(/\s+/);
    assert.equal(ids.length,1);
    pid=Number(ids[0]);
    assert(pid>1);
  }
  throw Error("Нет сканера");
}
async function take(n){
  while(pending.length<n){
    const row=await stream.next();
    assert(!row.done,"Обработчик не подтвердил проверку");
    pending=Buffer.concat([pending,row.value]);
  }
  const bytes=pending.subarray(0,n);
  pending=pending.subarray(n);
  return bytes;
}
async function call(msg,bytes){
  child.stdin.write(JSON.stringify(msg)+"\n");
  if(bytes)child.stdin.write(bytes);
  const h=await take(5),size=h.readUInt32BE(1);
  assert(size>0&&size<=8*196608);
  const data=await take(size);
  if(h[0])return data;
  const result=JSON.parse(data);
  assert(!result.error);
  return result;
}
const flow={
  async beginPreview(){
    assert(!child);
    child=spawn("/usr/bin/python3",["-IBu",modulePath,"--stream"],{
      cwd:root,env:{TMPDIR:root,HOME:root,PATH:"/usr/bin:/bin",LC_ALL:"C.UTF-8"},
      stdio:["pipe","pipe","ignore"]});
    stream=child.stdout[Symbol.asyncIterator]();
    pending=Buffer.alloc(0);
    assert.deepEqual(await call({kind:"clip",size:1,receive:false}),{ok:true});
  },
  async close(){
    if(!child)return;
    const p=child;
    child=undefined;
    if(p.exitCode===null&&p.signalCode===null){
      const ended=once(p,"exit");
      p.stdin.end();
      await ended;
    }
    report.closures++;
  }
};
const session=previewSession(flow);
const live=[];
async function clip(){
  const raw=readFileSync(join(root,"synthetic.webm"));
  assert.deepEqual(await call({n:raw.length},raw),{ok:true});
  const result=await call({phase:"poll"});
  assert(result.size>0);
  const data=await call({phase:"read"});
  assert.equal(data.length,result.size);
  assert.equal(data.readUInt32BE(),0x1a45dfa3);
  assert(!data.includes("ALTNET_PRIVATE_METADATA"));
  const {pid,...stats}=scanner(child.pid);
  live.push(pid);
  report.active.push(stats);
  approvals++;
  return {end:8,duration:48};
}
async function checkReleased(){
  for(let i=0;i<50&&(!report.closures||live.some(pid=>existsSync("/proc/"+pid)));i++)await delay(100);
  assert(!child);
  assert(live.every(pid=>!existsSync("/proc/"+pid)));
  report.idle.push(0);
}
try{
  execFileSync("/usr/bin/ffmpeg",["-nostdin","-v","error","-f","lavfi","-i","testsrc2=s=240x120:r=12:d=8",
    "-f","lavfi","-i","sine=frequency=480:duration=8","-threads","2","-c:v","libvpx-vp9","-deadline","realtime",
    "-b:v","34k","-metadata","title=ALTNET_PRIVATE_METADATA","-c:a","libopus","-b:a","20k",join(root,"synthetic.webm")]);
  if(before){
    await flow.beginPreview();
    await clip();
    await delay(12000);
    report.idle.push(scanner(child.pid).rssKiB);
    await flow.close();
  }else{
    await session.run(clip);
    await delay(12000);
    await checkReleased();
    await session.run(clip);
    assert.notEqual(live[0],live[1]);
    session.suspend();
    await checkReleased();
    assert.equal(approvals,2);
  }
  console.log(JSON.stringify(report));
}finally{
  session.dispose();
  await flow.close();
  assert(root.startsWith("/dev/shm/altnet-film-memory."));
  rmSync(root,{recursive:true});
}
