import {StrictMode, useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import AirMediaControls from "../../src/components/rtc/AirMediaControls";
import AirTracks from "../../src/components/rtc/AirTracks";
import "../../src/index.css";
import "../../src/workspaceAppearance.css";
import "../../src/components/rtc/voiceAir.css";

function Fixture() {
  const [settings,setSettings]=useState({room:"hd-room",connected:true,device:"video0",resume:true});
  useEffect(()=>{
    const update=(event:Event)=>setSettings(old=>({...old,...(event as CustomEvent).detail}));
    window.addEventListener("hd-fixture",update);
    return ()=>window.removeEventListener("hd-fixture",update);
  },[]);
  return <div className="altnet-client-layout" data-appearance="pulse" style={{minHeight:"100vh"}}><main className="air-dialog" style={{margin:"24px auto"}}>
    <header className="air-head"><span>Маяк · личный звонок</span></header>
    <div className="air-sheet"><div className="air-title"><h2>Эфир</h2></div>
    {location.search==="?tracks" ? <section className="air-media"><AirTracks {...settings} names={{friend:"Маяк"}} camera={false}/></section> :
      <AirMediaControls room={settings.room} connected={settings.connected} names={{friend:"Маяк"}}/>}
    </div>
  </main></div>;
}
createRoot(document.getElementById("root")!).render(<StrictMode><Fixture/></StrictMode>);
