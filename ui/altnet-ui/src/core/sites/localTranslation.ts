import manifest from "./translationModels.json";
export type Language="ru"|"en";
export type TranslationState="busy"|"done"|"original"|"failed";
export type Translation={target:Language;report:(state:TranslationState)=>void};

// Модель получает только строки. Адрес, идентификаторы профиля и HTML в неё не передаются.
function modelBase(){
  const url = new URL("/translation/",location.href);
  if(!["https:","http:","resource:"].includes(url.protocol)||url.host!==location.host)throw Error();
  return url;
}
async function buffers(from:Language,to:Language,signal:AbortSignal){
  const pair=from+to;
  async function part(kind:string){
    const res=await fetch(new URL(pair+"-"+kind+".bin",modelBase()),{signal,mode:"same-origin",credentials:"omit",redirect:"error",referrerPolicy:"no-referrer"});
    if(!res.ok)throw Error();
    const bytes=await res.arrayBuffer();
    if(bytes.byteLength>8388608)throw Error();
    return bytes;
  }
  async function file(kind:string){
    const chunks=kind==="model"?["model-0","model-1","model-2"]:[kind];
    const bytes=await new Blob(await Promise.all(chunks.map(part))).arrayBuffer();
    const entry=Object.entries(manifest).find(([name])=>name.startsWith(kind+".")&&name.includes("."+pair+"."));
    if(!entry||bytes.byteLength!==entry[1][0])throw Error();
    const digest=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
    if(Array.from(digest,b=>b.toString(16).padStart(2,"0")).join("")!==entry[1][1])throw Error();
    return bytes;
  }
  const [model,shortlist,vocab]=await Promise.all(["model","lex","vocab"].map(file));
  return {model,shortlist,vocabs:[vocab]};
}

export async function localTranslate(texts:string[],to:Language,signal:AbortSignal){
  const from=to==="ru"?"en":"ru",pair={from,to};
  const data=await buffers(from,to,signal);
  signal.throwIfAborted();
  const worker=new Worker(new URL("translator-worker.js",modelBase()));
  let seq=0;
  function call(name:string,args:unknown[],transfer:ArrayBuffer[]=[]){
    return new Promise<unknown>((resolve,reject)=>{
      signal.throwIfAborted();
      const id=++seq;
      const fail=()=>{signal.removeEventListener("abort",fail);reject(Error());};
      signal.addEventListener("abort",fail,{once:true});
      worker.onerror=worker.onmessageerror=fail;
      worker.onmessage=({data})=>{
        if(data?.id!==id||data.error)return fail();
        signal.removeEventListener("abort",fail);
        resolve(data.result);
      };
      worker.postMessage({id,name,args},transfer);
    });
  }
  try{
    await call("initialize",[{useNativeIntGemm:false,cacheSize:0}]);
    await call("loadTranslationModel",[pair,data],[data.model,data.shortlist,...data.vocabs]);
    const translated:string[]=[];
    for(let i=0;i<texts.length;i+=8){
      const batch=texts.slice(i,i+8).map(text=>({text,html:false,qualityScores:false}));
      const output=await call("translate",[{models:[pair],texts:batch}]);
      if(!Array.isArray(output)||output.length!==batch.length)throw Error();
      for(const row of output){
        const text=row?.target?.text;
        if(typeof text!=="string"||!text.trim()||text.length>12000)throw Error();
        translated.push(text.trim());
      }
    }
    return translated;
  }finally{worker.terminate();}
}

export function wantsTranslation(text:string,target:Language){
  if(/^(?:[a-z]+:\/\/|www\.|[\w.+-]+@|bafy[a-z0-9]{24})/i.test(text))return false;
  const en=text.match(/[a-z]/gi)?.length??0,ru=text.match(/[а-яё]/gi)?.length??0;
  return target==="ru"?en>=3&&en>ru*2:ru>=3&&ru>en*2;
}

// На входе инертный, уже очищенный документ. Запись произвольной разметки запрещена.
export async function translatePage(root:DocumentFragment,options:Translation,signal:AbortSignal){
  const {target,report}=options;
  signal.throwIfAborted();
  report("busy");
  const nodes:Text[]=[],groups:string[][]=[];
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  let length=0;
  try{
    while(walker.nextNode()){
      const node=walker.currentNode as Text,el=node.parentElement;
      if(el&&(el.namespaceURI!=="http://www.w3.org/1999/xhtml"||
        el.closest("svg,math,script,style,title,noscript,textarea,template,code,pre,kbd,samp,xmp,iframe,noembed,noframes,plaintext,[contenteditable],[hidden],[translate=no],.notranslate")))continue;
      const text=node.data.trim();
      if(!wantsTranslation(text,target))continue;
      length+=text.length;
      if(length>64000||nodes.length>=1000)throw Error();
      const chunks:string[]=[];
      let left=text;
      while(left.length>900){
        const i=left.lastIndexOf(" ",900);
        if(i<1)throw Error();
        chunks.push(left.slice(0,i));left=left.slice(i+1);
      }
      if(left)chunks.push(left);
      nodes.push(node);groups.push(chunks);
    }
    if(!nodes.length){report("original");return;}
    const source=[...new Set(groups.flat())];
    const result=await localTranslate(source,target,AbortSignal.any([signal,AbortSignal.timeout(60000)]));
    signal.throwIfAborted();
    const map=new Map(source.map((s,i)=>[s,result[i]]));
    nodes.forEach((node,i)=>{
      const translated=groups[i].map(chunk=>map.get(chunk)).join(" ");
      node.data=node.data.replace(node.data.trim(),()=>translated);
    });
    report("done");
  }catch{signal.throwIfAborted();report("failed");}
}
