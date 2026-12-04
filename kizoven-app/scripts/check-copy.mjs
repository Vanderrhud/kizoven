import fs from "node:fs";
import path from "node:path";

const MESSAGES_DIR = path.resolve(process.cwd(), "messages");
const SKIP_KEYS = new Set(["id", "value", "num", "shortMark"]);

/**
 * Forbidden internal jargon or unprofessional UX phrases mapped to clear,
 * user-friendly replacements.
 */
const RULES = [
  {
    pattern: /\b(?:re-?render(?:ing|ed|s)?|render(?:ing|ed|s)?)\b/gi,
    label: "render/rerender",
    suggestion: 'Use "create clip", "update clip", or "save clip".',
  },
  {
    pattern: /\bre-?fram(?:e|es|ed|ing)\b/gi,
    label: "reframe/reframing",
    suggestion: 'Use "framing" or "focus speaker".',
  },
  {
    pattern: /\bsegments?\b/gi,
    label: "segment(s)",
    suggestion: 'Use "moment" or "clip".',
  },
  {
    pattern: /\bpipelines?\b/gi,
    label: "pipeline",
    suggestion: 'Use "processing" or "workflow".',
  },
  {
    pattern: /\bsandbox(?:es)?\b/gi,
    label: "sandbox",
    suggestion: "Never expose compute infrastructure names in UI copy.",
  },
  {
    pattern: /\bworkers?\b/gi,
    label: "worker",
    suggestion: "Never expose internal background worker terms to users.",
  },
  {
    pattern: /\b(?:backend|frontend)\b/gi,
    label: "backend/frontend",
    suggestion: "Avoid internal architecture terminology in user copy.",
  },
  {
    pattern: /\b(?:payloads?|webhooks?|endpoints?)\b/gi,
    label: "payload/webhook/endpoint",
    suggestion: "Describe the user action instead of API internals.",
  },
  {
    pattern: /\b(?:database|postgres(?:ql)?|sqlite)\b/gi,
    label: "database/postgres/sqlite",
    suggestion: "Never expose storage implementation names.",
  },
  {
    pattern: /\b(?:ffmpeg|ffprobe|yt-dlp|openapi|json)\b/gi,
    label: "ffmpeg/ffprobe/yt-dlp/openapi/json",
    suggestion: "Avoid internal library or protocol names in UI copy.",
  },
  {
    pattern: /\b(?:http\s*[45]\d{2}|stack\s*trace)\b/gi,
    label: "HTTP error code / stack trace",
    suggestion: "Explain what happened and what the user can do next.",
  },
  {
    pattern: /\b(?:null|undefined|NaN)\b/g,
    label: "null/undefined/NaN",
    suggestion: "Never show raw code primitives in UI copy.",
  },
  {
    pattern: /\bPoles\b/g,
    label: "Poles",
    suggestion: 'Use English active verbs such as "Edit clip" or "Fine-tune".',
  },
  {
    pattern: /\b(?:oops|whoops|click\s+here)\b/gi,
    label: "oops/whoops/click here",
    suggestion: "Use calm, specific, action-oriented wording.",
  },
  {
    pattern: /!{2,}/g,
    label: "repeated exclamation marks",
    suggestion: "Keep UI feedback calm and concise.",
  },
];

/**
 * Strip ICU syntax wrappers while keeping readable plural branch text intact.
 */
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

if (!fs.existsSync(MESSAGES_DIR)) {
  console.error(`Missing messages directory: ${MESSAGES_DIR}`);
  process.exit(1);
}

const files = fs
  .readdirSync(MESSAGES_DIR)
  .filter((file) => file.endsWith(".json"))
  .sort();

let totalStrings = 0;
const violations = [];

for (const file of files) {
  const fullPath = path.join(MESSAGES_DIR, file);
  const parsed = JSON.parse(fs.readFileSync(fullPath, "utf8"));
  const entries = [];
  collectLeafStrings(parsed, "", entries);
  totalStrings += entries.length;

  for (const { keyPath, text } of entries) {
    const readable = extractReadableText(text);
    for (const rule of RULES) {
      rule.pattern.lastIndex = 0;
      const match = rule.pattern.exec(readable);
      if (match) {
        violations.push({
          file,
          keyPath,
          matched: match[0],
          rule: rule.label,
          suggestion: rule.suggestion,
        });
      }
    }
  }
}

if (violations.length > 0) {
  console.error("Copy anti-jargon guardrail failed:\n");
  for (const v of violations) {
    console.error(
      `  - ${v.file} -> ${v.keyPath}: found "${v.matched}" (${v.rule}). ${v.suggestion}`
    );
  }
  process.exit(1);
}

console.log(
  `copy:check passed — ${totalStrings} string(s) across ${files.length} locale file(s), 0 jargon violations.`
);
