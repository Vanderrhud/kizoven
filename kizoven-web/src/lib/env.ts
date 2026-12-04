export function getWebUrl(): string {
  return process.env.NEXT_PUBLIC_WEB_URL || "http://127.0.0.1:3012";
}

export function getAppUrl(): string {
  return process.env.NEXT_PUBLIC_APP_URL || "http://127.0.0.1:3011";
}
