const SESSION_COOKIE_PREFIX = "kizoven_session=";

/**
 * Lightweight client-side session hint adapter for smart navbar CTAs.
 * Will be replaced by the verified `.kizoven.com` session check in Stage #2.
 */
export function hasSessionHint(): boolean {
  if (typeof document === "undefined") {
    return false;
  }
  return document.cookie
    .split(";")
    .some((part) => part.trim().startsWith(SESSION_COOKIE_PREFIX));
}
