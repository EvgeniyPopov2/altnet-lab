/* Изолированная модель привилегированного владельца. К приложению не подключена.
 * Все зависимости создаются только native-кодом, не страницей: read() читает
 * действующую запись; verify() проверяет полный vault; isOwner() проверяет
 * реальный Browser/innerWindowId; stopNetwork() закрывает принадлежащие потоки.
 * Старый IPC put, создание/восстановление, парольный диалог, panic и Windows
 * должны быть отдельно объединены в привилегированном мосту до использования.
 */
export function createNativeAccountAuthority({gate,read,verify,isOwner,stopNetwork}) {
  if(!gate || ![read,verify,isOwner,stopNetwork].every(fn=>typeof fn==="function"))throw Error("authority unavailable");
  let epoch=0,profile=null,panic=true,locked=true,pending=0,poisoned=false,failures=0;
  const ownerValid=(owner,inner)=>owner!==null && (typeof owner==="object" || typeof owner==="function") &&
    Number.isSafeInteger(inner) && inner>0 && isOwner(owner,inner)===true;
  const readable=()=>profile==="anon" && !panic && pending===0 && !poisoned;
  async function barrier(change) {
    // Permission is revoked before any await. The caller must wait for this
    // barrier before reporting that the account is actually locked.
    epoch++;locked=true;pending++;const seenFailures=failures;
    let gateResult;
    try {gateResult=Promise.resolve(change());}catch {gateResult=Promise.reject(Error("gate failed"));}
    // Both operations must settle: a failed gate must not acknowledge while
    // network teardown is still pending, and vice versa.
    const results=await Promise.allSettled([gateResult,Promise.resolve().then(()=>stopNetwork())]);
    pending--;
    if(results.some(result=>result.status==="rejected")) {
      poisoned=true;failures++;throw Error("account lock not confirmed");
    }
    if(pending===0 && failures===seenFailures)poisoned=false;
  }
  const revoke=()=>barrier(()=>gate.close());
  return Object.freeze({
    async setContext(nextProfile,nextPanic) {
      if(!["anon","fast"].includes(nextProfile) || typeof nextPanic!=="boolean")throw Error("invalid context");
      if(profile===nextProfile && panic===nextPanic){if(pending || poisoned)throw Error("account lock not confirmed");return;}
      profile=nextProfile;panic=nextPanic;
      await barrier(()=>gate.setContext(nextProfile,nextPanic));
    },
    async lock() {await revoke();},
    async unlock(owner,inner,password) {
      let issued=false;
      try {
        if(!readable() || !ownerValid(owner,inner) || typeof password!=="string")return null;
        const before=read();
        if(!before || !Number.isSafeInteger(before.revision) || typeof before.vault!=="string")return null;
        const revision=before.revision,vault=before.vault,started=epoch;
        if(await verify(vault,password)!==true)return null;
        if(!readable() || epoch!==started || !ownerValid(owner,inner))return null;
        const current=read();
        if(!current || current.revision!==revision || current.vault!==vault || !readable() ||
            epoch!==started || !ownerValid(owner,inner))return null;
        // No await between final privileged checks and gate token issuance.
        const token=gate.verifiedUnlock(owner,inner);issued=true;
        if(!readable() || epoch!==started || !ownerValid(owner,inner)){await revoke();return null;}
        locked=false;return token;
      } catch {if(issued)try{await revoke();}catch{}return null;}
    },
    write(owner,inner,token,expected,next) {
      if(locked || !readable() || !ownerValid(owner,inner))throw Error("account locked");
      return gate.run(owner,inner,token,expected,next);
    },
  });
}
