import type { ContactCapabilities, EffectiveSessionMode, PrivacyProfile } from "./types";

/**
 * Правило:
 * - если локально Anon → вся сессия Anon
 * - если локально Fast:
 *    - если у контакта есть Fast → Fast
 *    - иначе нет общего маршрута
 *    - иначе нет общего пути (fail-closed)
 */
export function computeEsm(localProfile: PrivacyProfile, contact: ContactCapabilities): EffectiveSessionMode {
  if (localProfile === "anon") {
    if (!contact.supportsAnon) {
      return {
        family: "anon",
        compat: false,
        commonPath: false,
        reason: "Вы в анонимном профиле, но у собеседника нет анонимного адреса (Tor). Безопасного пути нет (fail-closed).",
      };
    }
    return {
      family: "anon",
      compat: false,
      commonPath: true,
      reason: "По настройкам прототипа выбран анонимный маршрут. Реальное соединение и маршрут не подтверждены.",
    };
  }

  // localProfile === "fast"
  if (contact.supportsFast) {
    return {
      family: "fast",
      compat: false,
      commonPath: true,
      reason: "По настройкам прототипа выбран быстрый маршрут. Его фактическая доступность не подтверждена.",
    };
  }

  return {
    family: "fast",
    compat: false,
    commonPath: false,
    reason: "У контакта нет адреса Yggdrasil для быстрого профиля.",
  };
}
