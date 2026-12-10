import assert from "node:assert/strict";
import { describe, it, type TestContext } from "node:test";
import {
  getSavedUpscaledAssetsServerSnapshot,
  loadSavedUpscaledAssets,
  removeUpscaledAsset,
  saveUpscaledAsset,
  type SavedUpscaledAsset,
} from "../upscaler-store";

const asset: SavedUpscaledAsset = {
  id: "shared-id",
  name: "first.png",
  originalDataUrl: "data:image/png;base64,YQ==",
  enhancedDataUrl: "data:image/png;base64,Yg==",
  originalWidth: 1,
  originalHeight: 1,
  outputWidth: 2,
  outputHeight: 2,
  scale: 2,
  preset: "balanced",
  format: "png",
  fileSizeBytes: 1,
  createdAt: "2026-12-10T00:00:00Z",
};

function mockWindow(t: TestContext) {
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const data = new Map<string, string>();
  const getItem = t.mock.fn((key: string) => data.get(key) ?? null);
  const setItem = t.mock.fn((key: string, value: string) => {
    data.set(key, value);
  });
  const browser = Object.assign(new EventTarget(), {
    localStorage: { getItem, setItem },
  });
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: browser,
  });
  t.after(() => {
    if (previousWindow) {
      Object.defineProperty(globalThis, "window", previousWindow);
    } else {
      Reflect.deleteProperty(globalThis, "window");
    }
  });
  return { data, getItem, setItem };
}

describe("saved upscaled assets", () => {
  it("isolates storage and keeps a stable snapshot for each account", (t) => {
    const { data } = mockWindow(t);
    const otherAsset = { ...asset, name: "second.png" };
    assert.deepEqual(saveUpscaledAsset(asset, "alice"), [asset]);
    const aliceSnapshot = loadSavedUpscaledAssets("alice");
    assert.deepEqual(aliceSnapshot, [asset]);

    assert.deepEqual(loadSavedUpscaledAssets("bob"), []);
    assert.deepEqual(saveUpscaledAsset(otherAsset, "bob"), [otherAsset]);
    assert.deepEqual(loadSavedUpscaledAssets("bob"), [otherAsset]);
    assert.strictEqual(loadSavedUpscaledAssets("alice"), aliceSnapshot);
    assert.equal(
      data.get("kizoven.upscaler.assets.v2:alice"),
      JSON.stringify([asset])
    );
    assert.equal(
      data.get("kizoven.upscaler.assets.v2:bob"),
      JSON.stringify([otherAsset])
    );

    assert.deepEqual(removeUpscaledAsset(asset.id, "bob"), []);
    assert.deepEqual(loadSavedUpscaledAssets("bob"), []);
    assert.strictEqual(loadSavedUpscaledAssets("alice"), aliceSnapshot);
  });

  it("skips storage with no user and ignores legacy global assets", (t) => {
    const { data, getItem, setItem } = mockWindow(t);
    const legacyKey = "kizoven.upscaler.assets.v1";
    const legacyData = JSON.stringify([asset]);
    data.set(legacyKey, legacyData);

    for (const userId of [null, undefined, ""]) {
      assert.strictEqual(
        loadSavedUpscaledAssets(userId),
        getSavedUpscaledAssetsServerSnapshot()
      );
      assert.deepEqual(saveUpscaledAsset(asset, userId), []);
      assert.deepEqual(removeUpscaledAsset(asset.id, userId), []);
    }
    assert.equal(getItem.mock.callCount(), 0);
    assert.equal(setItem.mock.callCount(), 0);
    assert.deepEqual(loadSavedUpscaledAssets("new-user"), []);
    assert.equal(getItem.mock.callCount(), 1);
    assert.deepEqual(getItem.mock.calls[0].arguments, [
      "kizoven.upscaler.assets.v2:new-user",
    ]);
    assert.equal(data.get(legacyKey), legacyData);
  });

  it("returns an empty snapshot after stored data becomes invalid", (t) => {
    const { data } = mockWindow(t);
    const key = "kizoven.upscaler.assets.v2:corrupt";
    saveUpscaledAsset(asset, "corrupt");
    assert.deepEqual(loadSavedUpscaledAssets("corrupt"), [asset]);

    for (const corrupted of ["{", "{}", "null"]) {
      data.set(key, corrupted);
      assert.strictEqual(
        loadSavedUpscaledAssets("corrupt"),
        getSavedUpscaledAssetsServerSnapshot()
      );
      assert.deepEqual(loadSavedUpscaledAssets("corrupt"), []);
    }

    data.set(key, JSON.stringify([asset, null, { id: "incomplete" }]));
    assert.deepEqual(loadSavedUpscaledAssets("corrupt"), [asset]);
  });
});
