"""Generate *test-only* Gecko modules. Never install these into the client.

Output must be a new directory under the user's AltNet QA area on H:. The
password dialog and stopNetwork callback are provided by the test harness.
This overlay does not add a real Tor process or change the user's profile.
"""
from pathlib import Path
import argparse

REPO=Path(__file__).resolve().parents[1]
QA=Path('H:/CodexData/Projects/Altnet 2.0/reputation-vm-qa').resolve()


def replace_once(text,before,after):
    if text.count(before)!=1:raise RuntimeError('Unexpected browser source; overlay not created')
    return text.replace(before,after,1)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('destination',type=Path);args=parser.parse_args()
    dest=args.destination.resolve()
    if not dest.is_relative_to(QA) or dest==QA or dest.exists():raise ValueError('Need a new folder below the H: QA directory')
    native=REPO/'browser/tor-browser/native'
    source=(native/'WorkspaceRecords.sys.mjs').read_text(encoding='utf-8')
    source=replace_once(source,'const BUCKETS =', '''import {createTestTorGate} from "moz-src:///browser/components/abouttor/TorGateOverlay.experimental.mjs";
let qaTorGate=null;
// Chrome-only test hook, exists only in this isolated overlay.
export function installQaTorGate(panel, deps) {
  if(Services.appinfo.OS==='WINNT')throw Error('Windows context is not bound to native state');
  if(qaTorGate || !panel?.isConnected)throw Error('test gate unavailable');
  accountOperation([{op:'read',key:'current'}]);
  const valid=(owner,inner)=>owner===panel && panel.isConnected && panel.browsingContext?.top===panel.browsingContext &&
    panel.browsingContext?.currentWindowGlobal?.innerWindowId===inner &&
    panel.browsingContext.currentWindowGlobal.documentPrincipal.originNoSuffix==='resource://altnet-workspace';
  qaTorGate=createTestTorGate({storage:localDatabase(),isOwner:valid,
    readContext:()=>({profile:selectedProfile(),panic:localOperation('panel','get','altnet.panic.v1')==='1'}),
    applyContext:(next,guard)=>{const db=localDatabase();db.executeSimpleSQL('BEGIN IMMEDIATE');try{guard();
      localOperation('panel','set','altnet.profile.v1',next.profile);localOperation('panel','set','altnet.panic.v1',next.panic?'1':'0');
      guard();db.executeSimpleSQL('COMMIT');}catch(e){try{db.executeSimpleSQL('ROLLBACK');}catch{}throw e;}},
    verify:deps.verify,verifyRecord:deps.verifyRecord,verifyTransition:deps.verifyTransition,prepareMerge:deps.prepareMerge,stopNetwork:deps.stopNetwork,promptPassword:deps.promptPassword});
  return qaTorGate;
}
const BUCKETS =''')
    source=replace_once(source,'    const {op,key,value} = msg.data;\n    if (role === "panel"', '''    const {op,key,value} = msg.data;
    if(qaTorGate && role==='panel' && ['altnet.profile.v1','altnet.panic.v1'].includes(key) && op!=='get')throw Error('use async lifecycle');
    if (role === "panel"''')
    source=replace_once(source,'  const receive = msg => {\n    const bc = panel.browsingContext', '  const receive = async msg => {\n    const bc = panel.browsingContext')
    source=replace_once(source,'      const [value] = accountOperation([{op,key:"current",value:{expected,next}}]);\n      reply = {id,inner,ok:true,value};', '''      let value;
      if(qaTorGate && op==='put') {
        if(!encryptedAccountField(next?.vault)||!encryptedAccountField(next?.book)||(next?.reputation!==undefined&&!encryptedAccountField(next.reputation)))throw Error('invalid account');
        value=await qaTorGate.legacyPut(panel,inner,expected,next);
      } else if(qaTorGate && op==='gate-lock') {await qaTorGate.lock(panel,inner);value=true;}
      else if(qaTorGate && op==='gate-context') {await qaTorGate.changeContext(panel,inner,next);value=true;}
      else [value]=accountOperation([{op,key:'current',value:{expected,next}}]);
      if(panel.browsingContext?.currentWindowGlobal?.innerWindowId!==inner)throw Error('closed owner');
      reply = {id,inner,ok:true,value};''')
    source=replace_once(source,'      reply = {inner,id,ok:true,value:accountOperation(changes)};', '''      if(qaTorGate && changes?.[0]?.op==='put') {
        const {expected,next}=changes[0].value??{};
        if(!encryptedAccountField(next?.vault)||!encryptedAccountField(next?.book)||(next?.reputation!==undefined&&!encryptedAccountField(next.reputation)))throw Error('invalid account');
        reply={inner,id,ok:true,value:[await qaTorGate.legacyPut(msg.target,inner,expected,next)]};
      } else reply = {inner,id,ok:true,value:accountOperation(changes)};''')
    source=replace_once(source,'    } else if (role === "panel" && bucket === "bridge-settings") {', '''    } else if(role==='panel' && bucket==='tor-lifecycle-qa' && qaTorGate) {
      if(!Array.isArray(changes)||changes.length!==1)throw Error('invalid request');
      if(changes[0]?.op==='lock')await qaTorGate.lock(msg.target,inner);
      else if(changes[0]?.op==='context')await qaTorGate.changeContext(msg.target,inner,changes[0].value);
      else throw Error('invalid request');
      reply={inner,id,ok:true,value:[true]};
    } else if (role === "panel" && bucket === "bridge-settings") {''')
    frame=(native/'AccountRecordsFrame.js').read_text(encoding='utf-8')
    frame=replace_once(frame,'    Object.defineProperty(page, "altNetAccount",', '''    Cu.exportFunction((op,next) => {
      if(!['lock','context'].includes(op))throw new Error('Unsupported lifecycle operation');
      return call('gate-'+op,undefined,next);
    }, api, {defineAs:'qaLifecycle'});
    Object.defineProperty(page, "altNetAccount",''')
    dest.mkdir(parents=True)
    (dest/'WorkspaceRecords.sys.mjs').write_text(source,encoding='utf-8')
    (dest/'AccountRecordsFrame.js').write_text(frame,encoding='utf-8')
    print('Generated isolated test overlay modules:',dest)


if __name__=='__main__':main()
