import fs from "node:fs";
import path from "node:path";

const MESSAGES_DIR = path.resolve(process.cwd(), "messages");

function flattenKeys(node, prefix = "", out = new Set()) {
  if (node && typeof node === "object" && !Array.isArray(node)) {
    for (const [k, v] of Object.entries(node)) {
      const next = prefix ? `${prefix}.${k}` : k;
      if (v && typeof v === "object" && !Array.isArray(v)) {
        flattenKeys(v, next, out);
      } else {
        out.add(next);
      }
    }
  }
  return out;
}

const files = fs
  .readdirSync(MESSAGES_DIR)
  .filter((f) => f.endsWith(".json"))
  .sort();

if (!files.includes("en.json") || !files.includes("id.json")) {
  console.error("i18n:parity failed — both messages/en.json and messages/id.json must exist.");
  process.exit(1);
}

const baseKeys = flattenKeys(
  JSON.parse(fs.readFileSync(path.join(MESSAGES_DIR, "en.json"), "utf8"))
);

const errors = [];
for (const file of files) {
  if (file === "en.json") continue;
  const targetKeys = flattenKeys(
    JSON.parse(fs.readFileSync(path.join(MESSAGES_DIR, file), "utf8"))
  );
  for (const key of baseKeys) {
    if (!targetKeys.has(key)) errors.push(`${file} missing key: ${key}`);
  }
  for (const key of targetKeys) {
    if (!baseKeys.has(key)) errors.push(`${file} extra key: ${key}`);
  }
}

if (errors.length > 0) {
  console.error("i18n:parity failed:\n" + errors.map((e) => `  - ${e}`).join("\n"));
  process.exit(1);
}

console.log(
  `i18n:parity passed — ${baseKeys.size} keys matched across ${files.join(", ")}.`
);
