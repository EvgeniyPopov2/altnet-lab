import {createRoot} from "react-dom/client";
import {createSitePackage} from "../../src/core/sites/ipfsSitePackage";
import {Storage} from "../../src/components/NetworkStorage";
import TorCopies from "../../src/components/TorCopies";
import {Custody} from "../../src/components/identity/FileCustody";
import "../../src/index.css";

export async function mount(){
  const {root,car}=await createSitePackage("Широта",[{path:"index.html",title:"Широта",html:"<p>Порт</p>"}]);
  window.site={root,car:Array.from(car)};
  const space={quota:2**30,reserve:2**30,items:[],free:4*2**30,additional:2**30,used:0,online:true};
  const fast={...space,directory:"/test",contacts:{automatic:false,distribute:false}};
  window.altNetRecords={linuxSites:true,batch:async (store,[{op,key,value}])=>{
    window.trace.push([store,op,key]);
    if(store==="tor-replica-settings")return [space];
    if(store!=="replica-settings")throw Error();
    if(op==="configure")fast.quota=value.quota*2**30;
    if(op==="pin"){
      if(!(value instanceof ArrayBuffer)||!value.byteLength)throw Error();
      fast.items=[{cid:key,bytes:value.byteLength}];fast.count=1;
    }
    return [structuredClone(fast)];
  }};
  createRoot(document.body.appendChild(document.createElement("main"))).render(<>
    <Storage embedded/><TorCopies embedded/>
    <Custody profile="fast" peer={{device:"qa",id:"contact"}}/>
  </>);
}
