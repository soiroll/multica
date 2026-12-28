import { app } from "electron";
import { existsSync } from "fs";
import { join } from "path";

export function managedCliPath(): string {
  return join(app.getPath("userData"), "bin", process.platform === "win32" ? "multica.exe" : "multica");
}

export async function ensureManagedCli(options: { forceInstall?: boolean } = {}): Promise<string> {
  const target = managedCliPath();
  if (existsSync(target) && !options.forceInstall) return target;
  throw new Error("Upstream CLI downloads are disabled. Install a locally built CLI.");
}
