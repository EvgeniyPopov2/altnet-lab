import {afterEach, describe, expect, it, vi} from "vitest";

const locked = {profile:"anon", panic:false, revision:1, sessionLocked:true};
function deferred<T>() {
  let resolve!: (value:T)=>void;
  const promise = new Promise<T>(done => { resolve=done; });
  return {resolve,promise};
}
async function setup(first: unknown=locked) {
  vi.resetModules();
  const read = vi.fn<()=>Promise<unknown>>().mockResolvedValue(first);
  const lock = vi.fn<()=>Promise<boolean>>().mockResolvedValue(true);
  const changePassword=vi.fn<(revision:number,accountRevision:number)=>Promise<unknown>>();
  const editAccount=vi.fn<(revision:number,accountRevision:number,action:string)=>Promise<unknown>>();
  const mailbox=vi.fn<(revision:number,accountRevision:number,action:string)=>Promise<unknown>>();
  const openProfile=vi.fn<(revision:number)=>Promise<unknown>>();
  const change = vi.fn<(profile:string, panic:boolean, revision:number)=>Promise<unknown>>();
  const win = Object.assign(new EventTarget(), {
    location:{protocol:"resource:",hostname:"altnet-workspace",hash:"#section/profile"},
    altNetSecurity:{read,lock,change,changePassword,editAccount,openProfile,mailbox},
  });
  vi.stubGlobal("window",win);
  const policy = await import("./panelPolicy");
  policy.initializePolicy();
  await vi.waitFor(()=>expect(policy.policyStatus()).not.toBe("loading"));
  return {policy,win,read,lock,change,changePassword,editAccount,openProfile,mailbox};
}
afterEach(()=>vi.unstubAllGlobals());

