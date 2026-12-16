import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  changeAccountPassword,
  AccountHasActiveJobsError,
  deleteAccount,
  describeSessionDevice,
  fetchAccountProfile,
  fetchAccountSessions,
  revokeAccountSession,
  revokeAllAccountSessions,
  updateAccountProfile,
  type AccountSessionItem,
} from "../account-api";
import {
  AuthApiError,
  type AuthRequestOptions,
  type AuthUser,
} from "../auth-api";

const API_BASE = "http://127.0.0.1:8000";
const USER: AuthUser = {
  user_id: "usr_01",
  email: "alex@studio.com",
  name: "Alex Rivera",
  avatar_url: null,
  auth_providers: ["email"],
  notify_job_finished: true,
  notify_product_updates: false,
  has_password: true,
  created_at: "2026-12-09T09:00:00Z",
  updated_at: "2026-12-10T09:00:00Z",
};

const SESSION: AccountSessionItem = {
  session_id: "session_01",
  created_at: "2026-12-10T08:00:00Z",
  last_seen_at: "2026-12-10T09:00:00Z",
  expires_at: "2026-12-11T08:00:00Z",
  user_agent: null,
  ip_address: "192.0.2.1",
  is_current: true,
};

function mockRequest(
  path: string,
  method: string,
  response: Response,
  body?: unknown
): AuthRequestOptions {
  const signal = new AbortController().signal;

  return {
    apiBaseUrl: `${API_BASE}/`,
    signal,
    fetchImpl: async (input, init) => {
      assert.equal(input, `${API_BASE}${path}`);
      assert.equal(init?.method, method);
      assert.equal(init?.credentials, "include");
      assert.equal(init?.signal, signal);
      if (method === "GET") assert.equal(init?.cache, "no-store");
      if (body === undefined) {
        assert.equal(init?.body, undefined);
      } else {
        assert.equal(
          new Headers(init?.headers).get("content-type"),
          "application/json"
        );
        assert.deepEqual(JSON.parse(String(init?.body)), body);
      }
      return response;
    },
  };
}

