// Изолированная вёрстка настоящего раздела. Заменены только данные ящика и сеть.
import {createRequire} from "node:module";
import {resolve,join} from "node:path";
import {readFileSync,readdirSync} from "node:fs";
import assert from "node:assert/strict";
const root=resolve("ui/altnet-ui");
const require=createRequire(join(root,"package.json"));
const {chromium,firefox}=require("playwright");
const {build}=require("esbuild");
const out=resolve(process.argv[2]);
const assets=join(out,process.argv[3]??"dist-final","assets");
const css=readFileSync(join(assets,readdirSync(assets).find(n=>/^index-.*\.css$/.test(n))),"utf8");
const fixture=String.raw`
import {createRoot} from "react-dom/client";
import ProfileMail from "./src/screens/ProfileMail";
const id="a".repeat(64),device="b".repeat(64),issuer="c".repeat(64);
const me={id,deviceId:"d".repeat(64),contacts:[{id:issuer,callsign:"Север",devices:[{id:device,label:"Ноутбук"}]}]};
window.lab={me,device,issuer};
const root=createRoot(document.querySelector("#root"));
window.lab.requests=0;
window.lab.fast=()=>root.render(<ProfileMail key="fast" profile="fast" me={me}/>);
root.render(<ProfileMail key="anon" profile="anon" me={me}/>);
`;
const box=String.raw`
export const sentAt=r=>r.expires-7*86400000;
export async function openMail(profile,owner,device,signal,notify){
 const lab=window.lab;
 const b={rows:[{id:"f".repeat(64),issuer:lab.issuer,device:lab.device,subject:"Карта экспедиции",text:"Сверим маршрут в субботу?\n<img src=x>",sent:false,read:false,expires:Date.now()+7*86400000,files:[{kind:"pdf",size:246800}]}]};
 function update(){notify({...b});}
 update();
 return {poll:async()=>({added:0,direct:true,failed:0}),save:async draft=>{b.draft=draft;update();},
 mark:async id=>{b.rows[0].read=true;update();},
 send:async d=>{const id="e".repeat(64);b.rows.unshift({...b.rows[0],subject:d.subject,text:d.text,files:[],sent:true,id});update();return {archived:true,helpers:1,id};},
 file:async()=>new File(["test"],"demo.pdf"),proof:async()=>({copies:1,required:1})};
}
`;
const js=await build({stdin:{contents:fixture,loader:"tsx",resolveDir:root},platform:"browser",bundle:true,jsx:"automatic",
 write:false,define:{"process.env.NODE_ENV":'"production"'},loader:{".css":"empty"},
 plugins:[{name:"fixture",setup(b){
 b.onResolve({filter:/(mail\/mailbox|identity\/fileTransfer|identity\/accountService|nativeWorkspaceRecords)$/},args=>({path:args.path,namespace:"test"}));
 b.onLoad({filter:/.*/,namespace:"test"},args=>({contents:args.path.endsWith("mailbox")?box:args.path.endsWith("fileTransfer")?
 'export const helperDevices=()=>[{id:window.lab.issuer,device:window.lab.device,label:"Север · Ноутбук"}];':
 args.path.endsWith("accountService")?'export const accountService={mailArchive:async()=>({data:null,check(){},save:async()=>{}})};':
 `export const workspaceRecords=()=>({linuxSites:true,async batch(bucket,[{key,value}]){
   if(key==="close")return [true];
   window.lab.requests++;
   const item={subject:"Летняя экспедиция",sender:"friend@example.org",uid:1,date:"03.06.2026"};
   if(key==="open"||key==="list")return [{session:"mock",expires:Date.now()+600000,items:[item],offset:0,count:1,validity:3,
     folder:value.folder??"INBOX",move:true,query:value.query??"",folders:[{key:"INBOX",label:"Входящие",kind:"inbox"},{key:"Sent",label:"Отправленные",kind:"sent"}]}];
   if(key==="read")return [{...item,text:"Завтра в 10? <img src=x>",files:[]}];
   if(key==="send")return [{accepted:true}];
   throw Error();
 }});`}));
 }}]});
