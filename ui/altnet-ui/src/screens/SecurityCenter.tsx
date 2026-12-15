import { useEffect, useState } from "react";
import { CircleAlert, Cpu, Fingerprint, FlaskConical, KeyRound, Monitor, Shield, ShieldCheck, ShieldOff } from "lucide-react";
import { pushSecurityEvent } from "../core/security/bus";
import { dismiss } from "../core/security/storage";
import { usePanicMode } from "../core/security/usePanicMode";
import {
  addMockDevice, revokeDevice, rotateKeysAndSessions, setDeviceTrust, touchCurrentDevice,
  useSecurityCenterState, type DeviceTrust, type SecurityDevice,
} from "../core/security/center";
import "./securityCenter.css";

const trustLabels = {
  trusted: "Доверенное",
  untrusted: "Недоверенное",
  revoked: "Отозвано",
};
const deviceGroups = [
  { key: "trusted", title: "Доверенные устройства" },
  { key: "untrusted", title: "Новые и недоверенные" },
  { key: "revoked", title: "Отозванные устройства" },
] as const;

function fmtTs(ts?: number): string {
  if (!ts) return "—";
  return new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" }).format(ts);
}

function DeviceCard({ device, current }: { device: SecurityDevice; current: boolean }) {
  const StateIcon = device.trust === "trusted" ? ShieldCheck : device.trust === "untrusted" ? CircleAlert : ShieldOff;
  const DeviceIcon = current ? Monitor : Cpu;
  function revoke() {
    revokeDevice(device.id);
    pushSecurityEvent({
      severity: "warning", code: "DEVICE_REVOKED", title: "Устройство отозвано",
      message: "Устройство помечено как отозванное в локальной модели. Для завершения сценария выполните ротацию ключей и сессий.",
      details: ["Протоколу требуется подписанный манифест отзыва.", "После ротации старые сессии и ключи должны быть выведены из употребления."],
      ttlMs: 12000,
    });
  }
  return <article className="sc-device" aria-label={device.label}>
    <div className="sc-device-heading">
      <span className="sc-device-icon"><DeviceIcon size={20} aria-hidden="true"/></span>
      <div className="sc-device-name"><h3>{device.label}</h3>
        <span className="sc-time">{current ? "Текущее устройство" : "Активность"} · {fmtTs(device.lastSeenAt)}</span>
      </div>
      <span className="sc-trust" data-trust={device.trust}><StateIcon size={14} aria-hidden="true"/>{trustLabels[device.trust]}</span>
    </div>
    <details className="sc-identity"><summary>Идентификатор устройства</summary><code>{device.id}</code>
      {device.note && !current && <p>{device.note}</p>}
    </details>
    {!current && device.trust !== "revoked" && <div className="sc-actions">
      <button type="button" onClick={() => setDeviceTrust(device.id, device.trust === "trusted" ? "untrusted" : "trusted")}>
        {device.trust === "untrusted" ? "Доверять" : "Сделать недоверенным"}
      </button>
      <button type="button" className="sc-danger" onClick={revoke}>Отозвать</button>
    </div>}
    {current && device.trust === "untrusted" && <div className="sc-actions">
      <button type="button" onClick={() => setDeviceTrust(device.id, "trusted")}>Доверять</button>
    </div>}
  </article>;
}

