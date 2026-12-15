import { chromium, firefox, webkit } from 'playwright';
import { createHash } from 'node:crypto';
const js="document.body.dataset.loaded='yes';";
const hash=createHash('sha256').update(js).digest('base64');
for(const [name,engine,options] of [['chrome',chromium,{executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}],['firefox',firefox,{}],['webkit',webkit,{}]]) {
 const browser=await engine.launch(options), page=await browser.newPage();
 await page.goto('http://127.0.0.1:5179/');
 await page.evaluate(({js,hash})=>{
  const css='data:text/css;base64,'+btoa('#a{color:rgb(3, 4, 5)}');
  const script='data:text/javascript;base64,'+btoa(js);
  const f=document.createElement('iframe');f.id='probe';f.sandbox='allow-scripts';
  f.srcdoc=`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${hash}'; style-src data:; style-src-attr 'none'; connect-src 'none'"><link rel="stylesheet" href="${css}"><body><div id="a">Text</div><script src="${script}" crossorigin="anonymous" integrity="sha256-${hash}"></script></body>`;
  document.body.append(f);
 },{js,hash});
 await page.waitForTimeout(700);
 const frame=page.frames().find(f=>f.url()==='about:srcdoc');
 console.log(name,await frame.locator('body').getAttribute('data-loaded'),await frame.locator('#a').evaluate(e=>getComputedStyle(e).color));
 await browser.close();
}
