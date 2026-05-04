import fs from "node:fs";
import path from "node:path";

const desktopRoot = path.resolve(process.cwd());
const repoRoot = path.resolve(desktopRoot, "..");
const source = path.join(repoRoot, "settings.json");
const targetDir = path.join(desktopRoot, "portable-settings");
const target = path.join(targetDir, "settings.json");

fs.mkdirSync(targetDir, { recursive: true });

if (fs.existsSync(source)) {
  fs.copyFileSync(source, target);
  console.log(`[prepare-portable-settings] copied ${source}`);
} else {
  fs.writeFileSync(target, "{}\n", "utf8");
  console.warn("[prepare-portable-settings] settings.json not found; wrote empty settings");
}
