export const SUPPORTED_LOCALES = ["en", "id"] as const;
export type AppLocale = (typeof SUPPORTED_LOCALES)[number];
export const DEFAULT_LOCALE: AppLocale = "en";
export const LOCALE_COOKIE_NAME = "kizoven_locale";

export const LOCALE_LABELS: Record<AppLocale, string> = {
  en: "EN",
  id: "ID",
};

export function resolveLocale(raw: string | undefined | null): AppLocale {
  if (!raw) return DEFAULT_LOCALE;
  const normalized = raw.trim().toLowerCase();
  if ((SUPPORTED_LOCALES as readonly string[]).includes(normalized)) {
    return normalized as AppLocale;
  }
  return DEFAULT_LOCALE;
}
