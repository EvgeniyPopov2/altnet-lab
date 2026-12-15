import { describe, expect, it } from "vitest";
import {
  approveEnrollment, createAccount, createEnrollment, finishEnrollment, invitation,
  revokeDevice, signReputationStatement, signReputationV2,
} from "./account";
import { digest, envelope, unpack } from "./accountCrypto";
import { summarizeReputation, type ConfirmedReputationContact } from "./reputationSummary";
import type { ReputationEntry } from "./reputation";

const options = { password: "fixture-password-2026", name: "Профиль", callsign: "Волна", deviceName: "Станция" };
const target = { kind: "person" as const, id: "a".repeat(64) };
const rate = (mark: ReputationEntry["mark"]): ReputationEntry => ({ ...target, mark, label: "Личное" });
const contact = (session: Awaited<ReturnType<typeof createAccount>>["session"]): ConfirmedReputationContact =>
  ({ id: session.personas.fast.id, card: invitation(session, "fast") });

describe("Подсчёт оценок подтверждённых контактов", () => {
  it("не возвращает старый v1 после отзыва устройства, которое подписало переход на v2",async()=>{
    const me=await createAccount(options),owner=await createAccount(options);
    const request=await createEnrollment({password:options.password,deviceName:"Второе"});
    const approved=await approveEnrollment(owner.session,request.request,request.pairingCode);
    const second=await finishEnrollment(request.pending,options.password,approved.response,owner.session.personas.fast.id);
    const old=await signReputationStatement(approved.session,"fast",rate("trusted"));
    const withdrawal=await signReputationV2(second.session,"fast",target,null,[]);
    const prior=await summarizeReputation("fast",me.session.personas.fast.id,[contact(approved.session)],[old,withdrawal],target);
    expect(prior.counts.trusted).toBe(0);
    const revoked=await revokeDevice(approved.session,"fast",second.session.deviceIds.fast);
    const after=await summarizeReputation("fast",me.session.personas.fast.id,[contact(revoked.session)],[old,withdrawal],target,undefined,new Set([await digest(withdrawal)]));
    expect(after.counts.trusted).toBe(0);
    expect(after.conflictingIssuers).toEqual([owner.session.personas.fast.id]);
    // A forged post-revocation history that was never accepted must not
    // suppress a valid vote from another still-active device.
    const unaccepted=await summarizeReputation("fast",me.session.personas.fast.id,[contact(revoked.session)],[old,withdrawal],target);
    expect(unaccepted.counts.trusted).toBe(1);
  },30000);
  it("считает один голос на корневую карточку и исключает противоречивые оценки", async () => {
    const [me, first, second, unknown] = await Promise.all(Array.from({ length: 4 }, () => createAccount(options)));
    const good = await signReputationStatement(first.session, "fast", rate("trusted"));
    const conflict = await signReputationStatement(first.session, "fast", rate("blocked"));
    const secondVote = await signReputationStatement(second.session, "fast", rate("caution"));
    const outsider = await signReputationStatement(unknown.session, "fast", rate("trusted"));
    const own = await signReputationStatement(me.session, "fast", rate("trusted"));
    const otherProfile = await signReputationStatement(second.session, "anon", rate("trusted"));
    const raw = unpack("alt://reputation/v1/", secondVote) as {card:string; signature:string};
    const altered = envelope("alt://reputation/v1/", { ...raw, signature: raw.signature.slice(0, -1) + "!" });
    const valid = [contact(first.session), contact(second.session)];
    const input = [good, good, conflict, secondVote, outsider, own, otherProfile, altered];
    const result = await summarizeReputation("fast", me.session.personas.fast.id, valid, input, target);
    expect(result.counts).toEqual({ trusted: 0, caution: 1, blocked: 0 });
    expect(result.votes).toEqual([{ issuer: second.session.personas.fast.id, mark: "caution" }]);
    expect(result.conflictingIssuers).toEqual([first.session.personas.fast.id]);
    expect(result.rejectedDocuments).toBe(4);
    expect(await summarizeReputation("fast", me.session.personas.fast.id, valid, [...input].reverse(), target))
      .toEqual(result);
  }, 30000);

  it("учитывает несколько устройств за один голос и перепроверяет их отзыв", async () => {
    const me = await createAccount(options);
    const owner = await createAccount(options);
    const request = await createEnrollment({ password: options.password, deviceName: "Второе" });
    const approved = await approveEnrollment(owner.session, request.request, request.pairingCode);
    const second = await finishEnrollment(request.pending, options.password, approved.response, owner.session.personas.fast.id);
    const a = await signReputationStatement(approved.session, "fast", rate("trusted"));
    const b = await signReputationStatement(second.session, "fast", rate("trusted"));
    const initial = await summarizeReputation("fast", me.session.personas.fast.id, [contact(approved.session)], [a,b], target);
    expect(initial.counts.trusted).toBe(1);
    expect(initial.conflictingIssuers).toEqual([]);
    const revoked = await revokeDevice(approved.session, "fast", second.session.deviceIds.fast);
    const after = await summarizeReputation("fast", me.session.personas.fast.id, [contact(revoked.session)], [a,b], target);
    expect(after.counts.trusted).toBe(1);
    expect(after.rejectedDocuments).toBe(1);
    expect((await summarizeReputation("fast", me.session.personas.fast.id, [], [a,b], target)).votes).toEqual([]);
  }, 30000);

  it("отклоняет подмену карточки адресной книги, дубликаты контакта и превышение квоты", async () => {
    const [me, first, second] = await Promise.all(Array.from({ length: 3 }, () => createAccount(options)));
    const ownId = me.session.personas.fast.id;
    await expect(summarizeReputation("fast", ownId, [{ id: first.session.personas.fast.id, card: invitation(second.session, "fast") }], [], target)).rejects.toThrow();
    await expect(summarizeReputation("fast", ownId, [contact(first.session), contact(first.session)], [], target)).rejects.toThrow();
    await expect(summarizeReputation("fast", ownId, [], Array(513).fill("a"), target)).rejects.toThrow();
    const signal = AbortSignal.abort();
    await expect(summarizeReputation("fast", ownId, [], [], target, signal)).rejects.toThrow();
  }, 30000);
});
