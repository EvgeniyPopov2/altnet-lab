import {createRoot} from "react-dom/client";
import {resourceFrom} from "../../src/core/sites/networkPlan";
import {QueueContext} from "../../src/components/downloadContext";
import NetworkCenter from "../../src/components/NetworkCenter";
import {AddTransfer,TransferList} from "../../src/components/DownloadCenter";
import {createSitePackage} from "../../src/core/sites/ipfsSitePackage";
import "../../src/index.css";

export async function mount(){
  const {root}=await createSitePackage("Маяк",[{path:"index.html",title:"Свет",html:"<p>Порт</p>"}]);
  window.cid=root;
  Object.defineProperty(navigator,"clipboard",{value:{writeText:async t=>window.trace.push(t)}});
  let state={online:false,items:[{root,title:"Маяк",done:5,total:20}],finished:[{root,title:"Архив",total:30}],
    limit:0,paused:false,retries:{[root]:{at:Date.now()+10000}},activity:{points:[],total:{incoming:0,outgoing:0}},
    budget:{limitMiB:0,received:100,sent:0,mode:"auto",month:"2026-02"},schedule:{days:127,enabled:false,start:0,end:10}};
  const listeners=new Set();
  const update=window.update=delta=>{state={...state,...delta};for(const fn of listeners)fn();};
  window.resource=mode=>update({resources:resourceFrom({cpu:null,battery:null,draining:null,free:null,
    link:"unknown",flags:[mode==="hold"?"cpu":"disk"],limit:0,hold:mode==="hold",full:mode==="full"})});
  window.changeJob=delta=>update({items:[{...state.items[0],...delta}]});
  window.blockBudget=blocked=>update({budget:{...state.budget,blocked}});
  const queue={profile:"fast",subscribe:f=>{listeners.add(f);return()=>listeners.delete(f);},snapshot:()=>state,
    sample:async()=>{},reload:async()=>update({online:true}),control:async(op,k)=>{window.trace.push([op,k]);return true;},
    enqueue:async v=>{window.trace.push(v.title);return true;},
    budget:async b=>{update({budget:{...state.budget,...b}});return true;}};
  createRoot(document.body.appendChild(document.createElement("main"))).render(
    <QueueContext.Provider value={queue}><NetworkCenter>
      <AddTransfer/><TransferList onOpen={u=>window.trace.push(u)}/>
    </NetworkCenter></QueueContext.Provider>);
}
