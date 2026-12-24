// Fake native API for this one detached browser page. No device or network access.
import {createRoot} from "react-dom/client";
import {accountService as account} from "../../src/core/identity/accountService";
import ContactAirWindow from "../../src/components/rtc/ContactAirWindow";
import ContactVoice from "../../src/components/rtc/ContactVoice";
import VoiceAirRoom from "../../src/components/rtc/VoiceAirRoom";
import "../../src/index.css";

export function mount(){
  const profile=account.getSnapshot().profiles.fast;
  const member=c=>({id:c.id,name:c.callsign});
  const me=member(profile),contacts=profile.contacts.map(c=>({member:member(c),card:"fixture"}));
  const other=profile.contacts[0],sender=other.id;
  const trace=window.trace=[];
  let failed=true,camera=false,track,voice,side;
  const idle=()=>({room:null,delivery:{},roster:[],invite:null,state:{phase:"idle",muted:true},links:{mixedAccess:"blocked"}});
  let status=idle();
  const connect=(host=me.id,ids=[sender])=>{
    status={...idle(),room:"room",host,roster:[me.id,...ids],delivery:Object.fromEntries(ids.map(id=>[id,"accepted"])),
      state:{phase:"connected",muted:true,participants:ids.map(id=>({...contacts.find(c=>c.member.id===id).member,speaking:true,level:.4}))}};
  };
  window.offer=kind=>{
    if(kind==="network")status.networkInvites=[{id:"offer",sender,issuer:"qa"}];
    if(kind==="invite")status.invite={sender,room:crypto.randomUUID()};
    if(kind==="missed")status.missed=[{offer:"lost",sender,at:Math.floor(Date.now()/1000)}];
    if(kind==="claim")status.links.request={card:"test",pin:"fixture",code:"0000"};
    if(kind==="cancel")status.links.waiting="0000";
    if(kind==="ready")status.links.entryConnected=true;
    if(kind==="lost")status.state.phase="waiting";
    if(kind==="back")status.state.phase="connected";
    if(kind==="drop")window.dropTrack=true;
  };
  account.airBook=async()=>({me,contacts,own:"own"});
  account.receiveFastReputation=async()=>{};
  account.inspectLink=async()=>other;
  account.acceptLink=async()=>trace.push("accepted");
  account.checkAirInvite=async()=>[me,member(other)];
  account.verifyVoicePeer=async()=>({peer:other});
  account.verifyVoiceProof=async()=>{if(window.badProof)throw Error("Подпись отклонена");};
  const begin=kind=>{
    side=kind;
    trace.push(kind);
    return voice={phase:"checking",nonce:"test",peerNonce:"test",peerProof:"fixture"};
  };
  window.altNetVoice={
    identity:async()=>({localCert:"a",peerCert:"b"}),prove:async()=>{},
    dial:async()=>begin("dial"),listen:async()=>begin("listen"),
    status:async()=>{if(window.offline)throw Error("Потеря соединения");return {...voice};},
    verified:async()=>{voice={phase:side==="listen"?"incoming":"connected",muted:false};},
    leave:async()=>{voice={phase:"idle"};trace.push("leave");},
    accept:async()=>{voice.phase="connected";trace.push("accept");},
    mute:async value=>{voice.muted=value;trace.push("mute");},
    air:async(op,raw)=>{
      const args=JSON.parse(raw);
      if(op==="airEnable"){
        if(failed){failed=false;throw Error("Служба недоступна");}
        return {available:contacts.map(c=>c.member.id)};
      }
      if(op==="airPoll")return structuredClone(status);
      if(op==="airVideoFrames"||op.startsWith("airCamera")){
        if(op==="airCameraOn")camera=true;
        if(op==="airCameraOff")camera=false;
        return {active:camera,error:"",devices:{},frames:{}};
      }
      if(op==="airTrackPoll"){
        if(window.dropTrack){window.dropTrack=false;throw Error();}
        return {tracks:{},local:track,capture:{camera:true,screen:true}};
      }
      trace.push(op);
      switch(op){
        case "airTrackOpen":track={id:args.source,format:args.format};return track.id;
        case "airTrackStop":track=undefined;break;
        case "airLinkRoute":status.links.mixedAccess=args.enable?"allowed":"blocked";break;
        case "airLinkApprove":case "airLinkCancel":status.links={};break;
        case "airNetworkJoin":status.links={entryRoute:"tor",entryConnected:false};status.networkInvites=[];break;
        case "airNetworkDecline":status.networkInvites=[];break;
        case "airAccept":connect(sender);break;
        case "airDecline":case "airLeave":status=idle();break;
        case "airReadMissed":status.missed=[];break;
        case "airAdd":case "airCreate":
          if(args.contacts.length!==new Set(args.contacts).size||args.cards.length!==args.contacts.length+1)throw Error();
          connect(me.id,args.contacts);break;
        case "airMute":case "airUnmute":status.state.muted=op==="airMute";break;
      }
      return structuredClone(status);
    },
  };
  const host=document.body.appendChild(document.createElement("main"));
  createRoot(host).render(<>
    <ContactVoice profile="fast" contactId={sender}/>
    <VoiceAirRoom native={window.altNetVoice} profile="fast" channel="Зал" server="Тест" allowed/>
    <ContactAirWindow enabled/>
  </>);
}