export default function SecurityCenter() {
  const [panic, setPanic] = usePanicMode();
  const [state] = useSecurityCenterState();
  const [mockTrust, setMockTrust] = useState<DeviceTrust>("untrusted");

  useEffect(() => { touchCurrentDevice(); }, []);

  function rotate() {
    rotateKeysAndSessions();
    pushSecurityEvent({
      severity: "info", code: "ROTATION_DONE", title: "Ротация выполнена",
      message: "Обновлена эпоха ключей и сессий в локальной модели.",
      details: ["В сетевом протоколе потребуются перевыпуск ключей сессий и повторное согласование с участниками."],
      ttlMs: 8000,
    });
  }
  function hideHint() {
    dismiss("panic/security-center");
    pushSecurityEvent({
      severity: "info", code: "SECURITY_CENTER_HINTS_OFF", title: "Подсказки отключены",
      message: "Подсказка о переходе из режима паники к списку устройств скрыта.", ttlMs: 6000,
    });
  }
  function addDevice() {
    addMockDevice(mockTrust);
    pushSecurityEvent({
      severity: "info", code: "MOCK_DEVICE_ADDED", title: "Добавлено устройство (мок)",
      message: "Устройство добавлено в список локальной модели.", ttlMs: 6000,
    });
  }

  return <div className="sc-scroll"><section className="sc-page" aria-labelledby="sc-title">
    <header className="sc-page-head">
      <div className="sc-shield" aria-hidden="true"><Shield size={32}/></div>
      <div><h1 id="sc-title">Устройства и сессии</h1>
        <p>Локальная модель доверия, отзыва устройств и ротации ключей.</p>
      </div>
    </header>
    {panic && <section className="sc-panic" role="alert">
      <CircleAlert size={21} aria-hidden="true"/><div><h2>Паника включена</h2>
        <p>Режим требует блокировки сетевых действий. Проверьте неизвестные устройства и ротацию сессий.</p>
        <button type="button" className="sc-danger" onClick={() => setPanic(false)}>Выключить режим паники</button>
      </div>
    </section>}
    <div className="sc-columns">
      <div className="sc-inventory">
        {deviceGroups.map(({ key, title }) => {
          const items = state.devices.filter(device => device.trust === key);
          if (key === "revoked" && !items.length) return null;
          return <section key={key} className="sc-group" aria-label={title}>
            <h2>{title}<span className="sc-count">{items.length}</span></h2>
            {items.length ? items.map(device => <DeviceCard key={device.id} device={device} current={device.id === state.currentDeviceId}/>) : <p className="sc-empty">Здесь пока нет устройств.</p>}
          </section>;
        })}
      </div>
      <aside className="sc-tools">
        <section className="sc-tool sc-key">
          <KeyRound size={21} aria-hidden="true"/><h2>Ключи и сессии</h2>
          <dl><div><dt>Эпоха</dt><dd>{state.rotationEpoch}</dd></div>
            <div><dt>Последняя ротация</dt><dd>{state.lastRotationAt ? fmtTs(state.lastRotationAt) : "Ещё не проводилась"}</dd></div>
          </dl>
          <button type="button" className="sc-primary" onClick={rotate}>Выполнить ротацию</button>
        </section>
        <details className="sc-tool"><summary><Fingerprint size={19} aria-hidden="true"/>Правила защиты</summary>
          <p>Модель предполагает блокировку сети, звонков и отправки в режиме паники или без сквозного шифрования.</p>
          <p>При компрометации корневого ключа требуются отзыв устройства и перевыпуск доверенных ключей. Ротация обновляет сессии.</p>
          <p>Список устройств и отметки доверия хранятся локально.</p>
        </details>
        <details className="sc-tool"><summary><FlaskConical size={19} aria-hidden="true"/>Тестовое устройство</summary>
          <p>Добавьте устройство в модель, чтобы проверить доверие и отзыв.</p>
          <label className="sc-field">Статус устройства<select value={mockTrust} onChange={e => setMockTrust(e.target.value as DeviceTrust)}>
            <option value="untrusted">Недоверенное</option><option value="trusted">Доверенное</option>
          </select></label>
          <button type="button" onClick={addDevice}>Добавить устройство</button>
        </details>
        <details className="sc-tool"><summary><Shield size={19} aria-hidden="true"/>Режим паники</summary>
          <p>{panic ? "Режим паники включён." : "Режим паники выключен."}</p>
          <button type="button" onClick={hideHint}>Не показывать подсказку</button>
        </details>
      </aside>
    </div>
  </section></div>;
}
