import fs from "node:fs";
import path from "node:path";

const START_MARKER = "/* @kizoven-tokens:start */";
const END_MARKER = "/* @kizoven-tokens:end */";

function extractTokenBlock(filePath) {
  const raw = fs.readFileSync(filePath, "utf8");
  const start = raw.indexOf(START_MARKER);
  const end = raw.indexOf(END_MARKER);
  if (start === -1 || end === -1 || end <= start) {
    throw new Error(`Missing KZ-02 token markers in ${filePath}`);
  }
  return raw.slice(start, end + END_MARKER.length).trim();
}

const repoRoot = path.resolve(process.cwd(), "..");
const appCss = path.join(repoRoot, "kizoven-app/src/app/globals.css");
const webCss = path.join(repoRoot, "kizoven-web/src/app/globals.css");

const appBlock = extractTokenBlock(appCss);
const webBlock = extractTokenBlock(webCss);

if (appBlock !== webBlock) {
  console.error(
    "css:parity failed — shared KZ-02 token block differs between kizoven-app and kizoven-web."
  );
  process.exit(1);
}

console.log(
  "css:parity passed — kizoven-app and kizoven-web share identical KZ-02 tokens."
);
