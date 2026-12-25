// Run from ui/altnet-ui. Only the temporary Vite test server tags controls.
import {createServer} from "vite";
import {tagger} from "./qa-controls.mjs";
import {spawn} from "node:child_process";
import {resolve,join} from "node:path";
import {mkdirSync,writeFileSync,readFileSync,existsSync} from "node:fs";
import assert from "node:assert/strict";


assert.ok(process.env.ALT_QA_OUT,"Set ALT_QA_OUT to an isolated output directory");
const out=resolve(process.env.ALT_QA_OUT);
mkdirSync(out,{recursive:true});
const withUrl=("platform-web-policy platform-shell platform-quotas platform-queues platform-trust platform-persona platform-join platform-copies platform-air platform-servers platform-groups platform-files platform-stories platform-mail-network platform-travel-network platform-altwave platform-video-library platform-video-service platform-channel-publish platform-mail-files platform-publication platform-widget-gestures platform-theme-area platform-share platform-legacy-layout platform-draft-rescue platform-draft-conflicts platform-recovery platform-answer platform-interactive platform-design platform-bridges platform-addresses platform-library platform-lock platform-pages platform-storage platform-switcher platform-outbox platform-custom-layout platform-grids platform-pair onion-car-ui platform-exports platform-layers platform-inspect platform-projects platform-bookmarks platform-sections platform-settings platform-inbox platform-appearance platform-windows platform-server platform-transitions platform-mail account-storage browser-local-ui platform-widgets platform-dialog platform-channel platform-devices builder-browsers callsign-studio design-motifs design-workspace fold-invitation identity-profile ipfs-car-ui mail-appearance native-voice-room reading-folds settings-appearance showcase-gallery-ui").split(" ");
const other=("client-audit-ui browser-desk video-hub device-sync-ui private-groups communities appearance-accent identity-password profile-cards-ui reputation-ui reputation-share-ui reputation-ipfs reputation-live-session reputation-style-ui reputation-withdraw-ui security-coach-mobile studio-ui upload-privacy").split(" ");
const isolated=("alt-publication-safety keeper-availability preview-cache air-camera air-tracks anonymous-video-policy callsign-reflections dialog-panel download-ui fast-profile progressive-site-ui rtc-activity tor-copies-ui").split(" ");
const optional=["private-film","private-film-firefox","keeper-playback","movie-ui","cinema-app","browser-unixfs-ui"];
const cases=[...other,...withUrl,...isolated];
const queue=process.argv[2]==="--standard"?cases.filter(c=>!["showcase-gallery-ui","platform-widgets"].includes(c)):process.argv.length>2?process.argv.slice(2):cases.slice();
assert.ok(queue.every(c=>cases.includes(c)||optional.includes(c)) && new Set(queue).size===queue.length);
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
  const script=name==="private-film-firefox"?"private-film":name;
  const options=name==="private-film-firefox"?["--firefox"]:
    withUrl.includes(name)||name==="browser-unixfs-ui"?["--url",origin+"/"]:[];
  const dir=join(out,name);
  mkdirSync(dir,{recursive:true});
  const env={...process.env,ALT_QA_OUT:dir,ALTNET_TEST_ORIGIN:origin,BROWSER_ORIGIN:origin,
    ALTNET_TEST_URL:origin,ALTNET_STUDIO_URL:origin+"/",ALTNET_REPUTATION_SCREENSHOTS:dir};
  if(name==="cinema-app"){
    if(!env.ALTNET_QA_MEDIA)throw Error("Укажите папку с тестовыми фильмом и музыкой в ALTNET_QA_MEDIA");
    env.ALTNET_SHOTS=dir;
  }
  delete env.ALTNET_VM_TEST;
  const child=spawn(process.execPath,["--import","./tests/qa-events.mjs","tests/"+script+".mjs",...options],
    {env,stdio:["ignore","pipe","pipe"],windowsHide:true});
  let tail="",timeout=false;
  const read=x=>{
    tail=(tail+x).slice(-12000);
    if(process.env.SHOWCASE_DEBUG==="1"&&name==="showcase-gallery-ui")writeFileSync(join(dir,"output.log"),tail);
  };
  child.stdout.on("data",read);child.stderr.on("data",read);
  const timer=setTimeout(()=>{timeout=true;child.kill();},["platform-inspect","showcase-gallery-ui","platform-widgets"].includes(name)?900000:240000);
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
