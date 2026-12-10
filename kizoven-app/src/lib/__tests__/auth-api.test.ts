import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  AuthApiError,
  buildGoogleOAuthStartUrl,
  fetchAuthMe,
  fetchAuthProviders,
  loginWithEmail,
  logoutSession,
  signupWithEmail,
  type AuthUser,
} from "../auth-api";
import {
  buildAuthRoute,
  hasClipperUrlHandoff,
  sanitizeNextPath,
} from "../auth-handoff";
import { isApiRequestUrl } from "../clipper-api";
import {
  buildWorkspaceSessionSummary,
  deriveUserInitials,
} from "../workspace-adapter";

const SAMPLE_USER: AuthUser = {
  user_id: "usr_01",
  email: "alex@studio.com",
  name: "Alex Rivera",
  avatar_url: null,
  auth_providers: ["email"],
  notify_job_finished: true,
  notify_product_updates: false,
  has_password: true,
};

describe("auth-handoff helpers", () => {
  it("sanitizes unsafe redirect paths back to root", () => {
    assert.equal(sanitizeNextPath(null), "/");
    assert.equal(sanitizeNextPath(""), "/");
    assert.equal(sanitizeNextPath("https://evil.com/clipper"), "/");
    assert.equal(sanitizeNextPath("//evil.com/clipper"), "/");
    assert.equal(sanitizeNextPath("/\\evil.com"), "/");
    assert.equal(
      sanitizeNextPath("/clipper?url=https%3A%2F%2Fyoutube.com"),
      "/clipper?url=https%3A%2F%2Fyoutube.com"
    );
  });

  it("detects clipper URL handoffs and builds auth routes", () => {
    assert.equal(
      hasClipperUrlHandoff("/clipper?url=https%3A%2F%2Fyoutu.be%2Fabc"),
      true
    );
    assert.equal(hasClipperUrlHandoff("/assets"), false);
    assert.equal(
      buildAuthRoute("/login", { next: "/clipper?url=abc", empty: "  " }),
      "/login?next=%2Fclipper%3Furl%3Dabc"
    );
  });
});

describe("workspace-adapter helpers", () => {
  it("derives initials and maps AuthUser into WorkspaceSessionSummary", () => {
    assert.equal(deriveUserInitials("Alex Rivera"), "AR");
    assert.equal(deriveUserInitials("Kizoven"), "KI");
    assert.equal(deriveUserInitials("", "creator@kizoven.com"), "CR");

    const summary = buildWorkspaceSessionSummary(SAMPLE_USER, {
      id: "job_1",
      title: "Launch Clip",
      progressPct: 40,
    });
    assert.equal(summary.userId, "usr_01");
    assert.equal(summary.userName, "Alex Rivera");
    assert.equal(summary.userEmail, "alex@studio.com");
    assert.equal(summary.userInitials, "AR");
    assert.deepEqual(summary.authProviders, ["email"]);
    assert.equal(summary.notifyJobFinished, true);
    assert.equal(summary.notifyProductUpdates, false);
    assert.equal(summary.hasPassword, true);
    assert.deepEqual(summary.activeJob, {
      id: "job_1",
      title: "Launch Clip",
      progressPct: 40,
    });
  });
});

