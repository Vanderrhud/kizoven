const AUTH_HINT_COOKIE_NAME = "kizoven_auth_hint";

/**
 * Parses a raw cookie header/document string for the non-sensitive `kizoven_auth_hint`
 * companion cookie set by `kizoven-api` alongside the `HttpOnly` `kizoven_session` cookie.
 */
export function hasAuthHintCookie(cookieString: string): boolean {
  if (!cookieString) return false;
  return cookieString.split(";").some((part) => {
    const trimmed = part.trim();
    if (!trimmed.startsWith(`${AUTH_HINT_COOKIE_NAME}=`)) {
      return false;
    }
    const value = trimmed.slice(AUTH_HINT_COOKIE_NAME.length + 1).trim();
    return Boolean(value) && value !== "0" && value.toLowerCase() !== "false";
  });
}

/**
 * Lightweight client-side session hint adapter for smart navbar CTAs.
 */
export function hasSessionHint(): boolean {
  if (typeof document === "undefined") {
    return false;
  }
  return hasAuthHintCookie(document.cookie);
}
