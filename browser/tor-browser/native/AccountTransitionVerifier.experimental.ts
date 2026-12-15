/** Test-only validation for an ordinary update of an existing local account.
 * It is not an authorization to write: the native owner must separately check
 * its window, lock generation, profile and every old field in one CAS commit.
 * Registration, recovery, device replacement and imports use different paths.
 */
import {invitation, lockAccount, openAccountData, sameOrdinaryRecoveryState, unlockAccount, updateInvitation} from "../../../ui/altnet-ui/src/core/identity/account";
import {readBook} from "../../../ui/altnet-ui/src/core/identity/accountService";
import {validateStored} from "../../../ui/altnet-ui/src/core/identity/accountStore";

export async function verifyOrdinaryAccountTransition(previous:unknown, next:unknown, oldPassword:string, newPassword:string):Promise<boolean> {
  let oldSession:Awaited<ReturnType<typeof unlockAccount>>|undefined;
  let newSession:Awaited<ReturnType<typeof unlockAccount>>|undefined;
  try {
    const oldRow=validateStored(previous),newRow=validateStored(next);
    if(!oldRow || !newRow || oldRow.revision===Number.MAX_SAFE_INTEGER || newRow.revision!==oldRow.revision+1)return false;
    oldSession=await unlockAccount(oldRow.vault,oldPassword);
    newSession=await unlockAccount(newRow.vault,newPassword);
    if(!sameOrdinaryRecoveryState(oldSession,newSession))return false;
    for(const profile of ["anon","fast"] as const) {
      if(oldSession.personas[profile].id!==newSession.personas[profile].id ||
         oldSession.deviceIds[profile]!==newSession.deviceIds[profile])return false;
      // Verifies the complete signed chain and forbids forks, rollback and
      // resurrection of devices, while allowing a legitimate card extension.
      await updateInvitation(invitation(oldSession,profile),invitation(newSession,profile),profile);
    }
    await readBook(oldSession,oldRow);
    await readBook(newSession,newRow);
    // Both rows must retain the local storage key. Merely matching public root
    // IDs and device IDs must not allow replacing the encrypted address book.
    await openAccountData(newSession,oldRow.book);
    return true;
  } catch {return false;}
  finally {if(oldSession)lockAccount(oldSession);if(newSession)lockAccount(newSession);}
}