describe("auth-api client", () => {
  it("fetches /api/auth/me with credentials: include and handles 200/401/500", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const okFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return new Response(JSON.stringify(SAMPLE_USER), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    const user = await fetchAuthMe({
      fetchImpl: okFetch,
      apiBaseUrl: "http://127.0.0.1:8000",
    });
    assert.deepEqual(user, SAMPLE_USER);
    assert.equal(calls[0]?.url, "http://127.0.0.1:8000/api/auth/me");
    assert.equal(calls[0]?.init?.credentials, "include");

    const unauthFetch = (async () =>
      new Response(JSON.stringify({ detail: "Authentication required." }), {
        status: 401,
      })) as typeof fetch;
    assert.equal(
      await fetchAuthMe({
        fetchImpl: unauthFetch,
        apiBaseUrl: "http://127.0.0.1:8000",
      }),
      null
    );

    const failFetch = (async () =>
      new Response(JSON.stringify({ detail: "Server unavailable" }), {
        status: 503,
      })) as typeof fetch;
    await assert.rejects(
      () =>
        fetchAuthMe({
          fetchImpl: failFetch,
          apiBaseUrl: "http://127.0.0.1:8000",
        }),
      (err: unknown) =>
        err instanceof AuthApiError &&
        err.status === 503 &&
        err.detail === "Server unavailable"
    );
  });

  it("handles providers, signup, login, and logout with credentials", async () => {
    const providersFetch = (async () =>
      new Response(JSON.stringify({ email_password: true, google: false }), {
        status: 200,
      })) as typeof fetch;
    const providers = await fetchAuthProviders({
      fetchImpl: providersFetch,
      apiBaseUrl: "http://127.0.0.1:8000",
    });
    assert.deepEqual(providers, { email_password: true, google: false });

    const duplicateSignupFetch = (async () =>
      new Response(
        JSON.stringify({
          detail: "An account with this email already exists.",
        }),
        { status: 409 }
      )) as typeof fetch;
    await assert.rejects(
      () =>
        signupWithEmail(
          {
            name: "Alex Rivera",
            email: "alex@studio.com",
            password: "password123",
          },
          {
            fetchImpl: duplicateSignupFetch,
            apiBaseUrl: "http://127.0.0.1:8000",
          }
        ),
      (err: unknown) =>
        err instanceof AuthApiError &&
        err.status === 409 &&
        err.detail === "An account with this email already exists."
    );

    const loginCalls: Array<{ url: string; init?: RequestInit }> = [];
    const loginFetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit
    ) => {
      loginCalls.push({ url: String(input), init });
      return new Response(JSON.stringify(SAMPLE_USER), { status: 200 });
    }) as typeof fetch;
    const loggedIn = await loginWithEmail(
      { email: "alex@studio.com", password: "password123" },
      { fetchImpl: loginFetch, apiBaseUrl: "http://127.0.0.1:8000" }
    );
    assert.deepEqual(loggedIn, SAMPLE_USER);
    assert.equal(loginCalls[0]?.url, "http://127.0.0.1:8000/api/auth/login");
    assert.equal(loginCalls[0]?.init?.credentials, "include");
    assert.equal(loginCalls[0]?.init?.method, "POST");

    const logoutCalls: Array<{ url: string; init?: RequestInit }> = [];
    const logoutFetch = (async (
      input: RequestInfo | URL,
      init?: RequestInit
    ) => {
      logoutCalls.push({ url: String(input), init });
      return new Response(JSON.stringify({ logged_out: true }), {
        status: 200,
      });
    }) as typeof fetch;
    await logoutSession({
      fetchImpl: logoutFetch,
      apiBaseUrl: "http://127.0.0.1:8000",
    });
    assert.equal(logoutCalls[0]?.url, "http://127.0.0.1:8000/api/auth/logout");
    assert.equal(logoutCalls[0]?.init?.credentials, "include");
    assert.equal(logoutCalls[0]?.init?.method, "POST");
  });

  it("builds safe Google OAuth start URLs", () => {
    assert.equal(
      buildGoogleOAuthStartUrl("/", "http://127.0.0.1:8000"),
      "http://127.0.0.1:8000/api/auth/google/start"
    );
    assert.equal(
      buildGoogleOAuthStartUrl("https://evil.com", "http://127.0.0.1:8000"),
      "http://127.0.0.1:8000/api/auth/google/start"
    );
    assert.equal(
      buildGoogleOAuthStartUrl("/clipper?url=abc", "http://127.0.0.1:8000"),
      "http://127.0.0.1:8000/api/auth/google/start?next=%2Fclipper%3Furl%3Dabc"
    );
  });

  it("distinguishes API upload URLs from external presigned R2 URLs", () => {
    assert.equal(
      isApiRequestUrl("/api/jobs/job_1/upload-local", "http://127.0.0.1:8000"),
      true
    );
    assert.equal(
      isApiRequestUrl(
        "http://127.0.0.1:8000/api/jobs/job_1/upload-local?filename=a.mp4",
        "http://127.0.0.1:8000"
      ),
      true
    );
    assert.equal(
      isApiRequestUrl(
        "https://account.r2.cloudflarestorage.com/bucket/uploads/job_1/a.mp4?X-Amz-Signature=abc",
        "http://127.0.0.1:8000"
      ),
      false
    );
  });
});
