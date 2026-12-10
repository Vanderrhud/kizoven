import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { AuthApiError, type AuthRequestOptions } from "../auth-api";
import {
  fetchBillingBalance,
  fetchBillingLedger,
  InsufficientCreditsError,
  quoteClipSelection,
  type BillingBalance,
  type BillingLedgerEntry,
} from "../billing-api";
import { ClipperApiError, clipperApi } from "../clipper-api";

const API_BASE = "http://127.0.0.1:8000";
const BALANCE: BillingBalance = {
  balance: 0,
  rates: {
    analysis_per_minute: 7,
    render_per_clip: { "720p": 3, "1080p": 4 },
  },
};
const ENTRY: BillingLedgerEntry = {
  entry_type: "charge",
  amount: -7,
  balance_after: 0,
  reason: "analysis",
  job_id: "job_01",
  clip_id: null,
  created_at: "2026-12-10T09:00:00Z",
};

function mockRequest(path: string, response: Response): AuthRequestOptions {
  const signal = new AbortController().signal;
  return {
    apiBaseUrl: `${API_BASE}/`,
    signal,
    fetchImpl: async (input, init) => {
      assert.equal(input, `${API_BASE}${path}`);
      assert.equal(init?.method, "GET");
      assert.equal(init?.credentials, "include");
      assert.equal(init?.cache, "no-store");
      assert.equal(init?.signal, signal);
      return response;
    },
  };
}

describe("billing API client", () => {
  it("returns a zero balance and the configured rates", async () => {
    const options = mockRequest("/api/billing/balance", Response.json(BALANCE));
    assert.deepEqual(await fetchBillingBalance(options), BALANCE);
  });

  it("returns ledger entries and cursor with the default page size", async () => {
    const page = { entries: [ENTRY], next_cursor: "next" };
    const options = mockRequest(
      "/api/billing/ledger?limit=20",
      Response.json(page)
    );
    assert.deepEqual(await fetchBillingLedger(undefined, options), page);
  });

  it("encodes the opaque cursor and accepts an empty final page", async () => {
    const page = { entries: [], next_cursor: null };
    const options = mockRequest(
      "/api/billing/ledger?limit=10&cursor=next%2F%2B%3F%23%25",
      Response.json(page)
    );
    assert.deepEqual(
      await fetchBillingLedger({ limit: 10, cursor: "next/+?#%" }, options),
      page
    );
  });

  it("preserves the status when the session is rejected", async () => {
    const options = mockRequest(
      "/api/billing/balance",
      Response.json({}, { status: 401 })
    );
    await assert.rejects(fetchBillingBalance(options), (error) => {
      assert.ok(error instanceof AuthApiError);
      assert.equal(error.status, 401);
      return true;
    });
  });
});

describe("clip selection pricing", () => {
  it("uses the job resolution and allows an exact balance", () => {
    const billing = { ...BALANCE, balance: 6 };
    assert.deepEqual(quoteClipSelection(billing, "720p", 2), {
      cost: 6,
      canAfford: true,
    });
    assert.deepEqual(quoteClipSelection(billing, "1080p", 2), {
      cost: 8,
      canAfford: false,
    });
  });
});

describe("job credit errors", () => {
  it("recognizes a detail-free 402 on all billable job actions", async (t) => {
    const fetchImpl: typeof fetch = async (_input, init) => {
      assert.equal(init?.credentials, "include");
      return Response.json({ code: "insufficient_credits" }, { status: 402 });
    };
    t.mock.method(globalThis, "fetch", fetchImpl);
    const actions = [
      () => clipperApi.enqueueJob("job_01"),
      () => clipperApi.selectClips("job_01", ["clip_01"]),
      () => clipperApi.rerenderClip("job_01", "clip_01"),
    ];
    for (const action of actions) {
      await assert.rejects(action, (error) => {
        assert.ok(error instanceof InsufficientCreditsError);
        assert.equal(error.status, 402);
        assert.equal(error.code, "insufficient_credits");
        return true;
      });
    }
  });

  it("preserves existing structured job errors", async (t) => {
    t.mock.method(globalThis, "fetch", async () =>
      Response.json(
        {
          detail: { error_code: "job_conflict", user_message: "Job is busy." },
        },
        { status: 409 }
      )
    );
    await assert.rejects(clipperApi.enqueueJob("job_01"), (error) => {
      assert.ok(error instanceof ClipperApiError);
      assert.equal(error.status, 409);
      assert.equal(error.detail, "Job is busy.");
      assert.equal(error.errorCode, "job_conflict");
      return true;
    });
  });
});
