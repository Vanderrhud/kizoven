import fs from "node:fs";
import path from "node:path";

const SRC_DIR = path.resolve(process.cwd(), "src");

const FORBIDDEN_PATTERNS = [
  { name: "studio-surface", regex: /\bstudio-surface\b/g },
  { name: "studio-stage", regex: /\bstudio-stage\b/g },
  { name: "luminous-divider", regex: /\bluminous-divider\b/g },
  { name: "cta-pill", regex: /\bcta-pill\b/g },
  { name: "legacy-azure-hex", regex: /#3b82f6/gi },
  { name: "legacy-font-poppins", regex: /\bPoppins\b|--font-poppins/g },
  { name: "legacy-font-syne", regex: /\bSyne\b|--font-syne/g },
  {
    name: "legacy-font-jetbrains",
    regex: /\bJetBrains_Mono\b|--font-jetbrains-mono/g,
  },
  {
    name: "legacy-slop-components",
    regex:
      /\b(?:MagicCard|BorderBeam|BorderTrail|ShimmerButton|ShineBorder|AnimatedShinyText|TextShimmer)\b/g,
  },
];

function walk(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === ".next") continue;
      walk(full, out);
    } else if (/\.(?:ts|tsx|css|svg|mjs|js)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

const violations = [];
for (const file of walk(SRC_DIR)) {
  const content = fs.readFileSync(file, "utf8");
  const lines = content.split("\n");
  lines.forEach((line, idx) => {
    for (const rule of FORBIDDEN_PATTERNS) {
      rule.regex.lastIndex = 0;
      if (rule.regex.test(line)) {
        violations.push(
          `${path.relative(process.cwd(), file)}:${idx + 1} [${rule.name}] ${line.trim()}`
        );
      }
    }
  });
}

if (violations.length > 0) {
  console.error("Legacy UI ban guard failed:\n" + violations.join("\n"));
  process.exit(1);
}

console.log(
  `legacy:check passed — 0 legacy visual patterns in ${path.basename(process.cwd())}/src.`
);
