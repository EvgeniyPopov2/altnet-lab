// Собирается только для привилегированного процесса Gecko. Из панели поступают
// номера ревизий и параметры действия. Запись строится здесь из локальных данных.
import {changeAccountPassword, lockAccount, openAccountData, openReputationData, unlockAccount, reopenEditedAccount}
  from "../../../ui/altnet-ui/src/core/identity/account.ts";
import {AccountService,readBook} from "../../../ui/altnet-ui/src/core/identity/accountService.ts";
import {digest} from "../../../ui/altnet-ui/src/core/identity/accountCrypto.ts";
import {validateStored} from "../../../ui/altnet-ui/src/core/identity/accountStore.ts";
import {verifySitePackage,verifySiteSlice} from "../../../ui/altnet-ui/src/core/sites/ipfsSitePackage.ts";
import {describeEdit,performEdit} from "./AccountEdit.mjs";
import {createEncryptedTorTable,openTorReader,sealTorState} from "./EncryptedTorTable.experimental.mjs";
import {decodeMailbox,encodeMailbox,mailAction,planMailAction,routesFor,applyMailEvent,forgetMailbox,activeOwnPair,receiveShowcase} from "./TorMailbox.mjs";
export {verifySitePackage,verifySiteSlice};
export {mergeSiteSlices} from "../../../ui/altnet-ui/src/core/sites/ipfsSitePackage.ts";
export {previewBatch,previewRange,PREVIEW_AGE} from "../../../ui/altnet-ui/src/core/sites/previewStore.ts";
export {filmIndex} from "../../../ui/altnet-ui/src/core/sites/ipfsSitePackage.ts";
export {verifyFilmLink,volumeBlocks,mergeVolumes} from "../../../ui/altnet-ui/src/core/sites/film.ts";
export {makeEndpoint,runMailbox} from "./MailWorker.mjs";
import {inspectSessionIntro} from "./AccountStoredIntroVerifier.experimental.ts";

function requireState(ok) {
  if (!ok) throw Error("Состояние учётной записи изменилось");
}

function readOne(db, name, columns) {
  if (!db.tableExists(name)) return null;
  const statement = db.createStatement("SELECT slot," + columns.join(",") + " FROM " + name + " LIMIT 2");
  try {
    if (!statement.executeStep()) return null;
    requireState(statement.row.slot === 1);
    const row = Object.fromEntries(columns.map(key => [key, statement.row[key]]));
    requireState(!statement.executeStep());
    if (row.reputation === null) delete row.reputation;
    return Object.freeze(row);
  } finally { statement.finalize(); }
}

function readAll(db) {
  // Тестовые таблицы не являются источником ключей рабочего клиента.
  for (const name of ["tor_secret_qa","tor_anchor_qa"])
    requireState(!readOne(db,name,["slot"]));
  const account = readOne(db,"account_v1",["revision","vault","book","reputation"]);
  const secret = readOne(db,"tor_secret_v1",["revision","vault","opaque"]);
  const anchor = readOne(db,"tor_anchor_v1",["counter","digest"]);
  requireState(account && Number.isSafeInteger(account.revision) && account.revision > 0 &&
    account.revision < Number.MAX_SAFE_INTEGER && !!secret === !!anchor);
  if (secret) requireState(secret.revision === account.revision && secret.vault === account.vault);
  return {account,secret,anchor};
}

function update(db, sql, values) {
  const stmt = db.createStatement(sql);
  try {
    for (const [k,v] of Object.entries(values)) stmt.params[k] = v;
    stmt.execute();
    requireState(db.affectedRows === 1);
  } finally { stmt.finalize(); }
}

