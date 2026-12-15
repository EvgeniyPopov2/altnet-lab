export type PrivacyProfile = "anon" | "fast";

export type EsmFamily = "anon" | "fast";

export type ContactCapabilities = {
  contactId: string;

  /**
   * Есть ли у контакта “анонимный путь” (onion-адрес Tor).
   */
  supportsAnon: boolean;

  /**
   * Есть ли у контакта “быстрый путь” (адрес Yggdrasil).
   */
  supportsFast: boolean;
};

export type EffectiveSessionMode = {
  family: EsmFamily;

  /**
   * compat=true когда локальный профиль Fast, но сессия упала в anon-family
   * из-за требований/возможностей собеседника.
   */
  compat: boolean;

  /**
   * Есть ли общий путь вообще (иначе fail-closed).
   */
  commonPath: boolean;

  /**
   * Короткое объяснение (для UI).
   */
  reason: string;
};

export type RtcPolicy = {
  transport: "yggdrasil" | "unavailable";
  note: string;
};
