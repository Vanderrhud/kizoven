export type UpscaleScale = 2 | 4;
export type UpscalePreset = "balanced" | "portrait" | "crisp";
export type UpscaleFormat = "png" | "webp" | "jpeg";

export interface SavedUpscaledAsset {
  id: string;
  name: string;
  originalDataUrl: string;
  enhancedDataUrl: string;
  originalWidth: number;
  originalHeight: number;
  outputWidth: number;
  outputHeight: number;
  scale: UpscaleScale;
  preset: UpscalePreset;
  format: UpscaleFormat;
  fileSizeBytes: number;
  createdAt: string;
}

const STORAGE_KEY_PREFIX = "kizoven.upscaler.assets.v2:";
const MAX_STORED_ITEMS = 8;
const EMPTY_ASSETS: SavedUpscaledAsset[] = [];

export const UPSCALER_STORE_EVENT = "kizoven:upscaler-assets-updated";

const cachedSnapshots = new Map<
  string,
  { raw: string; assets: SavedUpscaledAsset[] }
>();

export function loadSavedUpscaledAssets(
  userId?: string | null
): SavedUpscaledAsset[] {
  if (!userId || typeof window === "undefined") return EMPTY_ASSETS;
  const key = `${STORAGE_KEY_PREFIX}${userId}`;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      cachedSnapshots.delete(key);
      return EMPTY_ASSETS;
    }
    const cached = cachedSnapshots.get(key);
    if (cached?.raw === raw) return cached.assets;

    const parsed = JSON.parse(raw) as unknown;
    const assets = Array.isArray(parsed)
      ? parsed.filter(
          (item): item is SavedUpscaledAsset =>
            typeof item === "object" &&
            item !== null &&
            typeof (item as SavedUpscaledAsset).id === "string" &&
            typeof (item as SavedUpscaledAsset).enhancedDataUrl === "string"
        )
      : EMPTY_ASSETS;
    cachedSnapshots.set(key, { raw, assets });
    return assets;
  } catch {
    return EMPTY_ASSETS;
  }
}

export function getSavedUpscaledAssetsServerSnapshot(): SavedUpscaledAsset[] {
  return EMPTY_ASSETS;
}

export function subscribeUpscaledAssets(onStoreChange: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handler = () => onStoreChange();
  window.addEventListener(UPSCALER_STORE_EVENT, handler);
  window.addEventListener("storage", handler);
  return () => {
    window.removeEventListener(UPSCALER_STORE_EVENT, handler);
    window.removeEventListener("storage", handler);
  };
}

export function saveUpscaledAsset(
  asset: SavedUpscaledAsset,
  userId?: string | null
): SavedUpscaledAsset[] {
  if (!userId || typeof window === "undefined") return EMPTY_ASSETS;
  const key = `${STORAGE_KEY_PREFIX}${userId}`;
  const existing = loadSavedUpscaledAssets(userId).filter(
    (item) => item.id !== asset.id
  );
  let next = [asset, ...existing].slice(0, MAX_STORED_ITEMS);

  // Gracefully trim oldest items if localStorage quota is exceeded by large data URLs.
  while (next.length > 0) {
    try {
      window.localStorage.setItem(key, JSON.stringify(next));
      window.dispatchEvent(new CustomEvent(UPSCALER_STORE_EVENT));
      return next;
    } catch {
      next = next.slice(0, -1);
    }
  }

  return [];
}

export function removeUpscaledAsset(
  assetId: string,
  userId?: string | null
): SavedUpscaledAsset[] {
  if (!userId || typeof window === "undefined") return EMPTY_ASSETS;
  const key = `${STORAGE_KEY_PREFIX}${userId}`;
  const next = loadSavedUpscaledAssets(userId).filter(
    (item) => item.id !== assetId
  );
  try {
    window.localStorage.setItem(key, JSON.stringify(next));
    window.dispatchEvent(new CustomEvent(UPSCALER_STORE_EVENT));
  } catch {
    // ignore storage errors on removal
  }
  return next;
}

export function removeSavedUpscaledAssets(userId: string): boolean {
  if (!userId || typeof window === "undefined") return false;
  const key = `${STORAGE_KEY_PREFIX}${userId}`;
  try {
    window.localStorage.removeItem(key);
    return true;
  } catch {
    return false;
  } finally {
    cachedSnapshots.delete(key);
    window.dispatchEvent(new Event(UPSCALER_STORE_EVENT));
  }
}
