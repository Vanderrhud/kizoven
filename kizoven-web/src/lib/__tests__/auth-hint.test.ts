import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { hasAuthHintCookie } from "../auth-hint";

describe("auth-hint cookie parser", () => {
  it("returns true when kizoven_auth_hint is set to a truthy value", () => {
    assert.equal(hasAuthHintCookie("kizoven_auth_hint=1"), true);
    assert.equal(
      hasAuthHintCookie("theme=dark; kizoven_auth_hint=1; other=x"),
      true
    );
  });

  it("ignores HttpOnly session names and empty or falsy hint values", () => {
    assert.equal(hasAuthHintCookie(""), false);
    assert.equal(hasAuthHintCookie("kizoven_session=secret"), false);
    assert.equal(hasAuthHintCookie("kizoven_auth_hint="), false);
    assert.equal(hasAuthHintCookie("kizoven_auth_hint=0"), false);
    assert.equal(hasAuthHintCookie("kizoven_auth_hint=false"), false);
  });
});
