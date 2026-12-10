import { getApiUrl } from "./env";
import {
  INSUFFICIENT_CREDITS_CODE,
  InsufficientCreditsError,
} from "./billing-api";
import type {
  ClipEditorPayload,
  ClipOverrides,
  JobConfig,
  JobSnapshot,
  PatchClipResponse,
  ProbeResponse,
  SourceType,
} from "../types/clipper";

export class ClipperApiError extends Error {
  status: number;
  detail: string;
  errorCode?: string;

  constructor(status: number, detail: string, errorCode?: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.errorCode = errorCode;
  }
}

export function resolveApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) return configured.replace(/\/+$/, "");
  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return getApiUrl().replace(/\/+$/, "");
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const base = resolveApiBaseUrl();
  const res = await fetch(`${base}${path}`, {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers || {}),
    },
  });

  if (!res.ok) {
    let detail = `Request failed (HTTP ${res.status})`;
    let errorCode: string | undefined;
    try {
      const data = await res.json();
      if (typeof data?.code === "string") errorCode = data.code;
      if (typeof data?.detail === "string") {
        detail = data.detail;
      } else if (
        data?.detail &&
        typeof data.detail === "object" &&
        !Array.isArray(data.detail)
      ) {
        if (typeof data.detail.user_message === "string") {
          detail = data.detail.user_message;
        }
        if (typeof data.detail.error_code === "string") {
          errorCode = data.detail.error_code;
        }
      } else if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
        detail = String(data.detail[0].msg);
      }
    } catch {
      // ignore non-json responses
    }
    if (res.status === 402 && errorCode === INSUFFICIENT_CREDITS_CODE) {
      throw new InsufficientCreditsError();
    }
    throw new ClipperApiError(res.status, detail, errorCode);
  }

  return (await res.json()) as T;
}

export function resolveArtifactUrl(
  jobId: string,
  storageKeyOrRel: string,
  fallbackRel: string
): string {
  let rel = String(storageKeyOrRel || "").trim();
  for (const prefix of [`outputs/jobs/${jobId}/`, `temp/jobs/${jobId}/`]) {
    if (rel.startsWith(prefix)) {
      rel = rel.slice(prefix.length);
      break;
    }
  }
  if (!rel) rel = fallbackRel;
  return `${resolveApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/artifacts/${rel.replace(/^\/+/, "")}`;
}

export function toApiUrl(pathOrUrl: string): string {
  if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl;
  return `${resolveApiBaseUrl()}${pathOrUrl.startsWith("/") ? "" : "/"}${pathOrUrl}`;
}

export function isApiRequestUrl(url: string, apiBaseUrl?: string): boolean {
  const base = (apiBaseUrl?.trim() || resolveApiBaseUrl()).replace(/\/+$/, "");
  try {
    const baseOrigin = new URL(base).origin;
    const resolved = /^https?:\/\//i.test(url)
      ? new URL(url)
      : new URL(url.startsWith("/") ? url : `/${url}`, base);
    return resolved.origin === baseOrigin;
  } catch {
    return false;
  }
}

