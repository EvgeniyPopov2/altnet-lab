import {register} from "./qa-accounts.mjs";

// Only replace native/remote operations in the current disposable page.
// The production module, React state and event handlers still run in Vite.
export async function adapt(p,file,body){
  await p.route("**/src/"+file+".ts*",async r=>{
    const response=await r.fetch();
    if(!response.ok())throw Error("Vite fixture unavailable "+file);
    await r.fulfill({response,body:(await response.text())+"\n"+body+"\n"});
  });
}
export async function stage(p,url,fixture,names=["Юг","Запад"]){
  await p.goto(url+"tests/fixtures/platform-dialog.html");
  await p.evaluate(async()=>{
    localStorage.setItem("altnet.profile.v1","fast");
    await (await import("/src/core/identity/accountService.ts")).accountService.initialize();
  });
  await register(p,names,"fast");
  await p.evaluate(async file=>(await import("/tests/fixtures/"+file+".jsx")).mount(),fixture);
}

export async function pick(page,button,file){
  const [dialog]=await Promise.all([page.waitForEvent("filechooser"),button.click()]);
  await dialog.setFiles(file);
}
