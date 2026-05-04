import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const packagePath = path.join(root, "package.json");
const lockPath = path.join(root, "package-lock.json");

function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function writeJson(filePath, value) {
  fs.writeFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

function nextPatchVersion(raw) {
  const match = /^(\d+)\.(\d+)\.(\d+)(.*)$/.exec(String(raw || "").trim());
  if (!match) {
    throw new Error(`Unsupported package version: ${raw}`);
  }
  const [, major, minor, patch, suffix] = match;
  if (suffix) {
    throw new Error(`Build auto-bump only supports plain semver versions: ${raw}`);
  }
  return `${major}.${minor}.${Number(patch) + 1}`;
}

const pkg = readJson(packagePath);
const nextVersion = nextPatchVersion(pkg.version);
pkg.version = nextVersion;
writeJson(packagePath, pkg);

if (fs.existsSync(lockPath)) {
  const lock = readJson(lockPath);
  lock.version = nextVersion;
  if (lock.packages?.[""]) {
    lock.packages[""].version = nextVersion;
  }
  writeJson(lockPath, lock);
}

console.log(`build_version_bumped ${nextVersion}`);