for(const engine of [chromium,firefox]){
 const browser=await engine.launch({headless:true});
 try{
 for(const [width,height,theme] of [[360,760,"pulse"],[760,850,"folio"],[1280,790,"pulse"]]){
  const page=await browser.newPage({viewport:{width,height}});
  const errors=[];
  page.on("pageerror",err=>errors.push(err.message));
  page.setDefaultTimeout(5000);
  await page.route("**/*",route=>route.request().url()==="https://mail.test/"?
   route.fulfill({contentType:"text/html",body:'<!doctype html><html data-appearance="'+theme+'"><body class="altnet-client-layout" data-appearance="'+theme+'"><div id="root" style="height:100vh;width:100vw;padding:12px"></div></body></html>'}):route.abort());
  await page.goto("https://mail.test/");
  await page.addStyleTag({content:css});
  await page.addScriptTag({content:js.outputFiles[0].text});
  const shot=async label=>{
   const dims=await page.locator(".pm-mail").evaluate(el=>[el.clientWidth,el.scrollWidth,...[...el.querySelectorAll("article,aside")].map(x=>x.scrollWidth-x.clientWidth)]);
   assert.ok(dims[0]===dims[1]&&dims[2]<3&&dims[3]<3,JSON.stringify({width,label,dims}));
   if(engine===chromium)await page.screenshot({path:join(out,label+"-"+width+".png")});
  };
  await page.getByText("Карта экспедиции",{exact:true}).first().waitFor();
  await shot("list");
  await page.locator(".pm-item").first().click();
  await page.getByText("Ответить").waitFor();
  assert.equal(await page.locator(".pm-mail img").count(),0);
  await page.getByText(/Проверить 1/).click();
  await page.getByRole("link",{name:/Сохранить/}).waitFor();
  await shot("read");
  await page.getByText("Ответить").click();
  await page.getByLabel("Текст письма").fill("Договорились, встречаемся в 10.");
  await page.getByText("Сохранить",{exact:true}).click();
  await page.getByText("Черновик зашифрован и сохранён.").waitFor();
  await shot("compose");
  await page.getByText("Отправить",{exact:true}).click();
  await page.getByText("Проверить хранение").click();
  await page.getByText(/Хранение подтверждено/).waitFor();
  await page.getByText("К списку").click();
  await page.getByText("Написать",{exact:true}).click();
  await page.getByLabel("Кому",{exact:true}).fill("test@example.org");
  await page.getByText(/Обычная почта не подключена/).waitFor();
  assert.ok(await page.getByText("Отправить",{exact:true}).isDisabled());
  assert.equal(await page.locator("[data-external-mail]").count(),0);
  await page.evaluate(()=>window.lab.fast());
  await page.locator("[data-external-mail]").click();
  await page.locator("[data-mail-field=email]").waitFor();
  await shot("external-add");
  for(const [provider,domain] of [["gmail","gmail.com"],["yandex","yandex.com"],["microsoft","office365.com"]]){
    await page.locator("[data-mail-auth]").selectOption(provider);
    for(const service of ["imap","smtp"]){
      const field=page.locator("[data-mail-field="+service+"]");
      assert.equal(await field.isEditable(),false);
      assert.equal(await field.inputValue(),provider==="microsoft"?(service==="imap"?"outlook.office365.com":"smtp-mail.outlook.com"):service+"."+domain);
    }
    if(provider==="microsoft"){
      await page.locator("[data-mail-microsoft]").selectOption("smtp.office365.com");
      await page.locator("[data-mail-field=email]").fill("alias@outlook.com");
      assert.equal(await page.locator("[data-mail-field=smtp]").inputValue(),"smtp.office365.com");
    }
    const form=await page.locator(".em-setup").evaluate(el=>({
      display:getComputedStyle(el).display,
      save:el.querySelector("[data-mail-save]").getBoundingClientRect().bottom,
      fields:[...el.querySelectorAll("input,select")].map(x=>x.clientWidth)
    }));
    assert.equal(form.display,"grid");
    assert.ok(form.fields.every(w=>w>=230));
    if(width>=1200)assert.ok(form.save<height);
    await shot("oauth-"+provider);
  }
  await page.locator("[data-mail-auth]").selectOption("password");
  for(const [k,v] of Object.entries({email:"reader@example.org",imap:"imap.example.org",smtp:"smtp.example.org",gateway:"201:db8::1"}))
    await page.locator("[data-mail-field="+k+"]").fill(v);
  await page.locator("[data-mail-save]").click();
  await page.locator("[data-mail-connect]").waitFor();
  assert.equal(await page.evaluate(()=>window.lab.requests),0);
  await page.locator("[data-mail-connect]").click();
  await page.locator("[data-mail-search]").fill("Завтра");
  await page.locator("[data-mail-find]").click();
  await page.getByText(/Сбросить поиск/).waitFor();
  await shot("external-folders");
  await page.locator(".em-mail aside .pm-item").click();
  await page.locator("[data-mail-classify]").click();
  await page.locator("[data-mail-spam]").click();
  await page.locator(".em-mail aside .pm-item").click();
  await page.getByText(/Не спам ·/).waitFor();
  await page.getByText("Ответить",{exact:true}).waitFor();
  assert.equal(await page.locator(".em-mail img").count(),0);
  await shot("external-read");
  await page.getByText("Ответить",{exact:true}).click();
  assert.equal(await page.locator("[data-mail-to]").inputValue(),"friend@example.org");
  await page.locator("[data-mail-text]").fill("Встретимся завтра?");
  await shot("external-write");
  await page.locator("[data-mail-save-draft]").click();
  await page.locator(".em-mail aside .pm-item").click();
  assert.equal(await page.locator("[data-mail-text]").inputValue(),"Встретимся завтра?");
  await page.locator("[data-mail-send]").click();
  await page.getByText(/SMTP-сервер принял/).waitFor();
  await page.locator(".em-mail aside .pm-item").click();
  assert.equal(await page.locator("[data-local-body]").innerText(),"Встретимся завтра?");
  await page.locator("[data-mail-logout]").click();
  await page.locator("[data-mail-connect]").waitFor();
  assert.equal(await page.evaluate(()=>window.lab.requests),5);
  assert.deepEqual(errors,[]);
  console.log(engine.name(),width,"OK");
  await page.close();
 }
 }finally{await browser.close();}
}
