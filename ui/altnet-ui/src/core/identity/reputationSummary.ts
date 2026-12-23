import { history, type Profile } from "./accountRoster";
import { reputationId, type ReputationKind, type ReputationMark } from "./reputation";
import { canonicalReputationStatement,inspectReputationStatement } from "./reputationStatement";
import {digest,readUnverified,unpack} from "./accountCrypto";
import {evaluateReputationV2,inspectReputationV2Event,inspectReputationV2HistoricalEvent} from "./reputationV2";

/** Cards must come from the selected profile's locally confirmed address book. */
export type ConfirmedReputationContact = { id: string; card: string };
export type ReputationVote = { issuer: string; mark: ReputationMark };
export type ReputationSummary = {
  kind: ReputationKind;
  id: string;
  votes: ReputationVote[];
  counts: Record<ReputationMark, number>;
  conflictingIssuers: string[];
  rejectedDocuments: number;
};

const MAX_CONTACTS = 256;
const MAX_DOCUMENTS = 512;
const MAX_DOCUMENT_BYTES = 6 * 1024 * 1024;
const MAX_TOTAL_BYTES = 12 * 1024 * 1024;
const fingerprint = /^[a-f0-9]{64}$/;

/**
 * Revalidate every statement against the caller's current contact-card
 * snapshot. A signature identifies an account, not a unique human. V1 has no
 * ordering, so conflicting marks from one account cannot be ranked safely.
 */
export async function summarizeReputation(
  profile: Profile,
  ownId: string,
  contacts: readonly ConfirmedReputationContact[],
  documents: readonly string[],
  subject: { kind: ReputationKind; id: string },
  signal?: AbortSignal,
  acceptedV2:ReadonlySet<string>=new Set(),
): Promise<ReputationSummary> {
  const id=reputationId(subject.kind,subject.id);
  const summaries=await summarizeRatings(profile,ownId,contacts,documents,subject.kind,signal,acceptedV2,id);
  return summaries.get(id)!;
}

