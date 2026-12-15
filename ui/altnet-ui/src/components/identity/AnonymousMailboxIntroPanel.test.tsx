import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import AnonymousMailboxIntroPanel from "./AnonymousMailboxIntroPanel";
import type { ContactPreview } from "../../core/identity/accountService";

const contact:ContactPreview={id:"a".repeat(64),displayName:"Маяк",callsign:"луч",fingerprint:"a".repeat(64),revision:1,
  devices:[{id:"b".repeat(64),label:"Планшет",key:"public",revoked:false},
    {id:"c".repeat(64),label:"Отозванное устройство",key:"public",revoked:true}]};

describe("Ручной приём адреса Tor",()=>{
  it("предлагает только действующие устройства и честно описывает доступные действия",()=>{
    const html=renderToStaticMarkup(<AnonymousMailboxIntroPanel contact={contact} accept={async()=>({generation:1,revoked:false,expires:1})}/>);
    expect(html).toContain("Планшет");
    expect(html).not.toContain("Отозванное устройство");
    expect(html).toContain("Создание собственного конверта и автоматическая доставка оценок через Tor ещё не подключены");
    expect(html).toContain('data-identity-action="anonymous-mailbox-intro"');
    expect(html).toContain('maxLength="262144"');
    expect(html).not.toContain(".onion");
  });
  it("не разрешает приём при отсутствии действующих устройств",()=>{
    const html=renderToStaticMarkup(<AnonymousMailboxIntroPanel contact={{...contact,devices:contact.devices.map(d=>({...d,revoked:true}))}} accept={async()=>({generation:1,revoked:false,expires:1})}/>);
    expect(html).toContain("В карточке контакта нет действующих устройств");
    expect(html).toMatch(/data-identity-action="anonymous-mailbox-intro"[^>]*disabled/);
  });
});
