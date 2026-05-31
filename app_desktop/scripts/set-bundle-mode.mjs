import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const packagePath = path.join(root, "package.json");

const VOICE_REF_RESOURCE = {
  from: "voice-refs-bundle",
  to: "voice-refs",
  filter: ["**/*"],
};

const mode = (process.argv[2] || "").trim().toLowerCase();
if (!["full", "lite"].includes(mode)) {
  console.error("Usage: node scripts/set-bundle-mode.mjs <full|lite>");
  process.exit(1);
}

const pkg = JSON.parse(fs.readFileSync(packagePath, "utf8"));
const resources = pkg.build.extraResources ?? [];
const filtered = resources.filter(
  (r) => r.from !== "voice-refs-bundle" && r.from !== "f5-vivoice-bundle",
);

if (mode === "full") {
  filtered.push(VOICE_REF_RESOURCE);
}
pkg.build.extraResources = filtered;
fs.writeFileSync(packagePath, `${JSON.stringify(pkg, null, 2)}\n`, "utf8");
console.log(`bundle_mode_set ${mode}`);
