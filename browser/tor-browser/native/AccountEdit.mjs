// Этот модуль встраивается в привилегированный пакет. Параметры из страницы
// не выбирают имя функции, хранилище, сертификат или содержимое новой записи.
import {confirmInvitation,inspectInvitation,inspectEnrollment} from "../../../ui/altnet-ui/src/core/identity/account.ts";
import {boundedText,hexFingerprint} from "../../../ui/altnet-ui/src/core/identity/accountCrypto.ts";
import {validateLabels} from "../../../ui/altnet-ui/src/core/identity/accountRoster.ts";
import {validMailName} from "../../../ui/altnet-ui/src/core/identity/mailClaim.ts";
import {parseShowcase} from "../../../ui/altnet-ui/src/core/identity/profileShowcase.ts";
import {glyphLabels,colorLabels} from "../../../ui/altnet-ui/src/design/signLabels.ts";
import {reputationId} from "../../../ui/altnet-ui/src/core/identity/reputation.ts";

function check(value) { if(!value)throw Error("Некорректное действие"); }
export async function describeEdit(raw,profile) {
  check(typeof raw==="string" && raw.length<=6*1024*1024+1024 && ["anon","fast"].includes(profile));
  const data=JSON.parse(raw);
  check(data && data.profile===profile && !Array.isArray(data));
  const keys=(...fields)=>{
    check(Object.keys(data).length===fields.length+2 && fields.every(k=>Object.hasOwn(data,k) &&
      (typeof data[k]==="string" || (k==="mark" && data[k]===null))));
  };
  const id=()=>{keys("id");check(/^[a-f0-9]{64}$/.test(data.id));return data.id;};
  let detail;
  switch(data.op) {
    case "devicePrepare":
      detail="Подтвердить локальную историю, включая ранее принятые записи отозванных устройств, и подготовить пакет?\n"+id();break;
    case "deviceReceive":
      keys("id","packet");
      check(/^[a-f0-9]{64}$/.test(data.id) && /^(?:alt-device-sync-v2|alt-device-roster-v1)\.[\w.-]+$/.test(data.packet));
      detail=(data.packet.startsWith("alt-device-roster-")?"Обновить список устройств?":"Проверить и применить изменения контактов, отметок и списка устройств?")+"\n"+data.id;
      break;
    case "deviceResolve":
      keys("kind","id");
      if(["contact","received"].includes(data.kind))check(/^[a-f0-9]{64}$/.test(data.id));
      else check(["person","content"].includes(data.kind)&&reputationId(data.kind,data.id)===data.id);
      detail="Оставить местный вариант спорной записи на всех устройствах?\n"+data.id;break;
    case "mailName":
      keys("name");
      check(data.name===""||validMailName(data.name));
      detail=data.name?"Подписать адрес "+data.name+"@mail.alt? Он будет виден получателям полной карточки этого профиля.":
        "Убрать короткий адрес из новой карточки этого профиля?";
      break;
    case "rename":
      keys("name","callsign",...(Object.hasOwn(data,"showcase")?["showcase"]:[]));
      validateLabels(data.name,data.callsign);
      detail="Сохранить имя «"+data.name+"» и позывной «"+data.callsign+"»?";
      if(Object.hasOwn(data,"showcase")){
        const view=parseShowcase(data.showcase);
        detail+=view?"\nВключить в открытую карточку знак «"+glyphLabels[view.glyph]+"», цвет «"+colorLabels[view.palette]+"»?"+
          (view.bio?"\nО себе — "+view.bio:"")+view.items.map(i=>"\n"+i.title+" · "+i.cid).join(""):
          "\nУбрать оформление и подборку из новой карточки?";
      }
      break;
    case "approve": {
      keys("request","pairingCode");
      check(data.request.startsWith("alt-enroll-v2.") && /^[a-f0-9]{64}$/.test(data.pairingCode));
      const request=await inspectEnrollment(data.request,data.pairingCode);
      detail="Подключить устройство «"+request.deviceName+"» к обеим карточкам и передать контакты и оценки?\n"+
        "Конец кода сопряжения — "+data.pairingCode.slice(-8);
      break;
    }
    case "revokePair": detail="Отозвать доступ устройства одновременно к обеим карточкам?\n"+id();break;
    case "revoke": detail="Отозвать доступ устройства к этой карточке?\n"+id();break;
    case "bind": keys();check(profile==="fast");detail="Привязать местный сертификат звонков к быстрой карточке?";break;
    case "trust":
    case "update": {
      const trust=data.op==="trust";
      if(trust) keys("token","fingerprint"); else keys("token");
      const card=trust?await confirmInvitation(data.token,hexFingerprint(data.fingerprint),profile):
        await inspectInvitation(data.token,profile);
      detail=(trust?"Добавить в проверенные":"Обновить карточку контакта")+" «"+card.name+"»?\n"+card.fingerprint;
      break;
    }
    case "remove": detail="Исключить контакт из проверенных?\n"+id();break;
    case "removeRating": detail="Удалить полученную оценку?\n"+id();break;
    case "mark": {
      keys("id","kind","label","mark");
      check(reputationId(data.kind,data.id)===data.id);
      if(data.label)boundedText(data.label,120,"Подпись");
      const names={trusted:"Доверяю",caution:"Осторожно",blocked:"Заблокировано"};
      check(data.mark===null || Object.hasOwn(names,data.mark));
      detail=(data.mark===null?"Снять отметку?":"Поставить отметку «"+names[data.mark]+"»?")+"\n"+data.id;
      break;
    }
    default: throw Error("Неизвестное действие");
  }
  const prefix=profile==="anon"?"Анонимная карточка":"Быстрая карточка";
  return {data:Object.freeze(data),description:prefix+"\n"+detail,vaultOnly:["mailName","rename","approve","revoke","revokePair","bind"].includes(data.op)};
}

export async function performEdit(service,{data:d}) {
  switch(d.op) {
    case "devicePrepare":
      await service.prepareOwnDevicePacket(d.profile,d.id,true);return;
    case "deviceReceive":
      if(d.packet.startsWith("alt-device-roster-"))await service.receiveOwnRosterPacket(d.profile,d.id,d.packet);
      else await service.receiveOwnDevicePacket(d.profile,d.id,d.packet);
      return;
    case "deviceResolve":
      await service.resolveOwnDeviceConflict(d.profile,d.kind,d.id);return;
    case "mailName": return service.setMailName(d.profile,d.name);
    case "rename": return service.rename(d.profile,{name:d.name,callsign:d.callsign,
      ...(Object.hasOwn(d,"showcase")?{showcase:parseShowcase(d.showcase)}:{})});
    case "approve": {
      const response=await service.approveEnrollment(d.request,d.pairingCode);
      check(/^alt-approved-v2\.[\w.-]+$/.test(response));
      return response;
    }
    case "revokePair": return service.revokePair(d.profile,d.id);
    case "revoke": return service.revokeDevice(d.profile,d.id);
    case "bind": return service.bindFastCertificate();
    case "trust": return service.trustContact(d.profile,d.token,d.fingerprint);
    case "update": return service.updateContact(d.profile,d.token);
    case "remove": return service.removeContact(d.profile,d.id);
    case "mark": return service.setReputation(d.profile,d.kind,d.id,d.mark,d.label);
    case "removeRating": return service.removeReceivedReputation(d.profile,d.id);
    default: throw Error("Неизвестное действие");
  }
}