function storageAdapter(db, initial, guard, failedRollback, edit=false) {
  const expected = {...initial};
  const same = () => requireState(JSON.stringify(readAll(db)) === JSON.stringify(expected));
  return {
    readAccount: () => readAll(db).account,
    readSecret: () => readAll(db).secret,
    readAnchor: () => readAll(db).anchor,
    writeAccount(row) {
      requireState((edit || (row.book === initial.account.book && row.reputation === initial.account.reputation)) &&
        row.revision === initial.account.revision + 1);
      update(db,"UPDATE account_v1 SET revision=:revision,vault=:vault,book=:book,reputation=:reputation WHERE slot=1 AND revision=:old",
        {...row,reputation:row.reputation??null,old:initial.account.revision});
      expected.account = row;
    },
    writeSecret(row) {
      update(db,"UPDATE tor_secret_v1 SET revision=:revision,vault=:vault,opaque=:opaque WHERE slot=1 AND revision=:old",
        {...row,old:initial.secret.revision});
      expected.secret = row;
    },
    writeAnchor(row) {
      update(db,"UPDATE tor_anchor_v1 SET counter=:counter,digest=:digest WHERE slot=1 AND counter=:old",
        {...row,old:initial.anchor.counter});
      expected.anchor = row;
    },
    transaction(work) {
      guard();
      db.executeSimpleSQL("BEGIN IMMEDIATE");
      try {
        guard();
        same();
        const result = work();
        requireState(result === true && expected.account !== initial.account &&
          (!initial.secret || (expected.secret !== initial.secret && expected.anchor !== initial.anchor)));
        same();
        guard();
        db.executeSimpleSQL("COMMIT");
        return true;
      } catch (error) {
        try { db.executeSimpleSQL("ROLLBACK"); } catch { failedRollback(); }
        throw error;
      }
    },
  };
}

async function identify(vault,password) {
  const session = await unlockAccount(vault,password);
  try { return JSON.stringify([session.personas.anon.id,session.personas.fast.id]); }
  finally { lockAccount(session); }
}

function sameSnapshot(db,initial){
  const {account:a,secret:s,anchor:t}=readAll(db);
  return a.revision===initial.account.revision && a.vault===initial.account.vault &&
    a.book===initial.account.book && a.reputation===initial.account.reputation &&
    s?.opaque===initial.secret.opaque && t?.counter===initial.anchor.counter && t?.digest===initial.anchor.digest;
}

function saveMailbox(db,initial,row,{secret,anchor},guard,failedRollback,deviceRow) {
  const updated=row!==initial.account;
  requireState((row===deviceRow || (row.vault===initial.account.vault && row.book===initial.account.book)) &&
    row.revision===initial.account.revision+Number(updated) && secret.revision===row.revision &&
    anchor.counter===(initial.anchor?.counter??0)+1 && validateStored(row));
  guard();
  db.executeSimpleSQL("BEGIN IMMEDIATE");
  try {
    requireState(JSON.stringify(readAll(db))===JSON.stringify(initial));
    if(updated && row===deviceRow)update(db,"UPDATE account_v1 SET revision=:revision,vault=:vault,book=:book,reputation=:reputation WHERE slot=1 AND revision=:old",
      {...row,reputation:row.reputation??null,old:initial.account.revision});
    else if(updated) update(db,"UPDATE account_v1 SET revision=:revision,reputation=:reputation WHERE slot=1 AND revision=:old",
      {revision:row.revision,reputation:row.reputation,old:initial.account.revision});
    if(initial.secret){
      update(db,"UPDATE tor_secret_v1 SET revision=:revision,vault=:vault,opaque=:opaque WHERE slot=1",secret);
      update(db,"UPDATE tor_anchor_v1 SET counter=:counter,digest=:digest WHERE slot=1",anchor);
    }else{
      db.executeSimpleSQL("CREATE TABLE IF NOT EXISTS tor_secret_v1(slot INTEGER PRIMARY KEY CHECK(slot=1),revision INTEGER NOT NULL,vault TEXT NOT NULL,opaque TEXT NOT NULL)");
      db.executeSimpleSQL("CREATE TABLE IF NOT EXISTS tor_anchor_v1(slot INTEGER PRIMARY KEY CHECK(slot=1),counter INTEGER NOT NULL,digest TEXT NOT NULL)");
      update(db,"INSERT INTO tor_secret_v1 VALUES(1,:revision,:vault,:opaque)",secret);
      update(db,"INSERT INTO tor_anchor_v1 VALUES(1,:counter,:digest)",anchor);
    }
    const stored=readAll(db);
    requireState(sameSnapshot(db,{account:row,secret,anchor}));
    guard();
    db.executeSimpleSQL("COMMIT");
    return stored;
  }catch(error){
    try {db.executeSimpleSQL("ROLLBACK");}catch{failedRollback();}
    throw error;
  }
}
async function loadMail(reader){
  if(!reader)return decodeMailbox(null);
  const bytes=await reader.read();
  try{return decodeMailbox(bytes);}finally{bytes.fill(0);}
}
export async function editMailbox({db,expected,guard,ask,failedRollback,action,generate,resume}) {
  const initial=readAll(db),row=initial.account;
  requireState(row.revision===expected && validateStored(row));
  let command;
  try{command=mailAction(action);}catch{return "invalid";}
  guard();
  const password=await ask("current",command.description);
  guard();
  if(password===null)return "cancelled";
  let session,reader;
  try{
    try{session=await unlockAccount(row.vault,password);}catch{return "unavailable";}
    guard();
    const identity=JSON.stringify([session.personas.anon.id,session.personas.fast.id]);
    if(initial.secret)reader=await openTorReader(row,initial.secret,initial.anchor,identity,password);
    const state=await loadMail(reader);
    let plan,bytes;
    try{
      plan=await planMailAction(session,row,state,command.d,generate,guard);
      guard();
      bytes=encodeMailbox(state);
    }catch{guard();return "invalid";}
    try{
      const sealed=await sealTorState(plan.row,identity,password,bytes,initial.anchor);
      saveMailbox(db,initial,plan.row,sealed,guard,failedRollback);
    }finally{bytes.fill(0);}
    resume(await openStoredTorSession({db,expected:plan.row.revision,guard,password}));
    return plan.code??(plan.row===row?"unchanged":"changed");
  }finally{reader?.close();if(session)lockAccount(session);}
}

