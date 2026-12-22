import type { ContactCapabilities, EffectiveSessionMode, PrivacyProfile } from "./types";
import { computeEsm } from "./esm";
import { computeRtcPolicy } from "./rtc";

export type CallKind = "voice" | "video";

export type PolicyDecision =
  | {
      ok: true;
      esm: EffectiveSessionMode;
      rtc?: ReturnType<typeof computeRtcPolicy>;
    }
  | {
      ok: false;
      code: string;
      title: string;
      message: string;
      details?: string[];
      esm?: EffectiveSessionMode;
    };

export type CallCheckInput = {
  kind: CallKind;
  localProfile: PrivacyProfile;
  contact: ContactCapabilities;

  /**
   * E2E статус. Пока мок: в реале будет "есть ли установленная E2E-сессия".
   * В доктрине — без E2E отправка/сигналинг должен быть заблокирован (fail-closed).
   */
  e2eReady: boolean;

  /**
   * Для anon-family: “готов ли Tor путь”.
   * Пока мок: позже это будет приходить из TAL.
   */
  anonPathReady: boolean;

  /**
   * Для anon-family RTC: есть ли разрешённый TURN (allow-list).
   * Пока мок: позже приходит из TAL/настроек.
   */
  hasTurnAllowList: boolean;

  /**
   * @deprecated Игнорируется, в анонимном профиле видео запрещено.
   */
  allowVideoInAnon?: boolean;
};

export type MessageCheckInput = {
  localProfile: PrivacyProfile;
  contact: ContactCapabilities;

  /**
   * E2E статус. Пока мок: в реале будет "есть ли установленная E2E-сессия".
   * В доктрине — без E2E отправка должна быть заблокирована (fail-closed).
   */
  e2eReady: boolean;

  /**
   * Для anon-family: “готов ли Tor путь”.
   * Пока мок: позже это будет приходить из TAL.
   */
  anonPathReady: boolean;
};

/**
 * Проверка отправки сообщения (текст/вложения на уровне политики).
 * MVP: только инварианты безопасности + общий путь.
 */
export function checkSendMessage(input: MessageCheckInput): PolicyDecision {
  if (!input.e2eReady) {
    return {
      ok: false,
      code: "E2E_REQUIRED",
      title: "Отправка заблокирована",
      message: "Сквозное шифрование не готово. По правилам безопасности AltNet отправка без E2E запрещена (fail-closed).",
      details: ["Проверьте список устройств/ключей или повторите попытку позже."],
    };
  }

  const esm = computeEsm(input.localProfile, input.contact);
  if (!esm.commonPath) {
    return {
      ok: false,
      code: "NO_COMMON_PATH",
      title: "Нет безопасного пути",
      message: "Не удалось найти общий защищённый путь до собеседника. Отправка заблокирована (fail-closed).",
      details: [
        "Если вы в Anon — у собеседника должен быть анонимный адрес (Tor).",
        "Если вы в Fast — нужен адрес Yggdrasil собеседника.",
      ],
      esm,
    };
  }

  if (esm.family === "anon" && !input.anonPathReady) {
    return {
      ok: false,
      code: "ANON_PATH_NOT_READY",
      title: "Анонимный путь не готов",
      message: "Анонимный профиль включён, но анонимный транспорт ещё не готов. Отправка временно недоступна.",
      details: ["Подождите подключения Tor или переключитесь на быстрый профиль (если это допустимо)."],
      esm,
    };
  }

  return { ok: true, esm };
}

export function checkStartCall(input: CallCheckInput): PolicyDecision {
  if (!input.e2eReady) {
    return {
      ok: false,
      code: "E2E_REQUIRED",
      title: "Звонок заблокирован",
      message: "Сквозное шифрование не готово. По правилам безопасности звонки и сообщения без E2E запрещены.",
      details: ["Попробуйте позже или проверьте список устройств/ключей."],
    };
  }

  const esm = computeEsm(input.localProfile, input.contact);
  if (!esm.commonPath) {
    return {
      ok: false,
      code: "NO_COMMON_PATH",
      title: "Нет безопасного пути",
      message: "Не удалось найти общий защищённый путь до собеседника. Соединение заблокировано (fail-closed).",
      details: [
        input.kind === "video"
          ? "Для видео обоим участникам нужен быстрый профиль и проверенные быстрые адреса."
          : "Проверьте доступность адреса для выбранного профиля.",
        "Профиль не переключается автоматически.",
      ],
      esm,
    };
  }

  const rtc = computeRtcPolicy(esm);

  if (esm.family === "anon") {
    if (input.kind === "video") {
      return {
        ok: false,
        code: "ANON_CALL_UNAVAILABLE",
        title: "В анонимном профиле камера недоступна",
        message: "Для видео обоим участникам нужно выбрать быстрый профиль.",
        details: [rtc.note],
        esm,
      };
    }
    if (!input.anonPathReady) {
      return {
        ok: false,
        code: "ANON_PATH_NOT_READY",
        title: "Анонимный путь не готов",
        message: "Анонимный профиль включён, но анонимный транспорт ещё не готов. Звонок временно недоступен.",
        details: ["Подождите подключения Tor или переключитесь на быстрый профиль (если это допустимо)."],
        esm,
      };
    }

    return {
      ok: false,
      code: "ANON_CALL_UNAVAILABLE",
      title: "Нужно приглашение в «Эфир через Tor»",
      message: rtc.note,
      details: [],
      esm,
    };
  }

  return { ok: true, esm, rtc };
}
