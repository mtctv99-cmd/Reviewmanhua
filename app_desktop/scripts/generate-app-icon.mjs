import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";
import toIco from "to-ico";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopRoot = path.join(__dirname, "..");
const svgPath = path.join(desktopRoot, "build", "icon.svg");
const outPng = path.join(desktopRoot, "build", "icon.png");
const outIco = path.join(desktopRoot, "build", "icon.ico");
const publicDir = path.join(desktopRoot, "public");
const publicPng = path.join(publicDir, "icon.png");

async function main() {
  fs.mkdirSync(path.dirname(outPng), { recursive: true });
  const source = fs.existsSync(svgPath) ? fs.readFileSync(svgPath) : fs.readFileSync(publicPng);
  const png1024 = await sharp(source).resize(1024, 1024).png().toBuffer();
  fs.writeFileSync(outPng, png1024);

  const sizes = [16, 24, 32, 48, 64, 128, 256];
  const pngBuffers = await Promise.all(
    sizes.map((s) => sharp(source).resize(s, s).png().toBuffer()),
  );
  fs.writeFileSync(outIco, await toIco(pngBuffers));

  fs.mkdirSync(publicDir, { recursive: true });
  fs.copyFileSync(outPng, publicPng);
  console.log("generate-app-icon: wrote build/icon.png, build/icon.ico, public/icon.png");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
