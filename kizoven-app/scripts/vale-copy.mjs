import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const MESSAGES_DIR = path.resolve(process.cwd(), "messages");
const VALE_CONFIG = path.resolve(process.cwd(), ".vale.ini");
const SKIP_KEYS = new Set(["id", "value", "num", "shortMark"]);

function resolveValeBinary() {
  const candidates = [
    "vale",
    path.join(os.homedir(), ".local", "bin", "vale"),
    "/usr/local/bin/vale",
  ];
  for (const candidate of candidates) {
    const res = spawnSync(candidate, ["--version"], { encoding: "utf8" });
    if (res.status === 0) return candidate;
  }
  return null;
}

function extractReadableText(raw) {
  return raw
    .replace(/\{[a-zA-Z0-9_]+,\s*(?:plural|select),\s*/g, " ")
    .replace(/(?:=\d+|zero|one|two|few|many|other)\s*\{/g, " ")
    .replace(/\{[a-zA-Z0-9_]+\}/g, " ")
    .replace(/[{}#]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function collectLeafStrings(node, prefix, out) {
  if (typeof node === "string") {
    out.push({ keyPath: prefix, text: node });
    return;
  }
  if (Array.isArray(node)) {
    node.forEach((item, index) => {
      collectLeafStrings(item, `${prefix}[${index}]`, out);
    });
    return;
  }
  if (node && typeof node === "object") {
    for (const [key, value] of Object.entries(node)) {
      if (SKIP_KEYS.has(key)) continue;
      const nextPrefix = prefix ? `${prefix}.${key}` : key;
      collectLeafStrings(value, nextPrefix, out);
    }
  }
}

const valeBin = resolveValeBinary();
if (!valeBin) {
  console.error(
    "Vale CLI not found on PATH or ~/.local/bin/vale. Install Vale to run prose:check."
  );
  process.exit(1);
}

if (!fs.existsSync(MESSAGES_DIR)) {
  console.error(`Missing messages directory: ${MESSAGES_DIR}`);
  process.exit(1);
}

const englishFiles = fs
  .readdirSync(MESSAGES_DIR)
  .filter((file) => /^en(?:[-_].+)?\.json$/i.test(file))
  .sort();

const lineMap = [];
const lines = [];

for (const file of englishFiles) {
  const parsed = JSON.parse(
    fs.readFileSync(path.join(MESSAGES_DIR, file), "utf8")
  );
  const entries = [];
  collectLeafStrings(parsed, "", entries);
  for (const { keyPath, text } of entries) {
    const readable = extractReadableText(text);
    if (!readable) continue;
    lineMap.push({ file, keyPath, readable });
    lines.push(readable);
  }
}

const result = spawnSync(
  valeBin,
  ["--config", VALE_CONFIG, "--output=JSON", "--ext=.txt"],
  {
    input: lines.join("\n") + "\n",
    encoding: "utf8",
  }
);

if (result.error) {
  console.error(`Failed to execute Vale: ${result.error.message}`);
  process.exit(1);
}

let report = {};
if (result.stdout && result.stdout.trim()) {
  try {
    report = JSON.parse(result.stdout);
  } catch {
    console.error("Unexpected Vale output:\n", result.stdout);
    process.exit(1);
  }
}

const errors = [];
const warnings = [];

for (const alerts of Object.values(report)) {
  if (!Array.isArray(alerts)) continue;
  for (const alert of alerts) {
    const entry = lineMap[(alert.Line || 1) - 1];
    const location = entry
      ? `${entry.file} -> ${entry.keyPath}`
      : `line ${alert.Line}`;
    const item = `${location} [${alert.Check}] ${alert.Message}`;
    if (alert.Severity === "error") {
      errors.push(item);
    } else {
      warnings.push(item);
    }
  }
}

if (warnings.length > 0) {
  console.warn(
    "Vale prose warnings:\n" + warnings.map((w) => `  - ${w}`).join("\n")
  );
}

if (errors.length > 0) {
  console.error(
    "Vale prose check failed:\n" + errors.map((e) => `  - ${e}`).join("\n")
  );
  process.exit(1);
}

console.log(
  `prose:check passed — ${lines.length} English string(s) checked with Vale, 0 error(s), ${warnings.length} warning(s).`
);