export const clipperApi = {
  probeSource: (
    body: {
      source_url?: string;
      duration_sec?: number;
      title?: string;
      min_clip_sec?: number;
      max_clip_sec?: number;
    },
    options?: { signal?: AbortSignal }
  ) =>
    requestJson<ProbeResponse>("/api/probe", {
      method: "POST",
      body: JSON.stringify(body),
      signal: options?.signal,
    }),

  createJob: (body: {
    source_type: SourceType;
    source_uri: string;
    title?: string | null;
    min_clip_sec: number;
    max_clip_sec: number;
    job_config: JobConfig;
  }) =>
    requestJson<JobSnapshot>("/api/jobs", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listJobs: () => requestJson<{ jobs: JobSnapshot[] }>("/api/jobs"),

  getJob: (jobId: string, options?: { signal?: AbortSignal }) =>
    requestJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(jobId)}`, {
      signal: options?.signal,
    }),

  getUploadUrl: (jobId: string, filename: string) =>
    requestJson<{
      upload_url: string;
      method: string;
      object_key: string;
      content_type: string;
    }>(`/api/jobs/${encodeURIComponent(jobId)}/upload-url`, {
      method: "POST",
      body: JSON.stringify({ filename }),
    }),

  uploadLocalFallback: async (jobId: string, file: File): Promise<void> => {
    const res = await fetch(
      `${resolveApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/upload-local?filename=${encodeURIComponent(file.name)}`,
      { method: "PUT", credentials: "include", body: file }
    );
    if (!res.ok) {
      throw new ClipperApiError(
        res.status,
        "Could not upload video file to workspace"
      );
    }
  },

  uploadFileWithProgress: (
    uploadUrl: string,
    file: File,
    contentType: string,
    onProgress: (pct: number) => void
  ): Promise<void> =>
    new Promise((resolve, reject) => {
      const targetUrl = toApiUrl(uploadUrl);
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", targetUrl, true);
      xhr.withCredentials = isApiRequestUrl(targetUrl);
      if (contentType) xhr.setRequestHeader("Content-Type", contentType);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && ev.total > 0) {
          onProgress(Math.min(100, Math.round((ev.loaded / ev.total) * 100)));
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          onProgress(100);
          resolve();
        } else {
          reject(
            new ClipperApiError(
              xhr.status,
              `Upload failed (HTTP ${xhr.status})`
            )
          );
        }
      };
      xhr.onerror = () =>
        reject(new ClipperApiError(0, "Upload connection interrupted"));
      xhr.send(file);
    }),

  enqueueJob: (jobId: string, action = "run_all") =>
    requestJson<JobSnapshot>(
      `/api/jobs/${encodeURIComponent(jobId)}/enqueue?action=${encodeURIComponent(action)}`,
      { method: "POST" }
    ),

  cancelJob: (jobId: string) =>
    requestJson<JobSnapshot>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    }),

  selectClips: (jobId: string, selectedClipIds: string[]) =>
    requestJson<JobSnapshot>(
      `/api/jobs/${encodeURIComponent(jobId)}/select-clips`,
      {
        method: "POST",
        body: JSON.stringify({
          selected_clip_ids: selectedClipIds,
          async_mode: true,
        }),
      }
    ),

  deleteJob: (jobId: string) =>
    requestJson<{ deleted: boolean; job_id: string }>(
      `/api/jobs/${encodeURIComponent(jobId)}`,
      { method: "DELETE" }
    ),

  getArtifactJson: <T>(
    jobId: string,
    relPath: string,
    options?: { signal?: AbortSignal }
  ) =>
    requestJson<T>(
      `/api/jobs/${encodeURIComponent(jobId)}/artifacts/${relPath.replace(/^\/+/, "")}`,
      { signal: options?.signal }
    ),

  getClipEditor: (
    jobId: string,
    clipId: string,
    options?: { signal?: AbortSignal }
  ) =>
    requestJson<ClipEditorPayload>(
      `/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}/editor`,
      { signal: options?.signal }
    ),

  patchClipOverrides: (
    jobId: string,
    clipId: string,
    overrides: Partial<ClipOverrides>
  ) =>
    requestJson<PatchClipResponse>(
      `/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(overrides),
      }
    ),

  rerenderClip: (
    jobId: string,
    clipId: string,
    overrides?: Partial<ClipOverrides>
  ) =>
    requestJson<JobSnapshot>(
      `/api/jobs/${encodeURIComponent(jobId)}/clips/${encodeURIComponent(clipId)}/rerender`,
      {
        method: "POST",
        body: overrides ? JSON.stringify(overrides) : undefined,
      }
    ),

  subscribeJobEvents: (
    jobId: string,
    onUpdate: (snapshot: JobSnapshot) => void,
    onError?: () => void
  ): (() => void) => {
    const url = `${resolveApiBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/events`;
    const es = new EventSource(url, { withCredentials: true });
    es.addEventListener("job_update", (ev) => {
      try {
        const snap = JSON.parse((ev as MessageEvent).data) as JobSnapshot;
        onUpdate(snap);
      } catch {
        // ignore malformed chunk
      }
    });
    es.onerror = () => {
      onError?.();
    };
    return () => es.close();
  },
};
