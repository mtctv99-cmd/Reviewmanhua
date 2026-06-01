import { ChildProcess, spawn } from "node:child_process";
import http from "node:http";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";

export type BackendHandle = {
  process: ChildProcess;
  url: string;
};

let backendStdoutBuffer = "";
let backendStderrBuffer = "";
let routineBackendAccessLogCount = 0;
let lastRoutineBackendAccessLogSummaryAt = 0;

function isRoutineBackendAccessLog(line: string): boolean {
  return /^INFO:\s+\S+\s+-\s+"GET\s+\/(?:health|tools|tts\/options|events\/stream|jobs\/[^ ]+|projects\/current(?:\/frames)?|pipeline\/error-frames|settings\/[^ ]+)[^"]*"\s+200 OK$/.test(
    line,
  );
}

function flushRoutineBackendAccessLogSummary(force = false): void {
  if (routineBackendAccessLogCount <= 0) {
    return;
  }
  const now = Date.now();
  if (!force && now - lastRoutineBackendAccessLogSummaryAt < 30_000) {
    return;
  }
  const count = routineBackendAccessLogCount;
  routineBackendAccessLogCount = 0;
  lastRoutineBackendAccessLogSummaryAt = now;
  console.log("backend_access_logs_suppressed", { count });
}

function logBackendLine(label: "backend_stdout" | "backend_stderr", line: string): void {
  const trimmed = line.trimEnd().replace(/\\u([0-9a-fA-F]{4})/g, (_match, hex: string) => {
    return String.fromCharCode(Number.parseInt(hex, 16));
  });
  if (!trimmed) {
    return;
  }
  if (isRoutineBackendAccessLog(trimmed)) {
    routineBackendAccessLogCount += 1;
    flushRoutineBackendAccessLogSummary(false);
    return;
  }
  flushRoutineBackendAccessLogSummary(true);
  if (label === "backend_stderr") {
    console.error(label, trimmed);
  } else {
    console.log(label, trimmed);
  }
}

function logBackendChunk(label: "backend_stdout" | "backend_stderr", chunk: Buffer): void {
  const text = (label === "backend_stdout" ? backendStdoutBuffer : backendStderrBuffer) + chunk.toString("utf-8");
  const lines = text.split(/\r?\n/);
  const nextBuffer = lines.pop() ?? "";
  if (label === "backend_stdout") {
    backendStdoutBuffer = nextBuffer;
  } else {
    backendStderrBuffer = nextBuffer;
  }
  for (const line of lines) {
    logBackendLine(label, line);
  }
}

function resolveWorkspaceRoot(): string {
  const fromEnv = process.env.MK_STUDIO_WORKSPACE_ROOT;
  if (fromEnv) {
    return fromEnv;
  }
  return path.resolve(process.cwd(), "..");
}

function resolveBundledBackendExe(): string | null {
  const explicit = process.env.MK_STUDIO_BACKEND_EXE;
  if (explicit && fs.existsSync(explicit)) {
    return explicit;
  }
  const resources = process.env.MK_STUDIO_RESOURCES_PATH;
  if (!resources) {
    return null;
  }
  const bundled = path.join(resources, "backend", "mk-studio-backend.exe");
  return fs.existsSync(bundled) ? bundled : null;
}

function resolveBackendCommand() {
  const workspaceRoot = resolveWorkspaceRoot();
  const bundledExe = resolveBundledBackendExe();
  if (bundledExe) {
    return { mode: "exe" as const, exePath: bundledExe, workspaceRoot };
  }
  const python = process.env.MK_STUDIO_PYTHON ?? "python";
  const backendModule = process.env.MK_STUDIO_BACKEND_MODULE ?? "app_backend.server_entry";
  return { mode: "python" as const, python, workspaceRoot, backendModule };
}