const mailboxes=new WeakMap();
export function backgroundMailbox(vault){return mailboxes.get(vault);}
// Пароля и функций панели в области видимости выданного сеанса нет.
function replicaTransaction(guard){
  let key,prior,pending;
  const parts=new Map(),dropped=new Set();
  const part=name=>/^altnet\.device-part\.v1\.[a-f0-9]{64}$/.test(name);
  const access=(...args)=>{
    guard();
    if(typeof ChromeUtils==="undefined")return null;
    return ChromeUtils.importESModule("moz-src:///browser/components/abouttor/WorkspaceRecords.sys.mjs").deviceReplicaRecord(...args);
  };
  return {
    getItem(name){
      // Чтение только зашифрованных слотов анимаций. Запись через этот интерфейс запрещена.
      if(/^altnet\.motion\.v1\.[a-f0-9]{64}\.(?:[0-9]|1[0-9]|2[0-3])$/.test(name))return access(name);
      if(part(name))return parts.get(name)??access(name);
      if(key===undefined){key=name;prior=access(name);}
      requireState(key===name&&access(name)===prior);
      return pending??prior;
    },
    setItem(name,value){
      if(part(name)){requireState(parts.size<2);parts.set(name,value);return;}
      requireState(key===name);pending=value;
    },
    removeItem(name){requireState(part(name));dropped.add(name);},
    flush(){
      if(pending!==undefined){
        requireState(access(key)===prior);
        for(const [name,value] of parts)access(name,access(name),value);
        access(key,prior,pending);
        for(const name of dropped)access(name,access(name),null);
      }
      if(key!==undefined)requireState(access(key)===(pending??prior));
    }
  };
}
function makeSession(db,initial,session,reader,deviceRows,replicaScope) {
  const controller=new AbortController(),pending=new Set();
  const check=()=>{
    controller.signal.throwIfAborted();
    requireState(sameSnapshot(db,initial));
  };
  async function inspect(issuer,device) {
    check();
    const bytes=await reader.read();
    try {
      check();
      const verified=await inspectSessionIntro(initial.account,session,bytes,issuer,device,
        Math.floor(Date.now()/1000),controller.signal);
      check();
      return verified.issuer===issuer && verified.device===device;
    } finally {bytes.fill(0);}
  }
  const vault=Object.freeze({
    get revision(){return initial.account.revision;},
    check,
    verifyContact(issuer,device){
      check();
      requireState(pending.size<2);
      const task=inspect(issuer,device).finally(()=>pending.delete(task));
      pending.add(task);
      return task;
    },
    async close(){
      controller.abort();
      mailboxes.delete(vault);
      reader.close();
      lockAccount(session);
      await Promise.allSettled([...pending]);
      return true;
    },
  });
  let busy=false;

  mailboxes.set(vault,Object.freeze({
    replicaScope,
    async verifyAttachment(car,cid,ids){
      check();
      await verifySiteSlice(new Uint8Array(car),cid,ids);
      check();
    },
    async verifyMirror(car,cid){
      check();
      await verifySitePackage(new Uint8Array(car),cid);
      check();
    },
    async device(index,token,known,guard,failedRollback){
      check();guard();requireState(!busy);busy=true;
      let updated;
      try{
        const state=await loadMail(reader),peer=state.peers[index],previous=initial.account;
        requireState(activeOwnPair(session,peer));
        // История и настройки могут измениться без изменения строки учётной записи.
        const replica=replicaTransaction(()=>{check();guard();});
        check();guard();
        const result=await AccountService.stageTorDevice(session,previous,peer.device,token,known,controller.signal,replica);
        const {row,version,review,packet}=result;
        check();guard();
        let restart=false;
        if(row!==previous){
          if(row.vault!==previous.vault)updated=await reopenEditedAccount(session,row.vault);
          const nextSession=updated??session;
          requireState(activeOwnPair(nextSession,peer));
          const live=await readBook(nextSession,row);
          const allowed=new Set(live.cards.anon.filter((_,i)=>!live.book.anon[i].removed).map(c=>c.id));
          for(const m of live.book.reputation?.anon??[])if(m.kind==="person"&&m.mark==="blocked")allowed.delete(m.id);
          state.peers=state.peers.filter(p=>!p.own || activeOwnPair(nextSession,p));
          let bytes=encodeMailbox(state);
          try{
            for(const p of state.peers)if(!p.own && !allowed.has(p.issuer)){
              const next=forgetMailbox(bytes,p.issuer);
              if(next!==bytes){bytes.fill(0);bytes=next;restart=true;}
            }
            // A new address book entry cannot create a route. Re-evaluate
            // existing contact routes when their trust data may have changed.
            restart ||= !!updated || (previous.book!==row.book && state.peers.some(p=>!p.own && p.local));
            check();guard();
            deviceRows.add(row);
            const sealed=await reader.prepare(row,bytes);
            try{
              check();guard();
              initial=saveMailbox(db,initial,row,sealed,guard,failedRollback,row);
            }catch(error){sealed.reader.close();throw error;}
            reader.close();reader=sealed.reader;
            if(updated){lockAccount(session);session=updated;updated=null;}
          }finally{bytes.fill(0);}
        }
        check();guard();
        if(result.rejected)return {changed:true,rejected:true,restart:true};
        replica.flush();
        return {changed:row!==previous,version,review,packet,restart};
      }finally{if(updated)lockAccount(updated);busy=false;}
    },
    async routes(guard){
      check();
      const state=await loadMail(reader);
      guard();check();
      const receipts=new Set();
      const routes=await routesFor(session,initial.account,state,()=>{guard();check();},receipts);
      guard();check();
      return {routes,peers:state.peers,receipts,replicaScope};
    },
    async apply(event,guard,failedRollback){
      check();guard();requireState(!busy);busy=true;
      try{
        const state=await loadMail(reader);
        const previous=initial.account;
        const waitingForAck=event.type==="incoming" && state.peers[event.index]?.meeting===true;
        const card=event.type==="showcase"?await receiveShowcase(session,previous,state,event,controller.signal):null;
        const next=card?card.row:await applyMailEvent(session,previous,state,event,controller.signal);
        check();guard();
        if(card){
          if(next===previous)return {changed:false,cids:card.cids};
          requireState(next.vault===previous.vault && next.reputation===previous.reputation);
          deviceRows.add(next);
        }
        // Повтор уже записанного документа может подтвердить маршрут после
        // потери introAck. Сохраняем снятие флага даже без новой оценки.
        if(event.type==="channel"&&next===null)return "duplicate";
        const confirmedByDelivery=waitingForAck && !state.peers[event.index].meeting;
        const community=event.type==="incoming"&&event.token?.startsWith("alt://community/v1/");
        if(next===null || (next===previous&&event.type==="incoming"&&!confirmedByDelivery&&!community))return false;
        const bytes=encodeMailbox(state);
        try{
          const sealed=await reader.prepare(next,bytes);
          try{
            initial=saveMailbox(db,initial,next,sealed,guard,failedRollback,card?next:undefined);
          }catch(error){sealed.reader.close();throw error;}
          reader.close();reader=sealed.reader;
          check();
          if(event.type==="intro"||event.type==="introAck")return "linked";
          if(event.type==="channel")return "channel";
          if(community)return {letters:state.peers[event.index].letters.map(l=>l.token)};
          if(card)return {changed:true,cids:card.cids,restart:card.restart,revoked:card.revoked};
          return next!==previous;
        }finally{bytes.fill(0);}
      }finally{busy=false;}
    },
  }));
  return vault;
}

