import {afterEach,expect,it,vi} from "vitest";
import {watchCopies} from "./watchCopies";

afterEach(()=>{vi.unstubAllGlobals();vi.useRealTimers();});

it("объединяет уведомления, повторяет чтение после записи и отключает таймеры",async()=>{
  vi.useFakeTimers();
  const doc=Object.assign(new EventTarget(),{hidden:false});
  const win=Object.assign(new EventTarget(),{setInterval,clearInterval,setTimeout,clearTimeout});
  vi.stubGlobal("document",doc);
  vi.stubGlobal("window",win);
  let finish=()=>{};
  const read=vi.fn(async()=>{}).mockImplementationOnce(()=>new Promise<void>(resolve=>{finish=resolve;}));
  const stop=vi.fn();
  const close=watchCopies(read,12000,stop);
  const notify=()=>win.dispatchEvent(new Event("altnet:copies-changed"));
  notify();notify();
  await vi.advanceTimersByTimeAsync(250);
  expect(read).toHaveBeenCalledTimes(1);
  notify();
  await vi.advanceTimersByTimeAsync(500);
  expect(read).toHaveBeenCalledTimes(1);
  finish();
  await vi.advanceTimersByTimeAsync(250);
  expect(read).toHaveBeenCalledTimes(2);
  doc.hidden=true;notify();
  await vi.advanceTimersByTimeAsync(12000);
  expect(read).toHaveBeenCalledTimes(2);
  doc.hidden=false;
  doc.dispatchEvent(new Event("visibilitychange"));
  expect(read).toHaveBeenCalledTimes(3);
  notify();close();notify();
  await vi.advanceTimersByTimeAsync(13000);
  expect(read).toHaveBeenCalledTimes(3);
  expect(stop).toHaveBeenCalledOnce();
  expect(vi.getTimerCount()).toBe(0);
});