describe("Панель нативного профиля",()=>{
  it("принимает только запрошенный зашифрованный код из подтверждённого сеанса",async()=>{
    const {policy,mailbox,read,editAccount}=await setup();
    const code="alt-anon-mailbox-intro-v2.test..a.b.c",action={profile:"anon",op:"offer"};
    mailbox.mockResolvedValue(code);
    read.mockResolvedValue({...locked,sessionLocked:false});
    expect(await policy.requestAccountEdit(5,action,true)).toBe(code);
    expect(editAccount).not.toHaveBeenCalled();
    expect(policy.torSessionOpen()).toBe(true);
    await expect(policy.requestAccountEdit(5,{profile:"anon",op:"accept"},true)).rejects.toThrow();
    expect(policy.policyStatus()).toBe("error");
  });
  it("не передаёт задание из быстрого профиля и отвергает постановку без активной сессии",async()=>{
    const fast=await setup({...locked,profile:"fast"});
    await expect(fast.policy.requestAccountEdit(3,{op:"queue",profile:"anon"},true)).rejects.toThrow();
    expect(fast.mailbox).not.toHaveBeenCalled();
    const {policy,mailbox,lock}=await setup();
    mailbox.mockResolvedValue("unchanged");
    await expect(policy.requestAccountEdit(3,{op:"queue",profile:"anon"},true)).rejects.toThrow();
    expect(lock).toHaveBeenCalledOnce();
    expect(policy.torSessionOpen()).toBe(false);
  });
  it("подтверждает нативный вход до показа открытого хранилища и ждёт блокировку",async()=>{
    const {policy,read,openProfile,editAccount}=await setup();
    openProfile.mockResolvedValueOnce(7);
    read.mockResolvedValueOnce({...locked,sessionLocked:false});
    const login=policy.requestAccountUnlock();
    expect(openProfile.mock.calls).toEqual([[1]]);
    expect(policy.policyStatus()).toBe("opening");
    expect(policy.torSessionOpen()).toBe(false);
    expect(await login).toBe(7);
    expect(policy.torSessionOpen()).toBe(true);
    read.mockResolvedValueOnce({...locked,sessionLocked:false});
    editAccount.mockResolvedValueOnce("changed");
    await policy.requestAccountEdit(7,{op:"rename",profile:"anon",name:"Тест",callsign:"Порт"});
    expect(policy.torSessionOpen()).toBe(true);
    expect(await policy.lockPrivateSession()).toBe(true);
    expect(policy.torSessionOpen()).toBe(false);
  });
  it("не открывает Tor в быстром профиле или панике",async()=>{
    const fast=await setup({...locked,profile:"fast"});
    await expect(fast.policy.requestAccountUnlock()).resolves.toBeNull();
    expect(fast.openProfile).not.toHaveBeenCalled();
    const panic=await setup({...locked,panic:true});
    await expect(panic.policy.requestAccountUnlock()).rejects.toThrow();
    expect(panic.openProfile).not.toHaveBeenCalled();
  });
  it("не принимает успех без открытого нативного сеанса, допускает исправление пароля",async()=>{
    const {policy,lock,openProfile}=await setup();
    openProfile.mockResolvedValueOnce("denied").mockResolvedValueOnce(1);
    await expect(policy.requestAccountUnlock()).rejects.toThrow("пароль");
    expect(policy.policyStatus()).toBe("ready");
    await expect(policy.requestAccountUnlock()).rejects.toThrow("подтвердить");
    expect(policy.policyStatus()).toBe("error");
    expect(lock).toHaveBeenCalledOnce();
  });
  it("блокировка во время входа отклоняет запоздалый результат",async()=>{
    const {policy,openProfile}=await setup();
    const result=deferred<unknown>();
    openProfile.mockReturnValueOnce(result.promise);
    const login=policy.requestAccountUnlock();
    expect(await policy.lockPrivateSession()).toBe(true);
    result.resolve(7);
    await expect(login).rejects.toThrow();
    expect(policy.torSessionOpen()).toBe(false);
    expect(policy.policyStatus()).toBe("ready");
  });
  it("передаёт правку немедленно, запрещает смену профиля и отклоняет запоздалый результат после блокировки",async()=>{
    const {policy,editAccount}=await setup();
    const action={op:"rename",profile:"anon",name:"Тест",callsign:"Порт"};
    await expect(policy.requestAccountEdit(5,{...action,profile:"fast"})).rejects.toThrow();
    const result=deferred<unknown>();
    editAccount.mockReturnValueOnce(result.promise);
    const work=policy.requestAccountEdit(5,action);
    expect(editAccount.mock.calls).toEqual([[1,5,JSON.stringify(action)]]);
    expect(policy.policyStatus()).toBe("editing");
    expect(await policy.changePolicy({profile:"fast"})).toBe(false);
    await expect(policy.requestPasswordChange(5)).rejects.toThrow();
    expect(await policy.lockPrivateSession()).toBe(true);
    result.resolve("changed");
    await expect(work).rejects.toThrow();
    expect(policy.policyStatus()).toBe("ready");
  });
  it("различает безопасную отмену и непроверенный ответ при редактировании",async()=>{
    const {policy,editAccount,lock}=await setup();
    const edit=()=>policy.requestAccountEdit(5,{op:"rename",profile:"anon",name:"Тест",callsign:"Волна"});
    editAccount.mockResolvedValueOnce("cancelled");
    await expect(edit()).rejects.toThrow("отменены");
    expect(policy.policyStatus()).toBe("ready");
    editAccount.mockResolvedValueOnce({vault:"bad"});
    await expect(edit()).rejects.toThrow();
    expect(policy.policyStatus()).toBe("error");
    expect(lock).toHaveBeenCalledOnce();
  });
  it("передаёт в запросе смены пароля только номера ревизий",async()=>{
    const {policy,changePassword,read}=await setup({...locked,revision:7,sessionLocked:false});
    const dialog=deferred<unknown>();
    changePassword.mockReturnValueOnce(dialog.promise);
    read.mockResolvedValueOnce({...locked,revision:7});
    const work=policy.requestPasswordChange(42);
    expect(policy.policyStatus()).toBe("password");
    expect(changePassword.mock.calls).toEqual([[7,42]]);
    await expect(policy.requestPasswordChange(42)).rejects.toThrow();
    expect(await policy.changePolicy({profile:"fast"})).toBe(false);
    dialog.resolve("changed");
    expect(await work).toBe(true);
    expect(policy.policyStatus()).toBe("ready");
  });
  it("закрывает окно при потере подтверждения",async()=>{
    const {policy,changePassword,read}=await setup();
    changePassword.mockResolvedValueOnce("changed");
    read.mockResolvedValueOnce({...locked,sessionLocked:false});
    await expect(policy.requestPasswordChange(1)).rejects.toThrow();
    expect(policy.policyStatus()).toBe("error");
  });
  it("не объявляет успех после блокировки во время диалога",async()=>{
    const {policy,changePassword}=await setup();
    const dialog=deferred<unknown>();
    changePassword.mockReturnValueOnce(dialog.promise);
    const work=policy.requestPasswordChange(1);
    expect(await policy.lockPrivateSession()).toBe(true);
    dialog.resolve("changed");
    await expect(work).rejects.toThrow();
    expect(policy.policyStatus()).toBe("ready");
  });
  it("разрешает повтор после отмены и отклоняет несовпадающие пароли",async()=>{
    const {policy,changePassword}=await setup();
    changePassword.mockResolvedValueOnce("cancelled").mockResolvedValueOnce("mismatch");
    expect(await policy.requestPasswordChange(1)).toBe(false);
    await expect(policy.requestPasswordChange(1)).rejects.toThrow("не совпали");
    expect(policy.policyStatus()).toBe("ready");
  });
  it("запрещает смену пароля при панике",async()=>{
    const {policy,changePassword}=await setup({...locked,panic:true});
    await expect(policy.requestPasswordChange(1)).rejects.toThrow();
    expect(changePassword).not.toHaveBeenCalled();
  });
  it("отзывает доступ сразу и ждёт остановку и повторное чтение",async()=>{
    const {policy,win,lock,read,change}=await setup({...locked,sessionLocked:false});
    const stopped=deferred<boolean>(),verified=deferred<unknown>();
    lock.mockReturnValueOnce(stopped.promise);
    read.mockReturnValueOnce(verified.promise);
    const work=policy.lockPrivateSession();
    expect(policy.policyStatus()).toBe("locking");
    win.dispatchEvent(new Event("altnet:security-changed"));
    expect(await policy.changePolicy({profile:"fast"})).toBe(false);
    expect(await policy.lockPrivateSession()).toBe(false);
    expect(change).not.toHaveBeenCalled();
    expect(lock).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledTimes(1);
    stopped.resolve(true);
    await vi.waitFor(()=>expect(read).toHaveBeenCalledTimes(2));
    expect(policy.policyStatus()).toBe("locking");
    verified.resolve(locked);
    await expect(work).resolves.toBe(true);
    expect(policy.policyStatus()).toBe("ready");
  });
  it("не открывает панель при несовпадении состояния после остановки",async()=>{
    const {policy,read}=await setup();
    read.mockResolvedValueOnce({...locked,sessionLocked:false});
    await expect(policy.lockPrivateSession()).resolves.toBe(false);
    expect(policy.policyStatus()).toBe("error");
    expect(policy.panelSettings).toThrow();
  });
  it("не публикует панику, если изменилась ревизия",async()=>{
    const {policy,win,change,read,lock}=await setup();
    const event=vi.fn();
    win.addEventListener("altnet:panic",event);
    change.mockResolvedValueOnce({...locked,revision:2,panic:true});
    read.mockResolvedValueOnce({...locked,revision:3});
    await expect(policy.changePolicy({panic:true})).resolves.toBe(false);
    expect(change).toHaveBeenCalledWith("anon",true,1);
    expect(policy.policyStatus()).toBe("error");
    expect(event).not.toHaveBeenCalled();
    expect(lock).toHaveBeenCalled();
  });
  it("игнорирует старый ответ при блокировке из другого окна",async()=>{
    const {win,read,policy}=await setup();
    const old=deferred<unknown>();
    read.mockReturnValueOnce(old.promise).mockResolvedValueOnce({...locked,revision:2,panic:true});
    win.dispatchEvent(new Event("altnet:security-changed"));
    win.dispatchEvent(new Event("altnet:security-changed"));
    await vi.waitFor(()=>expect(policy.panelSettings().panic).toBe(true));
    old.resolve(locked);
    await old.promise;
    expect(policy.panelSettings().panic).toBe(true);
  });
  it("смена hash не разрешает доступ к старым данным DOM",async()=>{
    const {policy,win}=await setup();
    win.location.hash="#altnet-view?test";
    expect(policy.nativePanel()).toBe(true);
  });
  it.each([null, {profile:"anon",panic:false}, {...locked,revision:0},
    {...locked,sessionLocked:false,profile:"fast"}, {...locked,sessionLocked:false,panic:true},
    {...locked,extra:"unexpected"}])("отвергает недостоверную запись %#",async row=>{
    const {policy,lock}=await setup(row);
    expect(policy.policyStatus()).toBe("error");
    expect(policy.panelSettings).toThrow();
    expect(lock).toHaveBeenCalled();
  });
});