describe("account API client", () => {
  it("fetches the authenticated account profile", async () => {
    const options = mockRequest("/api/account", "GET", Response.json(USER));
    assert.deepEqual(await fetchAccountProfile(options), USER);
  });

  it("patches the profile and sends false preference values", async () => {
    const payload = {
      name: "Alex Studio",
      notify_job_finished: false,
      notify_product_updates: true,
    };
    const updated = { ...USER, ...payload };
    const options = mockRequest(
      "/api/account/profile",
      "PATCH",
      Response.json(updated),
      payload
    );
    assert.deepEqual(await updateAccountProfile(payload, options), updated);
  });

  it("changes the password and returns the count of other devices signed out", async () => {
    const payload = {
      current_password: "old-password",
      new_password: "new-password",
    };
    const result = { password_updated: true, revoked_other_sessions: 2 };
    const options = mockRequest(
      "/api/account/password",
      "POST",
      Response.json(result),
      payload
    );
    assert.deepEqual(await changeAccountPassword(payload, options), result);
  });

  it("returns the sessions array from the response", async () => {
    const options = mockRequest(
      "/api/account/sessions",
      "GET",
      Response.json({ sessions: [SESSION] })
    );
    assert.deepEqual(await fetchAccountSessions(options), [SESSION]);
  });

  it("encodes a session ID as a single path component when revoking it", async () => {
    const sessionId = "device/session ?#%";
    const result = {
      revoked: true,
      session_id: sessionId,
      revoked_current: false,
    };
    const options = mockRequest(
      "/api/account/sessions/device%2Fsession%20%3F%23%25",
      "DELETE",
      Response.json(result)
    );
    assert.deepEqual(await revokeAccountSession(sessionId, options), result);
  });

  it("signs out all devices", async () => {
    const result = { revoked_count: 2, logged_out: true };
    const options = mockRequest(
      "/api/account/sessions/revoke-all",
      "POST",
      Response.json(result)
    );
    assert.deepEqual(await revokeAllAccountSessions(options), result);
  });

  for (const status of [200, 202]) {
    it(`sends credentialed confirmation and accepts a ${status} deletion`, async () => {
      const result = { deleted: true, cleanup_pending: status === 202 };
      const options = mockRequest(
        "/api/account",
        "DELETE",
        Response.json(result, { status }),
        { confirmation: "DELETE" }
      );
      assert.deepEqual(await deleteAccount("DELETE", options), result);
    });
  }

  it("exposes the active-job conflict as a typed error", async () => {
    const options = mockRequest(
      "/api/account",
      "DELETE",
      Response.json({ detail: "account_has_active_jobs" }, { status: 409 }),
      { confirmation: "DELETE" }
    );
    await assert.rejects(deleteAccount("DELETE", options), (error) => {
      assert.ok(error instanceof AccountHasActiveJobsError);
      assert.equal(error.status, 409);
      assert.equal(error.detail, "account_has_active_jobs");
      return true;
    });
  });

  it("preserves ordinary errors and requires a committed deletion result", async () => {
    for (const [response, status, detail] of [
      [Response.json({ detail: "Conflict" }, { status: 409 }), 409, "Conflict"],
      [
        Response.json({ detail: "Authentication required." }, { status: 401 }),
        401,
        "Authentication required.",
      ],
      [
        Response.json({ deleted: false }),
        502,
        "Could not confirm account deletion.",
      ],
    ] as const) {
      const options = mockRequest("/api/account", "DELETE", response, {
        confirmation: "DELETE",
      });
      await assert.rejects(deleteAccount("DELETE", options), (error) => {
        assert.ok(error instanceof AuthApiError);
        assert.ok(!(error instanceof AccountHasActiveJobsError));
        assert.equal(error.status, status);
        assert.equal(error.detail, detail);
        return true;
      });
    }
  });

  it("propagates the backend password error and status", async () => {
    const payload = {
      current_password: "wrong-password",
      new_password: "new-password",
    };
    const detail = "Current password is incorrect.";
    const options = mockRequest(
      "/api/account/password",
      "POST",
      Response.json({ detail }, { status: 400 }),
      payload
    );
    await assert.rejects(changeAccountPassword(payload, options), (error) => {
      assert.ok(error instanceof AuthApiError);
      assert.equal(error.status, 400);
      assert.equal(error.message, detail);
      assert.equal(error.detail, detail);
      return true;
    });
  });

  it("reports a fallback error for a non-JSON response", async () => {
    const options = mockRequest(
      "/api/account/sessions",
      "GET",
      new Response("Bad Gateway", { status: 502 })
    );
    await assert.rejects(fetchAccountSessions(options), {
      name: "AuthApiError",
      status: 502,
      message: "Could not complete the account request.",
    });
  });
});

describe("session device descriptions", () => {
  it("identifies desktop and mobile browsers without showing raw agent data", () => {
    assert.equal(
      describeSessionDevice(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0 Safari/537.36 Edg/126.0"
      ),
      "Edge on Windows"
    );
    assert.equal(
      describeSessionDevice(
        "Mozilla/5.0 (Linux; Android 15) Chrome/126.0 Mobile Safari/537.36"
      ),
      "Chrome on Android"
    );
    assert.equal(
      describeSessionDevice(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Mobile Safari/604.1"
      ),
      "Safari on iOS"
    );
    assert.equal(
      describeSessionDevice("Mozilla/5.0 (X11; Linux x86_64) Firefox/127.0"),
      "Firefox on Linux"
    );
  });

  it("uses recognized device information or a fallback label", () => {
    assert.equal(
      describeSessionDevice("Mozilla/5.0 (iPad; CPU OS 18_0)"),
      "iPad"
    );
    assert.equal(describeSessionDevice("curl/8.0"), "Unknown device");
    assert.equal(describeSessionDevice(null), "Unknown device");
  });
});