export async function openStoredTorSession({db,expected,guard,password}) {
  guard();
  const initial=readAll(db),row=initial.account;
  requireState(initial.secret && row.revision===expected && validateStored(row));
  const session=await unlockAccount(row.vault,password);
  let reader;
  try {
    guard();
    await readBook(session,row);
    guard();
    const identity=JSON.stringify([session.personas.anon.id,session.personas.fast.id]);
    const deviceRows=new WeakSet();
    reader=await openTorReader(row,initial.secret,initial.anchor,identity,password,deviceRows);
    const replicaScope=await digest("altnet-tor-replicas-v1:"+session.personas.anon.id);
    guard();
    requireState(sameSnapshot(db,initial));
    return makeSession(db,initial,session,reader,deviceRows,replicaScope);
  } catch(error) {
    reader?.close();
    lockAccount(session);
    throw error;
  }
}

// Привилегированная копия сервиса работает только с локальным снимком.
// До успешной совместной записи в SQLite панель не получает даже ответ привязки.
export async function editStoredAccount({db,expected,guard,ask,failedRollback,profile,action,certificate,identityChanged,resume}) {
  guard();
  const initial=readAll(db), row=initial.account;
  requireState(initial.secret && row.revision===expected && validateStored(row));
  let command;
  try { command=await describeEdit(action,profile); }
  catch { return "invalid"; }
  guard();
  const password=await ask("current",command.description);
  guard();
  if(password===null)return "cancelled";
  let proposed;
  const replica=replicaTransaction(guard);
  const staged=new AccountService({
    async read(){guard();return proposed??row;},
    async write(revision,next) {
      guard();
      requireState(!proposed && revision===expected && next.revision===expected+1);
      // Правки карточек и устройств не меняют контакты или отметки, в том
      // числе в старой единой книге. Сохраняем их исходные шифротексты.
      proposed=validateStored(command.vaultOnly?{...row,revision:next.revision,vault:next.vault}:next);
      requireState(proposed && (command.vaultOnly || command.data.op==="deviceReceive" || proposed.vault===row.vault));
    },
  },certificate,()=>profile,replica);
  try {
    try { await staged.unlock(password); }
    catch {guard();return "unavailable";}
    guard();
    const before=staged.getSnapshot();
    let response;
    try {response=await performEdit(staged,command);}
    catch {
      guard();
      // Only a signed roster advance may survive rejection of the data.
      if(command.data.op!=="deviceReceive" || !proposed || proposed.vault===row.vault ||
         proposed.book!==row.book || proposed.reputation!==row.reputation)return "invalid";
      response="rosterOnly";
    }
    guard();
    if(!proposed) {
      requireState(["update","trust","devicePrepare","deviceReceive"].includes(command.data.op));
      if(resume)await resume(await openStoredTorSession({db,expected,guard,password}));
      return "unchanged";
    }
    const adapter=storageAdapter(db,initial,guard,failedRollback,true);
    const table=createEncryptedTorTable({db:adapter,verify:identify,stopNetwork:guard});
    const lease=await table.unlock(password);
    guard();
    const d=command.data;
    const forget=new Set();
    if(profile==="anon" && (d.op==="remove" || (d.op==="mark"&&d.kind==="person"&&d.mark==="blocked")))forget.add(d.id);
    if(profile==="anon" && d.op==="deviceReceive"){
      const after=staged.getSnapshot();
      const contacts=new Set(after.profiles.anon.contacts.map(c=>c.id));
      for(const c of before.profiles.anon.contacts)if(!contacts.has(c.id))forget.add(c.id);
      for(const m of after.reputation.anon)if(m.kind==="person" && m.mark==="blocked")forget.add(m.id);
    }
    requireState(lease && await table.putAndRebind(lease,expected,proposed,password,password,guard,
      forget.size?bytes=>{
        let out=bytes;
        try {
          for(const id of forget){
            const next=forgetMailbox(out,id);
            if(out!==bytes && next!==out)out.fill(0);
            out=next;
          }
          return out;
        }catch(error){if(out!==bytes)out.fill(0);throw error;}
      }:undefined));
    replica.flush();
    if(proposed.vault!==row.vault||proposed.book!==row.book)identityChanged();
    if(resume)await resume(await openStoredTorSession({db,expected:proposed.revision,guard,password}));
    return response??"changed";
  } finally {staged.lock();}
}

