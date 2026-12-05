import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, writeFile, copyFile, chmod, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
const version = '2.0.32';
const platforms = {
  'win32-x64': ['windows-x64-baseline', '8vim3HxOdy5VaL686BvwozryJCaiet5PiMIC/Ir9rP6h9m+qtd9KBV/2Hd2yuXvpq8ykNlFgHziAqwfsbkyrQg=='],
  'darwin-x64': ['darwin-x64', 'sDtaUjCuG9Bcu2SEIRM0RMVheyZC0IWIyz+esmTAf6b7FZ4+ARI/Ze09VWHDuwns5Pi5eW47Njkw3xlHOimE5Q=='],
};
const entry = platforms[`${process.platform}-${process.arch}`];
if (!entry) throw new Error(`Unsupported OpenCode platform: ${process.platform}-${process.arch}`);
const [platform, integrity] = entry;
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const temp = await mkdtemp(join(tmpdir(), 'mk-opencode-'));
try {
  const response = await fetch(`https://registry.npmjs.org/@opencode/cli-${platform}/-/cli-${platform}-${version}.tgz`, { signal: AbortSignal.timeout(180000) });
  if (!response.ok) throw new Error(`OpenCode download: HTTP ${response.status}`);
  const archive = Buffer.from(await response.arrayBuffer());
  if (createHash('sha512').update(archive).digest('base64') !== integrity) throw new Error('OpenCode archive integrity mismatch');
  await writeFile(join(temp, 'runtime.tgz'), archive);
  const name = process.platform === 'win32' ? 'opencode.exe' : 'opencode';
  execFileSync('tar', ['-xf', join(temp, 'runtime.tgz'), '-C', temp, `package/bin/${name}`]);
  const binary = join(temp, 'package', 'bin', name);
  await chmod(binary, 0o755);
  const reported = execFileSync(binary, ['--version'], { encoding: 'utf8', timeout: 30000 }).trim();
  if (reported !== `opencode v${version}`) throw new Error(`Unexpected OpenCode version: ${reported}`);
  const destination = join(root, 'src-tauri', 'bin');
  await mkdir(destination, { recursive: true });
  await copyFile(binary, join(destination, name));
  await chmod(join(destination, name), 0o755);
  await copyFile(join(root, 'tools', 'opencode-LICENSE.txt'), join(destination, 'opencode-LICENSE.txt'));
  console.log(`Prepared ${reported} (${platform})`);
} finally {
  await rm(temp, { recursive: true, force: true });
}