/** ffmpeg/ffprobe: ưu tiên env → resources/ffmpeg (bản tùy chỉnh) → gói ffmpeg-static / ffprobe-static. */
function resolveBundledFfmpegEnv(): Record<string, string> {
  const out: Record<string, string> = {};
  const explicit = process.env.MK_STUDIO_FFMPEG_PATH?.trim();
  if (explicit && fs.existsSync(explicit)) {
    out.MK_STUDIO_FFMPEG_PATH = explicit;
    const fromEnv = process.env.MK_STUDIO_FFPROBE_PATH?.trim();
    if (fromEnv && fs.existsSync(fromEnv)) {
      out.MK_STUDIO_FFPROBE_PATH = fromEnv;
    } else {
      const dir = path.dirname(explicit);
      const sib = path.join(dir, process.platform === "win32" ? "ffprobe.exe" : "ffprobe");
      if (fs.existsSync(sib)) {
        out.MK_STUDIO_FFPROBE_PATH = sib;
      }
    }
    return out;
  }

  const resources = process.env.MK_STUDIO_RESOURCES_PATH;
  if (resources) {
    const sub = path.join(resources, "ffmpeg");
    const ff = path.join(sub, process.platform === "win32" ? "ffmpeg.exe" : "ffmpeg");
    const fp = path.join(sub, process.platform === "win32" ? "ffprobe.exe" : "ffprobe");
    if (fs.existsSync(ff)) {
      out.MK_STUDIO_FFMPEG_PATH = ff;
      if (fs.existsSync(fp)) {
        out.MK_STUDIO_FFPROBE_PATH = fp;
      }
      return out;
    }
  }

  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const ffmpegStatic = require("ffmpeg-static") as string | null | undefined;
    if (typeof ffmpegStatic === "string" && ffmpegStatic && fs.existsSync(ffmpegStatic)) {
      out.MK_STUDIO_FFMPEG_PATH = ffmpegStatic;
    }
  } catch {
    /* gói tùy chọn */
  }
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const ffprobeMod = require("ffprobe-static") as { path?: string } | string | null | undefined;
    const fp =
      ffprobeMod && typeof ffprobeMod === "object" && "path" in ffprobeMod
        ? ffprobeMod.path
        : typeof ffprobeMod === "string"
          ? ffprobeMod
          : undefined;
    if (typeof fp === "string" && fp && fs.existsSync(fp)) {
      out.MK_STUDIO_FFPROBE_PATH = fp;
    }
  } catch {
    /* gói tùy chọn */
  }
  return out;
}

function resolveBundledVoiceRefEnv(): Record<string, string> {
  const out: Record<string, string> = {};
  const explicit =
    process.env.MK_STUDIO_VOICE_REF_ROOT?.trim() || process.env.MK_STUDIO_F5_DATA_ROOT?.trim();
  if (explicit && fs.existsSync(explicit)) {
    out.MK_STUDIO_VOICE_REF_ROOT = explicit;
    return out;
  }

  const resources = process.env.MK_STUDIO_RESOURCES_PATH;
  if (resources) {
    for (const sub of ["voice-refs", "f5-vivoice"]) {
      const bundled = path.join(resources, sub);
      if (fs.existsSync(bundled)) {
        out.MK_STUDIO_VOICE_REF_ROOT = bundled;
        break;
      }
    }
  }
  return out;
}

function isPortAvailable(host: string, port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.once("error", () => resolve(false));
    server.listen(port, host, () => {
      server.close(() => resolve(true));
    });
  });
}

async function findAvailableBackendPort(host: string, preferred: number): Promise<number> {
  for (let port = preferred; port < preferred + 50; port += 1) {
    if (await isPortAvailable(host, port)) {
      return port;
    }
  }
  throw new Error(`backend_no_free_port_from_${preferred}`);
}

