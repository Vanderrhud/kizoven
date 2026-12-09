import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  buildMergedWordEdits,
  isDeduplicatedOrExistingJob,
  startJobLiveSync,
} from "../clipper-helpers";
import type { EditorWord, JobSnapshot, WordEdit } from "../../../types/clipper";

function makeSnapshot(overrides: Partial<JobSnapshot> = {}): JobSnapshot {
  return {
    job_id: "job_123",
    user_id: null,
    source_type: "youtube_url",
    source_uri: "https://youtube.com/watch?v=test",
    title: "Test Video",
    min_clip_sec: 30,
    max_clip_sec: 75,
    job_config: {
      process_mode: "auto",
      min_clips: 1,
      max_clips: 5,
      min_clip_sec: 30,
      max_clip_sec: 75,
      angle_preset: "auto_viral",
      custom_brief: "",
      keyterms: [],
      framing_mode: "single_smart",
      subtitle_preset: "viral_pop",
      output_resolution: "720p",
    },
    status: "queued",
    created_at: "2026-12-08T00:00:00Z",
    updated_at: "2026-12-08T00:00:00Z",
    blocks: [],
    clips: [],
    artifacts: [],
    ...overrides,
  };
}

describe("isDeduplicatedOrExistingJob", () => {
  it("returns true when deduplicated is true regardless of status", () => {
    assert.equal(
      isDeduplicatedOrExistingJob({ deduplicated: true, status: "created" }),
      true
    );
    assert.equal(
      isDeduplicatedOrExistingJob({ deduplicated: true, status: "queued" }),
      true
    );
  });

  it("returns true for non-created job statuses even without deduplicated flag", () => {
    for (const status of [
      "queued",
      "running",
      "in_progress",
      "awaiting_selection",
      "completed",
    ] as const) {
      assert.equal(isDeduplicatedOrExistingJob({ status }), true);
    }
  });

  it("returns false for a fresh created job without deduplicated flag", () => {
    assert.equal(isDeduplicatedOrExistingJob({ status: "created" }), false);
    assert.equal(
      isDeduplicatedOrExistingJob({ deduplicated: false, status: "created" }),
      false
    );
  });
});

describe("buildMergedWordEdits", () => {
  const activeWords: EditorWord[] = [
    {
      start_ms: 5000,
      end_ms: 5400,
      clip_start_sec: 0,
      clip_end_sec: 0.4,
      orig_word: "hello",
      text: "Hello",
    },
    {
      start_ms: 5500,
      end_ms: 5900,
      clip_start_sec: 0.5,
      clip_end_sec: 0.9,
      orig_word: "world",
      text: "world",
    },
  ];

  it("preserves saved word_edits outside the active trim window", () => {
    const savedOutside: WordEdit[] = [
      { start_ms: 1000, end_ms: 1400, text: "Intro" },
      { start_ms: 5000, end_ms: 5400, text: "Hello" },
      { start_ms: 9200, end_ms: 9600, text: "Outro!" },
    ];

    const merged = buildMergedWordEdits(activeWords, savedOutside, {
      "5000:5400": "Hello",
      "5500:5900": "Kizoven",
    });

    assert.deepEqual(merged, [
      { start_ms: 1000, end_ms: 1400, text: "Intro" },
      { start_ms: 5000, end_ms: 5400, text: "Hello" },
      { start_ms: 5500, end_ms: 5900, text: "Kizoven" },
      { start_ms: 9200, end_ms: 9600, text: "Outro!" },
    ]);
  });

  it("clears an active word override when reverted to orig_word without dropping out-of-window edits", () => {
    const savedOutside: WordEdit[] = [
      { start_ms: 1000, end_ms: 1400, text: "Intro" },
      { start_ms: 5000, end_ms: 5400, text: "Hello" },
    ];

    const merged = buildMergedWordEdits(activeWords, savedOutside, {
      "5000:5400": "hello",
    });

    assert.deepEqual(merged, [{ start_ms: 1000, end_ms: 1400, text: "Intro" }]);
  });

  it("sorts merged edits chronologically and deduplicates keys", () => {
    const saved: WordEdit[] = [
      { start_ms: 8000, end_ms: 8300, text: "Later" },
      { start_ms: 8000, end_ms: 8300, text: "Later" },
      { start_ms: 2000, end_ms: 2300, text: "Earlier" },
    ];

    const merged = buildMergedWordEdits(activeWords, saved, {
      "5000:5400": "Hi",
    });

    assert.deepEqual(merged, [
      { start_ms: 2000, end_ms: 2300, text: "Earlier" },
      { start_ms: 5000, end_ms: 5400, text: "Hi" },
      { start_ms: 8000, end_ms: 8300, text: "Later" },
    ]);
  });
});

