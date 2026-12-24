// Только одноразовый стенд Vite. Настоящие разрешения приложения не меняются.
export async function desktop(p,files){
  for(const name of files)await p.route(u=>u.protocol==="http:"&&u.hostname==="127.0.0.1"&&u.pathname==="/src/"+name+".tsx",async r=>{
    const response=await r.fetch({maxRedirects:0});
    if(!response.ok())throw Error("Не удалось открыть компонент тестового стенда "+name);
    const source=await response.text();
    if(!source.includes("resource:"))throw Error("Не найдено условие окружения "+name);
    await r.fulfill({response,body:source.replaceAll(/(?:window\.)?location\.protocol/g,'"resource:"')
      .replaceAll(/(?:window\.)?location\.hostname/g,'"altnet-workspace"')});
  });
}
export async function rig(p,url,name){
  await p.goto(url+"tests/fixtures/platform-dialog.html");
  await p.evaluate(async file=>{
    window.trace=[];
    window.runtime=await import("/tests/fixtures/"+file+".jsx");
    await window.runtime.mount();
  },name);
}
export const last=p=>p.evaluate(()=>window.trace.at(-1));