export async function startBackend(): Promise<BackendHandle> {
  const resolved = resolveBackendCommand();
  console.log("backend_spawn", resolved);

  const ffmpegEnv = resolveBundledFfmpegEnv();
  const voiceRefEnv = resolveBundledVoiceRefEnv();
  const backendHost = process.env.MK_STUDIO_BACKEND_HOST ?? "127.0.0.1";
  const explicitBackendUrl = process.env.MK_STUDIO_BACKEND_URL?.trim();
  const explicitBackendPort = process.env.MK_STUDIO_BACKEND_PORT?.trim();
  const backendPort =
    explicitBackendUrl || explicitBackendPort
      ? explicitBackendPort || "8765"
      : String(await findAvailableBackendPort(backendHost, 8765));
  const backendUrl = explicitBackendUrl || `http://${backendHost}:${backendPort}`;
  console.log("backend_port_selected", {
    backendHost,
    backendPort,
    explicitBackendUrl: Boolean(explicitBackendUrl),
    explicitBackendPort: Boolean(explicitBackendPort),
  });
  process.env.MK_STUDIO_BACKEND_HOST = backendHost;
  process.env.MK_STUDIO_BACKEND_PORT = backendPort;
  process.env.MK_STUDIO_BACKEND_URL = backendUrl;
  const commonEnv = {
    ...process.env,
    MK_STUDIO_WORKSPACE_ROOT: resolved.workspaceRoot,
    MK_STUDIO_BACKEND_HOST: backendHost,
    MK_STUDIO_BACKEND_PORT: backendPort,
    MK_STUDIO_BACKEND_URL: backendUrl,
    PYTHONIOENCODING: "utf-8",
    PYTHONUTF8: "1",
    ...ffmpegEnv,
    ...voiceRefEnv,
  };

  let child: ChildProcess;
  if (resolved.mode === "exe") {
    const cwd = path.dirname(resolved.exePath);
    child = spawn(resolved.exePath, [], {
      cwd,
      env: commonEnv,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } else {
    const { python, workspaceRoot, backendModule } = resolved;
    child = spawn(python, ["-m", backendModule], {
      cwd: workspaceRoot,
      env: {
        ...commonEnv,
        PYTHONPATH: process.env.PYTHONPATH
          ? `${workspaceRoot}${path.delimiter}${process.env.PYTHONPATH}`
          : workspaceRoot,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
  }
  child.stdout?.on("data", (chunk: Buffer) => {
    logBackendChunk("backend_stdout", chunk);
  });
  child.stderr?.on("data", (chunk: Buffer) => {
    logBackendChunk("backend_stderr", chunk);
  });
  child.on("error", (error) => {
    console.error("backend_spawn_error", error);
  });
  child.on("exit", (code, signal) => {
    logBackendLine("backend_stdout", backendStdoutBuffer);
    backendStdoutBuffer = "";
    logBackendLine("backend_stderr", backendStderrBuffer);
    backendStderrBuffer = "";
    flushRoutineBackendAccessLogSummary(true);
    console.log("backend_process_exit", { code, signal });
  });
  return {
    process: child,
    url: backendUrl,
  };
}

function healthCheckOnce(healthUrl: string): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(healthUrl, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("error", () => resolve(false));
    req.setTimeout(1500, () => {
      req.destroy();
      resolve(false);
    });
  });
}

/**
 * Poll /health cho tới khi backend phản hồi 200 (giảm race khi mở cửa sổ ngay sau spawn).
 * Hết số lần thử sẽ reject — caller có thể vẫn mở UI (Start screen có retry riêng).
 */
export function waitForBackendReady(
  baseUrl: string,
  options?: { maxAttempts?: number; intervalMs?: number },
): Promise<void> {
  const maxAttempts = options?.maxAttempts ?? 240;
  const intervalMs = options?.intervalMs ?? 500;
  const base = baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/`;
  const healthUrl = new URL("health", base).href;

  return (async () => {
    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      if (await healthCheckOnce(healthUrl)) {
        return;
      }
      await new Promise((r) => setTimeout(r, intervalMs));
    }
    throw new Error(`backend_health_timeout_after_${maxAttempts}_attempts`);
  })();
}

/**
 * Best-effort cleanup of orphan backend processes from a previous crashed
 * launch. We match by exe name so dev mode (python -m app_backend) is left
 * untouched. Windows-only because that is the only platform where the
 * frozen-exe layout makes orphans likely (PyInstaller onefile keeps a child
 * after the parent dies if the GUI was killed via Task Manager).
 */
export function killOrphanBackends(exeName = "mk-studio-backend.exe"): Promise<void> {
  if (process.platform !== "win32") {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const child = spawn(
      "taskkill",
      ["/F", "/T", "/IM", exeName],
      { stdio: "ignore", windowsHide: true },
    );
    child.on("error", () => resolve());
    child.on("exit", () => resolve());
    setTimeout(() => resolve(), 5000);
  });
}

/**
 * Forcefully terminate the backend including any descendants. PyInstaller
 * onefile spawns a worker process for the unpacked payload; sending a plain
 * SIGTERM/Ctrl-Break leaves the worker running and holding the TCP port,
 * which is exactly what produced the "không kết nối backend" symptom on
 * subsequent launches.
 */
export function killBackendTree(handle: BackendHandle | null): void {
  if (!handle) return;
  const child = handle.process;
  if (child.exitCode !== null) return;
  if (process.platform === "win32" && child.pid) {
    try {
      spawn("taskkill", ["/PID", String(child.pid), "/F", "/T"], {
        stdio: "ignore",
        windowsHide: true,
        detached: true,
      }).unref();
      return;
    } catch {
      /* fall through to plain kill */
    }
  }
  try {
    child.kill("SIGTERM");
    setTimeout(() => {
      if (child.exitCode === null) {
        try { child.kill("SIGKILL"); } catch { /* ignore */ }
      }
    }, 3000).unref();
  } catch {
    /* ignore */
  }
}
