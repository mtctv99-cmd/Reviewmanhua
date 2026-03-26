import { ChildProcess, spawn } from "node:child_process";
import path from "node:path";

export type BackendHandle = {
  process: ChildProcess;
  url: string;
};

function resolveBackendCommand() {
  const python = process.env.MK_STUDIO_PYTHON ?? "python";
  const repoRoot = path.resolve(process.cwd(), "..");
  const backendModule = process.env.MK_STUDIO_BACKEND_MODULE ?? "app_backend.server_entry";
  return { python, repoRoot, backendModule };
}

export function startBackend(): BackendHandle {
  const { python, repoRoot, backendModule } = resolveBackendCommand();
  console.log("backend_spawn", {
    python,
    repoRoot,
    backendModule,
  });
  const child = spawn(python, ["-m", backendModule], {
    cwd: repoRoot,
    env: {
      ...process.env,
      PYTHONPATH: process.env.PYTHONPATH
        ? `${repoRoot}${path.delimiter}${process.env.PYTHONPATH}`
        : repoRoot,
      MK_STUDIO_BACKEND_HOST: process.env.MK_STUDIO_BACKEND_HOST ?? "127.0.0.1",
      MK_STUDIO_BACKEND_PORT: process.env.MK_STUDIO_BACKEND_PORT ?? "8765",
    },
    stdio: "inherit",
  });
  child.on("error", (error) => {
    console.error("backend_spawn_error", error);
  });
  child.on("exit", (code, signal) => {
    console.log("backend_process_exit", { code, signal });
  });
  return {
    process: child,
    url: `http://${process.env.MK_STUDIO_BACKEND_HOST ?? "127.0.0.1"}:${process.env.MK_STUDIO_BACKEND_PORT ?? "8765"}`,
  };
}
