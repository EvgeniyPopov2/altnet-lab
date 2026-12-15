/**
 * Экспериментальная проверка целой учётной записи, не подключена к Gecko.
 * Повторно использует действующую разблокировку: проверяет JWE, структуру,
 * подписанные цепочки и активное устройство для обоих профилей.
 *
 * Будущий привилегированный владелец обязан самостоятельно прочитать vault
 * из доверенного хранилища и после await повторно сверить его, ревизию, окно,
 * профиль и состояние блокировки. Переданный страницей vault не является
 * доказательством прав. Строки JS и временные объекты нельзя гарантированно
 * стереть из памяти; это ограничение нужно учесть до подключения к продукту.
 */
import {lockAccount, unlockAccount} from "../../../ui/altnet-ui/src/core/identity/account";
import {readBook} from "../../../ui/altnet-ui/src/core/identity/accountService";
import {validateStored} from "../../../ui/altnet-ui/src/core/identity/accountStore";

export async function verifyFullNativeAccount(vault:string,password:string):Promise<boolean> {
  let session:Awaited<ReturnType<typeof unlockAccount>>|undefined;
  try {
    session=await unlockAccount(vault,password);
    return true;
  } catch {
    // Никогда не возвращать текст ошибки, пароль, содержимое vault или ключи.
    return false;
  } finally {
    if(session)lockAccount(session);
  }
}

/** Только для привилегированного хранилища: проверяет полный vault и выдаёт
 * стабильную пару идентичностей, не секреты. Не передавать её странице.
 * Использование в продукте требует проверки владельца и контекста после await.
 */
export async function identifyFullNativeAccount(vault:string,password:string):Promise<string|null> {
  let session:Awaited<ReturnType<typeof unlockAccount>>|undefined;
  try {
    session=await unlockAccount(vault,password);
    return JSON.stringify([session.personas.anon.id,session.personas.fast.id]);
  } catch {return null;}
  finally {if(session)lockAccount(session);}
}

/** Изолированная проверка расшифровки и текущих правил чтения данных.
 * Журналы не полностью проверяются на авторизацию и криптографическую
 * непрерывность; recovery capsule отдельно не открывается и не проверяется.
 * Все поля передаются только из привилегированного хранилища. Контекст,
 * владелец, CAS и завершение сети повторно проверяются вызывающим кодом.
 */
export async function verifyNativeRecordIntegrity(input:unknown,password:string):Promise<boolean> {
  let session:Awaited<ReturnType<typeof unlockAccount>>|undefined;
  try {
    const row=validateStored(input);if(!row)return false;
    session=await unlockAccount(row.vault,password);
    await readBook(session,row);
    return true;
  } catch {return false;}
  finally {if(session)lockAccount(session);}
}