describe("startJobLiveSync", () => {
  it("does not poll while SSE is healthy", async () => {
    let pollCalls = 0;
    let onUpdateCb: ((snap: JobSnapshot) => void) | null = null;
    const received: JobSnapshot[] = [];

    const sync = startJobLiveSync({
      jobId: "job_123",
      pollIntervalMs: 15,
      subscribeJobEvents: (_jobId, onUpdate) => {
        onUpdateCb = onUpdate;
        return () => {};
      },
      getJob: async () => {
        pollCalls += 1;
        return makeSnapshot();
      },
      onSnapshot: (snap) => received.push(snap),
    });

    onUpdateCb!(makeSnapshot({ status: "running" }));
    await new Promise((r) => setTimeout(r, 45));

    assert.equal(pollCalls, 0);
    assert.equal(received.length, 1);
    assert.equal(received[0].status, "running");
    sync.dispose();
  });

  it("serializes fallback polling on SSE error without overlapping requests or duplicate timers", async () => {
    let inFlight = 0;
    let maxInFlight = 0;
    let completedPolls = 0;
    let onErrorCb: (() => void) | null = null;
    const received: JobSnapshot[] = [];
    let resolveTwoDone!: () => void;
    const twoDone = new Promise<void>((resolve) => {
      resolveTwoDone = resolve;
    });

    const sync = startJobLiveSync({
      jobId: "job_123",
      pollIntervalMs: 5,
      subscribeJobEvents: (_jobId, _onUpdate, onError) => {
        onErrorCb = onError ?? null;
        return () => {};
      },
      getJob: async (_jobId, options) => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        await new Promise((r) => setTimeout(r, 15));
        inFlight -= 1;
        if (options?.signal?.aborted) {
          throw new Error("aborted");
        }
        completedPolls += 1;
        if (completedPolls >= 2) {
          resolveTwoDone();
        }
        return makeSnapshot({ updated_at: `tick_${completedPolls}` });
      },
      onSnapshot: (snap) => received.push(snap),
    });

    // Repeated SSE error callbacks must not spawn duplicate poll loops.
    onErrorCb!();
    onErrorCb!();
    onErrorCb!();

    await twoDone;
    await new Promise((r) => setTimeout(r, 0));
    sync.dispose();

    assert.equal(maxInFlight, 1);
    assert.ok(completedPolls >= 2);
    assert.equal(received.length, completedPolls);
  });

  it("aborts in-flight poll and drops stale poll response when SSE delivers a newer update", async () => {
    let onUpdateCb: ((snap: JobSnapshot) => void) | null = null;
    let onErrorCb: (() => void) | null = null;
    let pollSignal: AbortSignal | undefined;
    let resolvePoll!: (snap: JobSnapshot) => void;
    let markPollStarted!: () => void;
    const pollStarted = new Promise<void>((resolve) => {
      markPollStarted = resolve;
    });
    const received: JobSnapshot[] = [];

    const sync = startJobLiveSync({
      jobId: "job_123",
      pollIntervalMs: 5,
      subscribeJobEvents: (_jobId, onUpdate, onError) => {
        onUpdateCb = onUpdate;
        onErrorCb = onError ?? null;
        return () => {};
      },
      getJob: (_jobId, options) => {
        pollSignal = options?.signal;
        markPollStarted();
        return new Promise((resolve) => {
          resolvePoll = resolve;
        });
      },
      onSnapshot: (snap) => received.push(snap),
    });

    onErrorCb!();
    await pollStarted;
    assert.ok(pollSignal);
    assert.equal(pollSignal.aborted, false);

    // SSE recovers and delivers a fresh snapshot while poll is still in flight.
    onUpdateCb!(makeSnapshot({ status: "completed", updated_at: "sse_fresh" }));
    assert.equal(pollSignal.aborted, true);

    // Even if the underlying fetch resolves late despite abort, it must be dropped.
    resolvePoll(makeSnapshot({ status: "queued", updated_at: "poll_stale" }));
    await new Promise((r) => setTimeout(r, 10));

    assert.deepEqual(
      received.map((s) => s.updated_at),
      ["sse_fresh"]
    );
    sync.dispose();
  });

  it("drops stale poll response when invalidateInFlight is called", async () => {
    let onErrorCb: (() => void) | null = null;
    let pollCount = 0;
    let firstSignal: AbortSignal | undefined;
    let resolveFirst!: (snap: JobSnapshot) => void;
    let markFirstStarted!: () => void;
    let markSecondDone!: () => void;
    const firstStarted = new Promise<void>((resolve) => {
      markFirstStarted = resolve;
    });
    const secondDone = new Promise<void>((resolve) => {
      markSecondDone = resolve;
    });
    const received: JobSnapshot[] = [];

    const sync = startJobLiveSync({
      jobId: "job_123",
      pollIntervalMs: 5,
      subscribeJobEvents: (_jobId, _onUpdate, onError) => {
        onErrorCb = onError ?? null;
        return () => {};
      },
      getJob: (_jobId, options) => {
        pollCount += 1;
        if (pollCount === 1) {
          firstSignal = options?.signal;
          markFirstStarted();
          return new Promise((resolve) => {
            resolveFirst = resolve;
          });
        }
        return Promise.resolve(makeSnapshot({ updated_at: "poll_second" }));
      },
      onSnapshot: (snap) => {
        received.push(snap);
        if (snap.updated_at === "poll_second") {
          markSecondDone();
        }
      },
    });

    onErrorCb!();
    await firstStarted;
    assert.equal(pollCount, 1);

    sync.invalidateInFlight();
    assert.equal(firstSignal?.aborted, true);

    resolveFirst(makeSnapshot({ updated_at: "poll_stale_first" }));
    await secondDone;

    assert.ok(received.every((s) => s.updated_at !== "poll_stale_first"));
    assert.ok(received.some((s) => s.updated_at === "poll_second"));
    sync.dispose();
  });

  it("aborts in-flight poll, stops timers, and unsubscribes SSE on dispose", async () => {
    let unsubscribed = false;
    let onErrorCb: (() => void) | null = null;
    let pollSignal: AbortSignal | undefined;
    let resolvePoll!: (snap: JobSnapshot) => void;
    let markPollStarted!: () => void;
    const pollStarted = new Promise<void>((resolve) => {
      markPollStarted = resolve;
    });
    const received: JobSnapshot[] = [];

    const sync = startJobLiveSync({
      jobId: "job_123",
      pollIntervalMs: 5,
      subscribeJobEvents: (_jobId, _onUpdate, onError) => {
        onErrorCb = onError ?? null;
        return () => {
          unsubscribed = true;
        };
      },
      getJob: (_jobId, options) => {
        pollSignal = options?.signal;
        markPollStarted();
        return new Promise((resolve) => {
          resolvePoll = resolve;
        });
      },
      onSnapshot: (snap) => received.push(snap),
    });

    onErrorCb!();
    await pollStarted;
    assert.ok(pollSignal);

    sync.dispose();
    assert.equal(unsubscribed, true);
    assert.equal(pollSignal.aborted, true);

    resolvePoll(makeSnapshot({ updated_at: "after_dispose" }));
    await new Promise((r) => setTimeout(r, 15));
    assert.equal(received.length, 0);
  });
});
