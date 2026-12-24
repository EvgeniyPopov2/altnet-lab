// Run from ui/altnet-ui. Only the temporary Vite test server tags controls.
import {createServer} from "vite";
import ts from "typescript";
import {spawn} from "node:child_process";
import {resolve,join,relative} from "node:path";
import {mkdirSync,writeFileSync,readFileSync,existsSync} from "node:fs";
import assert from "node:assert/strict";

const root=process.cwd();
assert.ok(process.env.ALT_QA_OUT,"Set ALT_QA_OUT to an isolated output directory");
const out=resolve(process.env.ALT_QA_OUT);
mkdirSync(out,{recursive:true});
const withUrl=("platform-appearance platform-windows platform-server platform-transitions platform-mail account-storage browser-local-ui platform-widgets platform-dialog platform-channel platform-devices builder-browsers callsign-studio design-motifs design-workspace fold-invitation identity-profile ipfs-car-ui mail-appearance native-voice-room reading-folds settings-appearance showcase-gallery-ui").split(" ");
const other=("client-audit-ui browser-desk video-hub device-sync-ui private-groups communities appearance-accent identity-password profile-cards-ui reputation-ui reputation-share-ui reputation-ipfs reputation-live-session reputation-style-ui reputation-withdraw-ui security-coach-mobile studio-ui upload-privacy").split(" ");
const isolated=("air-camera air-tracks anonymous-video-policy callsign-reflections dialog-panel download-ui fast-profile progressive-site-ui rtc-activity tor-copies-ui").split(" ");
const cases=[...other,...withUrl,...isolated];
const queue=process.argv[2]==="--standard"?cases.filter(c=>!["showcase-gallery-ui","platform-widgets"].includes(c)):process.argv.length>2?process.argv.slice(2):cases.slice();
assert.ok(queue.every(c=>cases.includes(c)) && new Set(queue).size===queue.length);
const tagger={
  name:"alt-qa-control-ids",enforce:"pre",
  transform(text,id){
    const file=relative(root,id).replaceAll("\\","/");
    if(!/^src\/.*\.tsx$/.test(file))return;
    const source=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
    const insert=[];
    function walk(node){
      if((ts.isJsxSelfClosingElement(node)||ts.isJsxOpeningElement(node))&&
        /^(button|input|textarea|select|a|form|summary)$/.test(node.tagName.getText(source))){
        const pos=source.getLineAndCharacterOfPosition(node.getStart(source));
        insert.push([node.tagName.end,file+":"+(pos.line+1)+":"+(pos.character+1)]);
      }
      ts.forEachChild(node,walk);
    }
    walk(source);
    if(!insert.length)return;
    for(const [idx,key] of insert.reverse())text=text.slice(0,idx)+' data-alt-qa="'+key+'"'+text.slice(idx);
    return {code:text,map:null};
  }
};
const vite=await createServer({cacheDir:join(out,".vite-platform-qa"),server:{host:"127.0.0.1",port:0,hmr:false,watch:null,open:false},
  plugins:[tagger],logLevel:"error"});
await vite.listen();
const origin="http://127.0.0.1:"+vite.httpServer.address().port;
const resultsFile=join(out,"runs.json");
const results=existsSync(resultsFile)?JSON.parse(readFileSync(resultsFile,"utf8")):{};
// Do not reuse stale passes if an interrupted run is resumed.
for(const name of queue)results[name]={state:"pending",ms:0};
writeFileSync(resultsFile,JSON.stringify(results,null,2));
async function run(name) {
  const started=Date.now();
  const options=withUrl.includes(name)?["--url",origin+"/"]:[];
  const dir=join(out,name);
  mkdirSync(dir,{recursive:true});
  const env={...process.env,ALT_QA_OUT:dir,ALTNET_TEST_ORIGIN:origin,BROWSER_ORIGIN:origin,
    ALTNET_TEST_URL:origin,ALTNET_STUDIO_URL:origin+"/",ALTNET_REPUTATION_SCREENSHOTS:dir};
  delete env.ALTNET_VM_TEST;
  const child=spawn(process.execPath,["--import","./tests/qa-events.mjs","tests/"+name+".mjs",...options],
    {env,stdio:["ignore","pipe","pipe"],windowsHide:true});
  let tail="",timeout=false;
  const read=x=>{
    tail=(tail+x).slice(-12000);
    if(process.env.SHOWCASE_DEBUG==="1"&&name==="showcase-gallery-ui")writeFileSync(join(dir,"output.log"),tail);
  };
  child.stdout.on("data",read);child.stderr.on("data",read);
  const timer=setTimeout(()=>{timeout=true;child.kill();},["showcase-gallery-ui","platform-widgets"].includes(name)?900000:240000);
  const code=await new Promise((ok,fail)=>{child.on("error",fail);child.on("close",ok);});
  clearTimeout(timer);
  writeFileSync(join(dir,"output.log"),tail);
  const state=timeout?"timeout":code===0?"pass":"fail";
  results[name]={state,ms:Date.now()-started};
  writeFileSync(resultsFile,JSON.stringify(results,null,2));
  console.log(name,state,results[name].ms);
  if(state!=="pass")process.exitCode=1;
}
try{
  const worker=async()=>{while(queue.length)await run(queue.shift());};
  await Promise.all([worker(),worker()]);
}finally{await vite.close();}
