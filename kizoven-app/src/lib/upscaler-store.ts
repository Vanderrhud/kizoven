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

const STORAGE_KEY = "kizoven.upscaler.assets.v1";
const MAX_STORED_ITEMS = 8;
const EMPTY_ASSETS: SavedUpscaledAsset[] = [];

export const UPSCALER_STORE_EVENT = "kizoven:upscaler-assets-updated";

let cachedRaw: string | null = null;
let cachedAssets: SavedUpscaledAsset[] = EMPTY_ASSETS;

export function loadSavedUpscaledAssets(): SavedUpscaledAsset[] {
  if (typeof window === "undefined") return EMPTY_ASSETS;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === cachedRaw) return cachedAssets;
    cachedRaw = raw;
    if (!raw) {
      cachedAssets = EMPTY_ASSETS;
      return cachedAssets;
    }
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) {
      cachedAssets = EMPTY_ASSETS;
      return cachedAssets;
    }
    cachedAssets = parsed.filter(
      (item): item is SavedUpscaledAsset =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as SavedUpscaledAsset).id === "string" &&
        typeof (item as SavedUpscaledAsset).enhancedDataUrl === "string"
    );
    return cachedAssets;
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
  asset: SavedUpscaledAsset
): SavedUpscaledAsset[] {
  if (typeof window === "undefined") return [asset];
  const existing = loadSavedUpscaledAssets().filter(
    (item) => item.id !== asset.id
  );
  let next = [asset, ...existing].slice(0, MAX_STORED_ITEMS);

  // Gracefully trim oldest items if localStorage quota is exceeded by large data URLs.
  while (next.length > 0) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      window.dispatchEvent(new CustomEvent(UPSCALER_STORE_EVENT));
      return next;
    } catch {
      next = next.slice(0, -1);
    }
  }

  return [];
}

export function removeUpscaledAsset(assetId: string): SavedUpscaledAsset[] {
  if (typeof window === "undefined") return [];
  const next = loadSavedUpscaledAssets().filter((item) => item.id !== assetId);
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new CustomEvent(UPSCALER_STORE_EVENT));
  } catch {
    // ignore storage errors on removal
  }
  return next;
}
