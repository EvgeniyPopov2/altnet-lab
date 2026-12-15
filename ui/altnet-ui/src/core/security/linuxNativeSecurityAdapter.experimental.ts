/** Linux QA adapter. Not wired to production UI or a real security boundary.
 * Native must independently validate the owner and stop its Tor process before
 * replying. Never fall back to localStorage on a missing/failed bridge. */
import {createNativeSecurityState,type NativeProfile,type NativeSecurityBridge} from './nativeSecurityState.experimental';
type Records={batch(bucket:string,changes:unknown[]):Promise<unknown>};
function result(value:unknown):unknown {
 if(!Array.isArray(value)||value.length!==1||!Object.hasOwn(value,0))throw Error('native state unavailable');
 return value[0];
}
export function createLinuxNativeSecurityAdapter(records?:Records){
 if(!records||typeof records.batch!=='function')return createNativeSecurityState(undefined);
 const invoke=async(op:string,value?:unknown)=>result(await records.batch('tor-lifecycle-qa',[{op,key:'current',...(value===undefined?{}:{value})}]));
 const bridge:NativeSecurityBridge={read:()=>invoke('status'),change:(profile,panic,expectedRevision)=>invoke('context',{profile,panic,expectedRevision}),
  lock:async()=>await invoke('lock')===true};
 const native=createNativeSecurityState(bridge);
 return Object.freeze({getSnapshot:native.getSnapshot,subscribe:native.subscribe,start:native.start,lock:native.lock,invalidate:native.invalidate,
  canUse:native.canUse,guard:native.guard,change:(profile:NativeProfile,panic:boolean)=>native.change(profile,panic)});
}
