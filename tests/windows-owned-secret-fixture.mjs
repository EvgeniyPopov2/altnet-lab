// Только одноразовый профиль Gecko. Пароль и пробная строка не покидают проверку.
import {createTestTorGate} from "../browser/tor-browser/native/TorGateOverlay.experimental.mjs";
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from "../browser/tor-browser/native/AccountFullVerifier.experimental.ts";
import {verifyOrdinaryAccountTransition} from "../browser/tor-browser/native/AccountTransitionVerifier.experimental.ts";
import {createAccount,unlockAccount,lockAccount,sealAccountData,sealReputationData} from "../ui/altnet-ui/src/core/identity/account.ts";

export async function begin({storage,panel,inner,attach,restart,stopNetwork,edited}) {
  const password=restart?"synthetic-windows-replacement-82":"synthetic-windows-qa-only-81";
  let answer=password,gate;
  const current=attach(async()=>{
    await gate.runtime.lock();
    return true;
  });
  const names=sql=>sql.replaceAll("tor_secret_qa","tor_secret_v1").replaceAll("tor_anchor_qa","tor_anchor_v1");
  gate=createTestTorGate({storage:{
    executeSimpleSQL:sql=>storage.executeSimpleSQL(names(sql)),
    createStatement:sql=>storage.createStatement(names(sql)),
  },
    isOwner:(who,id)=>who===panel && id===inner && current(),
    readContext:()=>({profile:"anon",panic:false,revision:1,sessionLocked:!current()}),
    applyContext:()=>{throw Error("unexpected switch")},verify:identifyFullNativeAccount,
    verifyRecord:verifyNativeRecordIntegrity,verifyTransition:verifyOrdinaryAccountTransition,
    promptPassword:async()=>answer,stopNetwork});
  const secret="synthetic-locked-windows-check-81";
  if(restart && edited){
    const q=storage.createStatement("SELECT revision,vault FROM account_v1 WHERE slot=1");
    let session;
    try {
      if(!q.executeStep()||q.row.revision!==3)throw Error("wrong revision");
      session=await unlockAccount(q.row.vault,password);
      if(session.personas.anon.callsign!=="QA-Edit"||session.personas.anon.name!=="QA Windows")
        throw Error("wrong profile");
    } finally {q.finalize();if(session)lockAccount(session);}
  }
  if(!restart){
    const own=await createAccount({password,name:"Test",callsign:"Windows",deviceName:"QA"});
    try {
      const row={revision:1,vault:own.vault,
        book:await sealAccountData(own.session,JSON.stringify({anon:[],fast:[]})),
        reputation:await sealReputationData(own.session,JSON.stringify({reputation:{anon:[],fast:[]}}))};
      if(!await gate.legacyPut(panel,inner,0,row) || !await gate.runtime.unlock(panel,inner))
        throw Error("cannot initialize account");
      const bytes=new TextEncoder().encode(secret);
      try{await gate.runtime.replaceFromNative(panel,inner,bytes);}finally{bytes.fill(0);}
    } finally {lockAccount(own.session);}
  }
  answer=restart?"synthetic-windows-qa-only-81":"wrong-password-qa";
  let rejected=false;
  try {rejected=!await gate.runtime.unlock(panel,inner);}catch{rejected=true;}
  answer=password;
  if(!rejected || !await gate.runtime.unlock(panel,inner))throw Error("incorrect unlock");
  if(!await gate.runtime.inspectNativeSecret(panel,inner,bytes=>new TextDecoder().decode(bytes)===secret))
    throw Error("incorrect stored bytes");
  const claim=gate.runtime.claimForNative(panel,inner);
  return async()=>{
    let revoked=false;
    try {claim.check();}catch{revoked=true;}
    return revoked && !current() && !await gate.runtime.unlock(panel,inner);
  };
}
