/* Test-only Gecko Subprocess adapter. Do not install or expose to content.
 * It runs a fixed synthetic test script; it does not start or control Tor.
 */
import {Subprocess} from 'resource://gre/modules/Subprocess.sys.mjs';
import {setTimeout,clearTimeout} from 'resource://gre/modules/Timer.sys.mjs';

export const testGeckoTimers=Object.freeze({setTimeout,clearTimeout});

export async function spawnTestGeckoChild({script,verify,mode='normal'}) {
  if(Services.appinfo.OS!=='Linux'||typeof script!=='string'||!/^\/dev\/shm\/altnet-[A-Za-z0-9._/-]+\/(?:(?:tor-(?:ack|live-ack)|local-mtls-ingress|private-tor-mtls-ingress)-child|external-tor-mtls-(?:sender|receiver))\.experimental\.py$/.test(script)||
     script.includes('/../')||!['normal','bad-exit','bad-stderr','extra-output','hang-lock','prepared-peer'].includes(mode)||
     (script.includes('/external-tor-mtls-')&&mode!=='normal')||
     typeof verify!=='function'||await verify(script)!==true)throw Error('test child unavailable');
  const flag=mode==='prepared-peer'?'--use-prepared-peer':'--'+mode;
  const proc=await Subprocess.call({command:'/usr/bin/python3',arguments:['-I','-B',script,...(mode==='normal'?[]:[flag])],stderr:'pipe'});
  let onData=null,onExit=null,ended=false,backlog='',problem=false;
  const stdout=(async()=>{
    try {let part;while((part=await proc.stdout.readString())){
      if(typeof part!=='string'||part.length>8192)throw Error('bad output');
      if(onData)onData(part);else {backlog+=part;if(backlog.length>8192)throw Error('bad output');}
    }}catch{problem=true;throw Error('stdout failed');}
  })();
  const stderr=proc.stderr?(async()=>{try{let part;while((part=await proc.stderr.readString())){if(part)problem=true;}}catch{problem=true;throw Error('stderr failed');}})():Promise.reject(Error('stderr pipe unavailable'));
  // Only announce exit after the process has exited and ALL readable pipes EOF.
  // allSettled is essential: a broken pipe must not masquerade as process
  // termination while wait() or the other pipe is still running. A pipe
  // error rejects wait rather than returning a normal "unclean exit" value.
  const finished=Promise.allSettled([proc.wait(),stdout,stderr]).then(results=>{
    ended=true;onExit?.();
    if(results.some(result=>result.status==='rejected'))throw Error('process or pipe closure unconfirmed');
    return Object.freeze({terminated:true,eof:true,clean:results[0].value?.exitCode===0&&!problem});
  });
  // The consumer may attach later; prevent an early pipe failure from
  // producing an unhandled rejection while retaining the rejecting promise.
  finished.catch(()=>{});
  return Object.freeze({
    write:line=>proc.stdin.write(line),
    onData(fn){if(onData||typeof fn!=='function')throw Error('invalid reader');onData=fn;if(backlog){const part=backlog;backlog='';fn(part);}},
    // Notification means "terminal result or read/wait failure", never a
    // proof of exit by itself. Only wait() provides the explicit status.
    onExit(fn){if(onExit||typeof fn!=='function')throw Error('invalid listener');onExit=fn;if(ended)fn();},
    kill(){try{Promise.resolve(proc.kill(0)).catch(()=>{});}catch{}},
    async wait(ms){let timer;try{return await Promise.race([finished,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('child timeout')),ms);})]);}finally{clearTimeout(timer);}},
  });
}
