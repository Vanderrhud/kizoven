export function getApiUrl(): string {
  return process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
}

export function getAppUrl(): string {
  return process.env.NEXT_PUBLIC_APP_URL || "http://127.0.0.1:3011";
}

export function getWebUrl(): string {
  return process.env.NEXT_PUBLIC_WEB_URL || "http://127.0.0.1:3012";
}
