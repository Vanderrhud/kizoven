import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { sanitizeNextPath } from "../auth-handoff";

describe("sanitizeNextPath", () => {
  it("preserves internal paths, query strings, and fragments", () => {
    const next = "/clipper?url=https://youtu.be/demo#preview";
    const encodedNext = "/assets?src=%2Fjobs%2Fposter.jpg";
    assert.equal(sanitizeNextPath(`  ${next}  `), next);
    assert.equal(sanitizeNextPath(encodedNext), encodedNext);
  });

  it("rejects missing, relative, and external targets", () => {
    for (const target of [
      null,
      undefined,
      " ",
      "clipper",
      "https://example.com",
      "//example.com",
      "/\\example.com",
      "/https://example.com",
      "/a\\b",
    ]) {
      assert.equal(sanitizeNextPath(target), "/", JSON.stringify(target));
    }
  });

  it("rejects ASCII control characters before trimming or parsing", () => {
    const controls = [...Array.from({ length: 32 }, (_, code) => code), 127];
    for (const code of controls) {
      const control = String.fromCharCode(code);
      for (const target of [
        `${control}/clipper`,
        `/clipper${control}`,
        `/${control}/example.com`,
        `/clipper?url=a${control}b`,
        `/clipper#${control}preview`,
      ]) {
        assert.equal(sanitizeNextPath(target), "/", JSON.stringify(target));
      }
    }
  });
});
