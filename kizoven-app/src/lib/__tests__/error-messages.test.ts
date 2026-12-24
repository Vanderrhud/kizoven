import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import {
  KNOWN_ERROR_CODE_KEYS,
  resolveErrorMessageKey,
  translateErrorCode,
} from "../error-messages";

const messagesDir = path.resolve(process.cwd(), "messages");
const enMessages = JSON.parse(
  fs.readFileSync(path.join(messagesDir, "en.json"), "utf8")
) as { errors: Record<string, string> };
const idMessages = JSON.parse(
  fs.readFileSync(path.join(messagesDir, "id.json"), "utf8")
) as { errors: Record<string, string> };

describe("error-messages localization", () => {
  it("maps known backend error codes and falls back safely", () => {
    assert.equal(
      resolveErrorMessageKey("insufficient_credits"),
      "insufficient_credits"
    );
    assert.equal(
      resolveErrorMessageKey(" REVISION_CONFLICT "),
      "revision_conflict"
    );
    assert.equal(resolveErrorMessageKey("unknown_future_code"), "generic");
    assert.equal(resolveErrorMessageKey(null), "generic");
    assert.equal(resolveErrorMessageKey(undefined), "generic");
  });

  it("includes localized EN and ID messages for every known error code", () => {
    for (const code of Object.keys(KNOWN_ERROR_CODE_KEYS)) {
      assert.ok(enMessages.errors[code]?.length > 0, `EN missing ${code}`);
      assert.ok(idMessages.errors[code]?.length > 0, `ID missing ${code}`);
      assert.notEqual(
        enMessages.errors[code],
        idMessages.errors[code],
        `Expected distinct EN/ID copy for ${code}`
      );
    }
  });

  it("resolves active locale text via translator callback", () => {
    const enText = translateErrorCode(
      "insufficient_credits",
      (k) => enMessages.errors[k] ?? ""
    );
    const idText = translateErrorCode(
      "insufficient_credits",
      (k) => idMessages.errors[k] ?? ""
    );
    assert.match(enText, /credits/i);
    assert.match(idText, /saldo kredit/i);
  });
});
