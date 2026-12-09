import type { EditorWord, JobSnapshot, WordEdit } from "@/types/clipper";

/**
 * Return true when POST /api/jobs returned a deduplicated or already-progressed job
 * rather than a brand-new `"created"` draft owned by the current submission.
 */
export function isDeduplicatedOrExistingJob(
  job: Pick<JobSnapshot, "deduplicated" | "status">
): boolean {
  return Boolean(job.deduplicated) || job.status !== "created";
}

/**
 * Merge edited active transcript words with previously saved `word_edits` outside
 * the current trim window so narrowing trim never discards out-of-window edits.
 */
export function buildMergedWordEdits(
  clipWords: readonly EditorWord[],
  savedWordEdits: readonly WordEdit[] | undefined,
  editedWords: Readonly<Record<string, string>>
): WordEdit[] {
  const activeWordKeys = new Set(
    clipWords.map((word) => `${word.start_ms}:${word.end_ms}`)
  );
  const merged = new Map<string, WordEdit>();

  for (const edit of savedWordEdits ?? []) {
    const key = `${edit.start_ms}:${edit.end_ms}`;
    if (!activeWordKeys.has(key)) {
      merged.set(key, {
        start_ms: edit.start_ms,
        end_ms: edit.end_ms,
        text: edit.text,
      });
    }
  }

  for (const word of clipWords) {
    const key = `${word.start_ms}:${word.end_ms}`;
    const updatedText = editedWords[key];
    if (
      typeof updatedText === "string" &&
      updatedText.trim() !== word.orig_word
    ) {
      merged.set(key, {
        start_ms: word.start_ms,
        end_ms: word.end_ms,
        text: updatedText.trim(),
      });
    }
  }

  return Array.from(merged.values()).sort(
    (a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms
  );
}

export interface JobLiveSyncOptions {
  jobId: string;
  subscribeJobEvents: (
    jobId: string,
    onUpdate: (snapshot: JobSnapshot) => void,
    onError?: () => void
  ) => () => void;
  getJob: (
    jobId: string,
    options?: { signal?: AbortSignal }
  ) => Promise<JobSnapshot>;
  onSnapshot: (snapshot: JobSnapshot) => void;
  pollIntervalMs?: number;
}

export interface JobLiveSyncHandle {
  invalidateInFlight: () => void;
  dispose: () => void;
}

/**
 * Coordinate SSE job updates with serialized fallback polling and stale-response cancellation.
 */
export function startJobLiveSync({
  jobId,
  subscribeJobEvents,
  getJob,
  onSnapshot,
  pollIntervalMs = 5000,
}: JobLiveSyncOptions): JobLiveSyncHandle {
  let disposed = false;
  let seq = 0;
  let pollingActive = false;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pollAbortController: AbortController | null = null;
  let pollInFlight = false;

  function clearPollTimer() {
    if (pollTimer !== null) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function abortInFlightPoll() {
    if (pollAbortController) {
      pollAbortController.abort();
      pollAbortController = null;
    }
    pollInFlight = false;
  }

  function stopPolling() {
    pollingActive = false;
    clearPollTimer();
    abortInFlightPoll();
  }

  function scheduleNextPoll() {
    if (disposed || !pollingActive || pollTimer !== null || pollInFlight) {
      return;
    }
    pollTimer = setTimeout(() => {
      pollTimer = null;
      void runPollOnce();
    }, pollIntervalMs);
  }

  async function runPollOnce() {
    if (disposed || !pollingActive || pollInFlight) return;
    pollInFlight = true;
    const controller = new AbortController();
    pollAbortController = controller;
    const requestSeq = ++seq;

    try {
      const snap = await getJob(jobId, { signal: controller.signal });
      if (
        disposed ||
        controller.signal.aborted ||
        !pollingActive ||
        requestSeq !== seq
      ) {
        return;
      }
      onSnapshot(snap);
    } catch {
      // ignore transient or aborted poll
    } finally {
      if (pollAbortController === controller) {
        pollAbortController = null;
        pollInFlight = false;
      }
      if (!disposed && pollingActive) {
        scheduleNextPoll();
      }
    }
  }

  const unsubscribeSse = subscribeJobEvents(
    jobId,
    (snap) => {
      if (disposed) return;
      seq += 1;
      stopPolling();
      onSnapshot(snap);
    },
    () => {
      if (disposed || pollingActive) return;
      pollingActive = true;
      scheduleNextPoll();
    }
  );

  return {
    invalidateInFlight: () => {
      if (disposed) return;
      seq += 1;
      abortInFlightPoll();
      if (pollingActive) {
        scheduleNextPoll();
      }
    },
    dispose: () => {
      if (disposed) return;
      disposed = true;
      seq += 1;
      unsubscribeSse();
      stopPolling();
    },
  };
}