export async function rotateStoredPassword({db,expected,guard,ask,failedRollback}) {
  guard();
  const initial = readAll(db);
  const row = initial.account;
  requireState(row.revision === expected);
  const adapter = storageAdapter(db,initial,guard,failedRollback);
  // Владелец уже дождался завершения сети и запрещает новые сеансы до возврата.
  const table = createEncryptedTorTable({db:adapter,verify:identify,stopNetwork:guard});
  let session, changed, verified;
  try {
    guard();
    const current = await ask("current");
    guard();
    if (current === null) return "cancelled";
    try { session = await unlockAccount(row.vault,current); }
    catch { return "unavailable"; }
    guard();
    // Проверяем аутентичность обеих частей, в том числе старой единой книги.
    JSON.parse(await openAccountData(session,row.book));
    if (row.reputation !== undefined) JSON.parse(await openReputationData(session,row.reputation));
    guard();
    const next = await ask("new");
    guard();
    if (next === null) return "cancelled";
    if (typeof next !== "string" || next.length < 12 || next.length > 256 || next === current ||
        /[\r\n\0]/.test(next) || /[\uD800-\uDFFF]/u.test(next)) return "invalid";
    const confirmation = await ask("confirm");
    guard();
    if (confirmation === null) return "cancelled";
    if (confirmation !== next) return "mismatch";
    changed = await changeAccountPassword(session,row.vault,current,next);
    guard();
    verified = await unlockAccount(changed.vault,next);
    for (const p of ["anon","fast"]) requireState(
      session.personas[p].id === verified.personas[p].id && session.deviceIds[p] === verified.deviceIds[p]);
    await openAccountData(verified,row.book);
    if (row.reputation !== undefined) await openReputationData(verified,row.reputation);
    guard();
    const replacement = {...row,revision:expected+1,vault:changed.vault};
    if (initial.secret) {
      const lease = await table.unlock(current);
      guard();
      requireState(lease && await table.putAndRebind(lease,expected,replacement,current,next,guard));
    } else {
      requireState(await table.oldPut(expected,replacement,guard));
    }
    return "changed";
  } finally {
    for (const entry of [session,changed?.session,verified]) if (entry) lockAccount(entry);
  }
}