// Проверяем набор подписей один раз для всех публикаций, независимо от числа
// результатов поиска. Для отдельного запроса сохраняем подсчёт ошибок.
export async function summarizeRatings(
  profile: Profile,
  ownId: string,
  contacts: readonly ConfirmedReputationContact[],
  documents: readonly string[],
  kind: ReputationKind,
  signal?: AbortSignal,
  acceptedV2:ReadonlySet<string>=new Set(),
  only?: string,
): Promise<Map<string,ReputationSummary>> {
  if ((profile !== "anon" && profile !== "fast") || !fingerprint.test(ownId) ||
      !Array.isArray(contacts) || contacts.length > MAX_CONTACTS ||
      !Array.isArray(documents) || documents.length > MAX_DOCUMENTS ||
      (kind !== "person" && kind !== "content")) {
    throw new Error("Недопустимый набор данных репутации.");
  }
  signal?.throwIfAborted();
  const cards = new Map<string, string>();
  for (const contact of contacts) {
    if (!contact || !fingerprint.test(contact.id) || typeof contact.card !== "string" ||
        contact.card.length > MAX_DOCUMENT_BYTES || contact.id === ownId || cards.has(contact.id)) {
      throw new Error("Недопустимая адресная книга репутации.");
    }
    const checked = await history(contact.card, profile);
    signal?.throwIfAborted();
    if (checked.persona.id !== contact.id) throw new Error("Карточка контакта не совпадает с адресной книгой.");
    cards.set(contact.id, contact.card);
  }

  const unique = new Map<string,string>();
  let total = 0;
  for (const document of documents) {
    if (typeof document !== "string" || !document || document.length > MAX_DOCUMENT_BYTES) {
      throw new Error("Недопустимый документ репутации.");
    }
    total += document.length;
    if (total > MAX_TOTAL_BYTES) throw new Error("Слишком большой набор оценок.");
    let key=document;
    if(document.startsWith("alt://reputation/v1/")) {
      try { key=canonicalReputationStatement(document); } catch { /* counted as rejected below */ }
    }
    if(!unique.has(key))unique.set(key,document);
  }

  type Group={byIssuer:Map<string,Set<ReputationMark>>;v2ByIssuer:Map<string,string[]>};
  const groups=new Map<string,Group>();
  const groupFor=(id:string):Group=>{
    const row=groups.get(id)??{byIssuer:new Map(),v2ByIssuer:new Map()};
    groups.set(id,row);
    return row;
  };
  if(only)groupFor(only);
  let rejectedDocuments = 0;
  for (const token of unique.values()) {
    signal?.throwIfAborted();
    try {
      if(token.startsWith("alt://reputation/v2/")) {
        const wrapper=unpack("alt://reputation/v2/",token) as {signature?:unknown};
        if(!wrapper || typeof wrapper.signature!=="string") throw Error();
        const candidate=readUnverified(wrapper.signature) as {issuer?:unknown};
        if(typeof candidate.issuer!=="string") throw Error();
        const card=cards.get(candidate.issuer);
        if(!card || candidate.issuer===ownId) throw Error();
        // A revoked key may have signed the document after revocation. Only
        // an event durably accepted before that change is migration evidence.
        let checked;
        try { checked=await inspectReputationV2Event(token,profile,card); }
        catch(error) {
          if(!acceptedV2.has(await digest(token))) throw error;
          checked=await inspectReputationV2HistoricalEvent(token,profile,card);
        }
        if(checked.event.kind!==kind || (only&&checked.event.id!==only)) continue;
        const {v2ByIssuer}=groupFor(checked.event.id);
        const group=v2ByIssuer.get(checked.event.issuer) ?? [];
        group.push(token);v2ByIssuer.set(checked.event.issuer,group);continue;
      }
      const historical = await inspectReputationStatement(token, profile);
      signal?.throwIfAborted();
      const card = cards.get(historical.issuer);
      if (!card || historical.issuer === ownId) {
        rejectedDocuments++;
        continue;
      }
      const checked = await inspectReputationStatement(token, profile, card);
      signal?.throwIfAborted();
      if (checked.kind !== kind || (only&&checked.id !== only)) continue;
      const {byIssuer}=groupFor(checked.id);
      const marks = byIssuer.get(checked.issuer) ?? new Set<ReputationMark>();
      marks.add(checked.mark);
      byIssuer.set(checked.issuer, marks);
    } catch {
      signal?.throwIfAborted();
      rejectedDocuments++;
    }
  }

  const summaries=new Map<string,ReputationSummary>();
  for(const [id,{byIssuer,v2ByIssuer}] of groups){
    signal?.throwIfAborted();
    const votes: ReputationVote[] = [];
    const conflictingIssuers: string[] = [];
    const counts: Record<ReputationMark, number> = { trusted: 0, caution: 0, blocked: 0 };
    // An authenticated v2 history supersedes that author's legacy votes for
    // this subject. Retaining all events is necessary to detect old replays.
    for(const [issuer,events] of v2ByIssuer) {
      byIssuer.delete(issuer);
      try {
        const state=await evaluateReputationV2(profile,cards.get(issuer)!,{kind,id},events,signal);
        if(state.state==="active" && state.mark) byIssuer.set(issuer,new Set([state.mark]));
        else if(state.state==="conflict" || state.state==="incomplete") conflictingIssuers.push(issuer);
      } catch {signal?.throwIfAborted();conflictingIssuers.push(issuer);}
    }
    for (const [issuer, marks] of byIssuer) {
      if (marks.size !== 1) {
        conflictingIssuers.push(issuer);
        continue;
      }
      const mark = marks.values().next().value as ReputationMark;
      votes.push({ issuer, mark });
      counts[mark]++;
    }
    votes.sort((a, b) => a.issuer.localeCompare(b.issuer));
    conflictingIssuers.sort();
    summaries.set(id,{kind,id,votes,counts,conflictingIssuers,rejectedDocuments});
  }
  return summaries;
}
