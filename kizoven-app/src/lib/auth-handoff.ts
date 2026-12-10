const REDIRECT_ORIGIN = "http://localhost";
// eslint-disable-next-line no-control-regex -- Reject ASCII control characters in redirect targets.
const ASCII_CONTROL_CHARACTERS = /[\x00-\x1f\x7f]/;

/**
 * Sanitizes a `?next=...` redirect target to prevent open redirects.
 * Only relative internal paths starting with a single `/` are permitted.
 */
export function sanitizeNextPath(raw: string | null | undefined): string {
  if (!raw || ASCII_CONTROL_CHARACTERS.test(raw)) return "/";
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return "/";
  // Block protocol smuggling like `/\evil.com` or `https://` before query string
  const pathPart = trimmed.split(/[?#]/)[0] || "";
  if (pathPart.includes("\\") || pathPart.includes("://")) return "/";
  try {
    return new URL(trimmed, REDIRECT_ORIGIN).origin === REDIRECT_ORIGIN
      ? trimmed
      : "/";
  } catch {
    return "/";
  }
}

export function hasClipperUrlHandoff(safeNext: string): boolean {
  if (!safeNext.startsWith("/clipper")) return false;
  const qIndex = safeNext.indexOf("?");
  if (qIndex === -1) return false;
  const params = new URLSearchParams(safeNext.slice(qIndex + 1));
  return Boolean(params.get("url")?.trim());
}

export function buildAuthRoute(
  basePath: "/login" | "/signup" | "/verify-email" | "/auth/callback",
  params: Record<string, string | null | undefined>
): string {
  const qs = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val && val.trim()) {
      qs.set(key, val.trim());
    }
  }
  const query = qs.toString();
  return query ? `${basePath}?${query}` : basePath;
}
