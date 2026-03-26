import { spawn } from "node:child_process";
import http from "node:http";
import net from "node:net";
import process from "node:process";

const nodeCommand = process.execPath;
const npmCliPath = process.env.npm_execpath;
const host = "127.0.0.1";
const preferredPort = 5173;

function spawnNpm(args, extraEnv = {}) {
  if (!npmCliPath) {
    throw new Error("missing_npm_execpath");
  }

  return spawn(nodeCommand, [npmCliPath, ...args], {
    cwd: process.cwd(),
    stdio: "inherit",
    env: {
      ...process.env,
      ...extraEnv,
    },
  });
}

function waitForServer(url, timeoutMs = 60000) {
  const startedAt = Date.now();

  return new Promise((resolve, reject) => {
    const attempt = () => {
      const request = http.get(url, (response) => {
        response.resume();
        resolve();
      });

      request.on("error", () => {
        if (Date.now() - startedAt > timeoutMs) {
          reject(new Error(`renderer_timeout:${url}`));
          return;
        }
        setTimeout(attempt, 800);
      });
    };

    attempt();
  });
}

function findFreePort(startPort) {
  return new Promise((resolve, reject) => {
    const tryPort = (port) => {
      const server = net.createServer();
      server.unref();
      server.on("error", () => {
        tryPort(port + 1);
      });
      server.listen(port, host, () => {
        const address = server.address();
        server.close(() => {
          if (typeof address === "object" && address?.port) {
            resolve(address.port);
            return;
          }
          reject(new Error("port_resolution_failed"));
        });
      });
    };

    tryPort(startPort);
  });
}

const rendererPort = await findFreePort(preferredPort);
const rendererUrl = `http://${host}:${rendererPort}`;

console.log("desktop_dev_renderer_url", rendererUrl);

const renderer = spawnNpm([
  "run",
  "renderer:dev",
  "--",
  "--port",
  String(rendererPort),
  "--strictPort",
]);
let electron = null;

function terminate(child) {
  if (child && !child.killed) {
    child.kill();
  }
}

function shutdown(code = 0) {
  terminate(electron);
  terminate(renderer);
  process.exit(code);
}

renderer.on("exit", (code) => {
  if (!electron) {
    process.exit(code ?? 1);
    return;
  }
  shutdown(code ?? 0);
});

process.on("SIGINT", () => shutdown(0));
process.on("SIGTERM", () => shutdown(0));

try {
  await waitForServer(rendererUrl);
  electron = spawnNpm(["run", "electron:run"], {
    MK_STUDIO_RENDERER_URL: rendererUrl,
  });
  electron.on("exit", (code) => shutdown(code ?? 0));
} catch (error) {
  console.error(error instanceof Error ? error.message : error);
  shutdown(1);
}
