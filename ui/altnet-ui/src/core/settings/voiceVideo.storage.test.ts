import { afterEach, expect, it, vi } from "vitest";
import {getDefaultVoiceVideoSettings, readVoiceVideoSettings, writeVoiceVideoSettings} from "./voiceVideo";

afterEach(()=>vi.unstubAllGlobals());

it.each(["anon","fast"] as const)("keeps %s settings usable if the storage getter or read is denied",profile=>{
  const deny=()=>{throw new DOMException("Storage denied","SecurityError");};
  const defaults=getDefaultVoiceVideoSettings(profile);
  for(const fake of [{get localStorage(){return deny();}},{localStorage:{getItem:deny,setItem:deny}}]){
    vi.stubGlobal("window",fake);
    expect(readVoiceVideoSettings(profile)).toEqual(defaults);
    expect(writeVoiceVideoSettings(profile,defaults)).toBe(false);
  }
});

it("does not copy settings from the other profile or overwrite damaged data",()=>{
  const setItem=vi.fn();
  const values:Record<string,string>={anon:"{",fast:JSON.stringify({
    micVolume:-1,vadThreshold:101,highPriorityPackets:"yes",inputMode:"ptt",cameraDeviceId:"camera-test"
  })};
  vi.stubGlobal("window",{localStorage:{getItem:(key:string)=>values[key.split(".").pop()!],setItem}});
  expect(readVoiceVideoSettings("fast")).toEqual({...getDefaultVoiceVideoSettings("fast"),
    micVolume:0,vadThreshold:100,cameraDeviceId:"camera-test",inputMode:"ptt"});
  expect(readVoiceVideoSettings("anon")).toEqual(getDefaultVoiceVideoSettings("anon"));
  expect(setItem).not.toHaveBeenCalled();
});
