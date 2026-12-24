import { afterEach, describe, expect, it, vi } from "vitest";
import { onPanicModeChange, setPanicMode } from "./panic";

function environment(native = false) {
  const values = new Map<string, string>();
  const localStorage = {
    getItem: (key:string) => values.get(key) ?? null,
    setItem: (key:string,value:string) => values.set(key,value),
  };
  const page = Object.assign(new EventTarget(), {
    localStorage,
    location:{protocol:native?"resource:":"http:",hostname:"altnet-workspace",hash:""},
  });
  vi.stubGlobal("window",page);
  const event = (value:string,area:object = localStorage,key="altnet.panic.v1") => {
    page.dispatchEvent(Object.assign(new Event("storage"),{storageArea:area,key,newValue:value}));
  };
  return {values,event,page};
}

afterEach(()=>vi.unstubAllGlobals());
describe("panic across local tabs",()=>{
  it("updates once for the current tab and stops after unsubscribe",async()=>{
    environment();
    const update=vi.fn();
    const dispose=onPanicModeChange(update);
    await setPanicMode(true);
    dispose();
    await setPanicMode(false);
    expect(update.mock.calls).toEqual([[true]]);
  });
  it("observes a short panic and ignores delayed release while still active",()=>{
    const {values,event}=environment();
    const update=vi.fn();
    const dispose=onPanicModeChange(update);
    values.set("altnet.panic.v1","0");
    event("1");
    event("0");
    values.set("altnet.panic.v1","1");
    event("0");
    dispose();
    event("1");
    expect(update.mock.calls).toEqual([[true],[false],[true]]);
  });
  it("ignores other settings and session storage",()=>{
    const {event,page}=environment();
    const update=vi.fn();
    const dispose=onPanicModeChange(update);
    event("1",page.localStorage,"other");
    event("1",{});
    dispose();
    expect(update).not.toHaveBeenCalled();
  });
  it("does not grant access if storage becomes unreadable",()=>{
    const {event,page}=environment();
    const update=vi.fn();
    const dispose=onPanicModeChange(update);
    const area=page.localStorage;
    Object.defineProperty(page,"localStorage",{get(){throw Error("unavailable");}});
    event("0",area);
    dispose();
    expect(update.mock.calls).toEqual([[true]]);
  });
  it("keeps local storage independent from native policy",()=>{
    const {event}=environment(true);
    const update=vi.fn();
    const dispose=onPanicModeChange(update);
    event("1");
    event("0");
    dispose();
    expect(update).not.toHaveBeenCalled();
  });
});
