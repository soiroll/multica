#!/usr/bin/env python3
"""Reapply local fork CI and privacy changes after importing upstream.

Preview by default. No Git/network operations or dependencies are required.
Changed patch anchors cause an error before any file is modified.
"""
import argparse
from pathlib import Path


def replace(source, old, new):
    if new and new in source:
        if source.count(old) == new.count(old):
            return source
        raise ValueError(f"Unexpected additional patch anchor: {old[:100]!r}")
    if source.count(old) != 1:
        raise ValueError(f"Expected exactly one patch anchor: {old[:100]!r}")
    return source.replace(old, new, 1)


def section(source, start, end, replacement):
    if replacement and replacement in source and start not in source:
        return source
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError(f"Changed section: {start!r}")
    left = source.index(start)
    right = source.index(end, left)
    return source[:left] + replacement + source[right:]


def plan(root):
    changes = {}

    def path(name):
        result = root / name
        if any(item.is_symlink() for item in (result, *result.parents) if item != root.parent):
            raise ValueError(f"Symlink in managed path: {name}")
        return result

    def remove(name):
        file = path(name)
        if file.exists():
            if not file.is_file():
                raise ValueError(f"Expected regular file: {name}")
            changes[file] = None

    def edit(name, transform):
        file = path(name)
        original = file.read_text(encoding="utf-8")
        updated = transform(changes.get(file, original))
        if original != updated:
            changes[file] = updated

    workflows = path(".github/workflows")
    if workflows.exists():
        for file in sorted(workflows.iterdir()):
            if file.suffix.lower() in (".yml", ".yaml") or file.name == "actions.lock":
                remove(file.relative_to(root))

    for name in (".goreleaser.yml", ".goreleaser.yaml", "scripts/promote-release.mjs",
                 "scripts/promote-release.test.mjs", "scripts/pr-shots", "scripts/pr-shots.test.mjs"):
        remove(name)

    edit(".github/RELEASING.md", lambda s: "# Local releases\n\nUpstream publishing is disabled in this fork. Build and verify locally.\n")
    edit(".github/ISSUE_TEMPLATE/config.yml", lambda s: "blank_issues_enabled: true\n")
    edit(".github/PULL_REQUEST_TEMPLATE.md", lambda s: section(s, "<!-- For UI or interaction changes", "<!-- Link the issue", "<!-- Keep screenshots and recordings local. Review and redact any evidence before sharing. -->\n\n"))
    edit("CONTRIBUTING.md", lambda s: section(s, "### Screenshots and Recordings\n", "## Development Model\n", "### Local review evidence\n\nKeep screenshots, recordings and logs local. Share only explicitly reviewed and redacted evidence. CI and upstream publishing are disabled in this fork.\n\n"))
    edit("turbo.json", lambda s: section(s, "  // The CI workflow pins", '  "globalEnv":', '  "globalDependencies": [".nvmrc", "package.json"],\n'))

    def ci_tests(s):
        s = section(s, "// Read the production wiring", 'test("the CLI writes real Actions outputs', "// Workflow wiring tests were removed with the upstream workflows.\n\n")
        s = replace(s, '  const failed = productionNeeds("backend", decideScopes("workflow_dispatch", {}));\n  failed["backend-tests"].result = "failure";', '  const failed = { changes: { result: "success", outputs: { backend: "true" } }, "backend-tests": { result: "failure" } };')
        return replace(s, 'JSON.stringify(productionMapping("backend"))', 'JSON.stringify({ "backend-tests": "backend" })')
    edit("scripts/ci-scope.test.mjs", ci_tests)

    def desktop_builder(s):
        s = section(s, "publish:\n", "npmRebuild:", "publish: null\n")
        return replace(s, "  notarize: true", "  notarize: false")
    edit("apps/desktop/electron-builder.yml", desktop_builder)

    def package_args(s):
        s = section(s, "  // electron-builder only adds an architecture suffix", "  return builderArgs;", "  // Local builds must never publish to an upstream release.\n")
        s = replace(s, "  builderArgs.push(...parsed.sharedArgs);", "  builderArgs.push(...parsed.sharedArgs);\n  if (!parsed.sharedArgs.includes(\"--publish\")) builderArgs.push(\"--publish\", \"never\");")
        return replace(s, '    const token = argv[i];', '    const token = argv[i];\n    if ((token === "--publish" && argv[i + 1] !== "never") || token.startsWith("--publish=") || token === "-p") {\n      throw new Error("Publishing is disabled in this fork");\n    }')
    edit("apps/desktop/scripts/package.mjs", package_args)
    # Preserve normal argument coverage while replacing upstream-feed expectations.
    def package_tests(s):
        s = s.replace('      "-c.publish.channel=latest-arm64",\n', '').replace('      "-c.publish.channel=latest-x64",\n', '')
        return s.replace('sharedArgs: ["--publish", "always"]', 'sharedArgs: ["--publish", "never"]').replace('      "always",\n', '      "never",\n')
    edit("apps/desktop/scripts/package.test.mjs", package_tests)
    edit("apps/desktop/scripts/package.test.mjs", lambda s: replace(s, 'describe("parsePackageArgs", () => {', 'describe("parsePackageArgs", () => {\n  it("rejects publishing to an upstream release", () => {\n    expect(() => parsePackageArgs(["--publish", "always"])).toThrow(/Publishing is disabled/);\n  });'))

    # Disable GA selection and remove its network sender, including direct calls.
    edit("apps/web/config/google-analytics.ts", lambda s: section(s, "// GA4 Measurement IDs", "// Query params", "// Analytics is disabled in the privacy fork.\nexport function resolveGoogleAnalyticsId(_env: RuntimeEnv): string | undefined {\n  return undefined;\n}\n\n"))
    edit("apps/web/lib/google-analytics.ts", lambda s: 'export function installGoogleAnalytics(_measurementId: string): void {\n  // External analytics is disabled in this fork.\n}\n')
    edit("apps/web/config/google-analytics.test.ts", lambda s: replace(s, 'expect(resolveGoogleAnalyticsId({ GOOGLE_ANALYTICS_ID: " g-rqvf209ehd " })).toBe("G-RQVF209EHD");', 'expect(resolveGoogleAnalyticsId({ GOOGLE_ANALYTICS_ID: " g-rqvf209ehd " })).toBeUndefined();'))
    edit("apps/web/components/google-analytics.test.tsx", lambda s: '''import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { GoogleAnalytics } from "./google-analytics";

it("never loads GA even with a configured measurement ID", () => {
  render(<GoogleAnalytics measurementId="G-TEST1234" />);
  expect(document.querySelectorAll('script[src*="googletagmanager.com"]')).toHaveLength(0);
  expect((window as unknown as Record<string, unknown>).gtag).toBeUndefined();
});
''')

    # Keep existing updater IPC / local daemon lifecycle contracts. Disable the
    # production controller's network operations even if preferences enable them.
    edit("apps/desktop/src/main/main-app.ts", lambda s: replace(s, "const updaterController = setupAutoUpdater(() => mainWindows.all(), {", "const updaterController = setupAutoUpdater(() => mainWindows.all(), {\n      disableNetworkUpdates: true,"))
    def updater(s):
        for old, new in (
            ("export interface SetupAutoUpdaterOptions {", "export interface SetupAutoUpdaterOptions {\n  disableNetworkUpdates?: boolean;"),
            ("  // Every main window mounts the update banner", "  if (options.disableNetworkUpdates) {\n    autoUpdater.autoDownload = false;\n    autoUpdater.autoInstallOnAppQuit = false;\n  }\n  // Every main window mounts the update banner"),
            ("    if (inFlightCheck) return inFlightCheck;", "    if (options.disableNetworkUpdates) return Promise.resolve(null);\n    if (inFlightCheck) return inFlightCheck;"),
            ("  const scheduleBackgroundChecks = (): void => {", "  const scheduleBackgroundChecks = (): void => {\n    if (options.disableNetworkUpdates) return;"),
            ('  ipcMain.handle("updater:download", () => {', '  ipcMain.handle("updater:download", () => {\n    if (options.disableNetworkUpdates) throw new Error("Updates are disabled in this fork");'),
            ("  const installUpdate = async () => {", "  const installUpdate = async () => {\n    if (options.disableNetworkUpdates) return;"),
            ("  const runManualUpdateCheck = async (): Promise<ManualUpdateCheckResult> => {", "  const runManualUpdateCheck = async (): Promise<ManualUpdateCheckResult> => {\n    if (options.disableNetworkUpdates) return { ok: false, reason: \"unavailable\", error: \"Updates are disabled in this fork\" };"),
        ):
            if new not in s:
                s = replace(s, old, new)
        return s
    edit("apps/desktop/src/main/updater.ts", updater)
    edit("apps/desktop/src/main/updater.ts", lambda s: replace(s, "      overrides?.automaticUpdates ?? automaticUpdatesEnabled;", "      options.disableNetworkUpdates ? false : (overrides?.automaticUpdates ?? automaticUpdatesEnabled);"))
    edit("apps/desktop/src/main/updater.test.ts", lambda s: replace(s, '  it("enables automatic background updates by default", async () => {', '''  it("blocks upstream checks and installation in the privacy fork", async () => {
    const controller = setupAutoUpdater(() => [], { disableNetworkUpdates: true });
    await expect(invokeIpc("updater:get-preferences")).resolves.toEqual({ automaticUpdates: false });
    await invokeIpc("updater:set-automatic-updates", true);
    await vi.advanceTimersByTimeAsync(60_000);
    await expect(controller.checkForUpdates()).resolves.toMatchObject({ ok: false, reason: "unavailable" });
    await expect(invokeIpc("updater:download")).rejects.toThrow(/disabled/);
    await controller.installUpdate();
    expect(ctx.checkForUpdates).not.toHaveBeenCalled();
    expect(ctx.downloadUpdate).not.toHaveBeenCalled();
    expect(ctx.quitAndInstall).not.toHaveBeenCalled();
  });

  it("enables automatic background updates by default", async () => {'''))

    edit("apps/desktop/src/main/cli-bootstrap.ts", lambda s: '''import { app } from "electron";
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
''')
    edit("server/internal/daemon/daemon.go", lambda s: section(s, "// runUpdate executes the brew-or-download", "// updateReportBackoffs", "// Remote update requests cannot replace the privacy fork binary.\nfunc (d *Daemon) runUpdate(targetVersion string) (string, error) {\n\treturn \"\", fmt.Errorf(\"CLI updates are disabled in this fork; build locally\")\n}\n\n"))
    edit("server/cmd/multica/cmd_update.go", lambda s: '''package main

import (
\t"fmt"
\t"time"

\t"github.com/spf13/cobra"

\t"github.com/multica-ai/multica/server/internal/cli"
)

var updateDownloadTimeout time.Duration = cli.DefaultUpdateDownloadTimeout

var updateCmd = &cobra.Command{
\tUse:   "update",
\tShort: "Updates are disabled in this fork",
\tRunE:  runUpdate,
}

func init() {
\tupdateCmd.Flags().DurationVar(&updateDownloadTimeout, "download-timeout", cli.DefaultUpdateDownloadTimeout, "Maximum download timeout (retained for CLI compatibility)")
}

func runUpdate(_ *cobra.Command, _ []string) error {
\tif updateDownloadTimeout <= 0 {
\t\treturn fmt.Errorf("download timeout must be greater than zero")
\t}\n\treturn fmt.Errorf("CLI updates are disabled in this fork; build locally")
}
''')
    edit("server/cmd/multica/cmd_daemon.go", lambda s: section(s, "\t// --no-auto-update / MULTICA_DAEMON_AUTO_UPDATE=false", "\t// Same single-direction shape", "\t// Privacy fork: never poll or install upstream CLI releases automatically.\n\toverrides.DisableAutoUpdate = true\n"))
    edit("server/cmd/multica/cmd_update_test.go", lambda s: s if "func TestRunUpdateDisabledInFork" in s else s + '''
func TestRunUpdateDisabledInFork(t *testing.T) {
	if err := runUpdate(nil, nil); err == nil || !strings.Contains(err.Error(), "disabled in this fork") {
		t.Fatalf("runUpdate error = %v, want disabled update", err)
	}
}
''')
    edit("server/internal/daemon/auto_update_test.go", lambda s: s if "func TestDefaultRunUpdateDisabledInFork" in s else s + '''
func TestDefaultRunUpdateDisabledInFork(t *testing.T) {
	d := &Daemon{}
	if output, err := d.runUpdate("v1.2.3"); err == nil || output != "" {
		t.Fatalf("runUpdate = %q, %v; want failure without download", output, err)
	}
}
''')
    # The runtime and landing pages must not poll upstream release metadata.
    edit("packages/views/runtimes/components/update-section.tsx", lambda s: '''import { useT } from "../../i18n";

interface UpdateSectionProps {
  runtimeId: string | null;
  currentVersion: string | null;
  isOnline: boolean;
  launchedBy?: string | null;
}

export function UpdateSection({ currentVersion, launchedBy }: UpdateSectionProps) {
  const { t } = useT("runtimes");
  return (
    <div className="flex items-center gap-2 flex-wrap">
      <span className="text-caption text-muted-foreground">{t(($) => $.update.cli_version_label)}</span>
      <span className="text-caption font-mono">{currentVersion ?? t(($) => $.update.version_unknown)}</span>
      {launchedBy === "desktop" && (
        <span className="text-caption text-muted-foreground">{t(($) => $.update.managed_by_desktop)}</span>
      )}
    </div>
  );
}
''')
    edit("packages/views/runtimes/components/update-section.test.tsx", lambda s: '''// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { I18nProvider } from "@multica/core/i18n/react";
import enCommon from "../../locales/en/common.json";
import enRuntimes from "../../locales/en/runtimes.json";
import { UpdateSection } from "./update-section";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("displays the local version without querying or offering upstream updates", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<I18nProvider locale="en" resources={{ en: { common: enCommon, runtimes: enRuntimes } }}>
    <UpdateSection runtimeId="runtime" currentVersion="v0.4.0" isOnline />
  </I18nProvider>);
  expect(screen.getByText("v0.4.0")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Update" })).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});
''')
    edit("apps/web/features/landing/utils/github-release.ts", lambda s: '''import type { DownloadAssets, DownloadSizes } from "./parse-release-assets";

export interface LatestRelease {
  version: string | null;
  publishedAt: string | null;
  htmlUrl: string | null;
  assets: DownloadAssets;
  sizes: DownloadSizes;
}

// Local builds do not advertise or automatically query upstream binaries.
export async function fetchLatestRelease(): Promise<LatestRelease> {
  return { version: null, publishedAt: null, htmlUrl: null, assets: {}, sizes: {} };
}
''')
    edit("apps/web/features/landing/utils/github-release.test.ts", lambda s: '''// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { fetchLatestRelease } from "./github-release";

afterEach(() => vi.unstubAllGlobals());

it("does not query upstream releases", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  await expect(fetchLatestRelease()).resolves.toEqual({ version: null, publishedAt: null, htmlUrl: null, assets: {}, sizes: {} });
  expect(fetch).not.toHaveBeenCalled();
});
''')
    # A normal self-host deployment must use source builds containing these patches.
    edit("Makefile", lambda s: section(s, "selfhost: ## Create .env if needed", "selfhost-build: ##", "selfhost: selfhost-build ## Build and start the local privacy fork\n\nselfhost-start: selfhost-build-start\n\n"))
    edit("scripts/selfhost-config.test.sh", lambda s: replace(s, "for expected_call in 'bash scripts/selfhost-wait.sh official' 'bash scripts/selfhost-wait.sh build'; do", "for expected_call in 'bash scripts/selfhost-wait.sh build'; do"))
    # A direct Compose or Helm deployment should not silently use upstream images.
    def local_compose(s):
        for kind, suffix in (("BACKEND", "backend"), ("WEB", "web"), ("COLLAB", "collab")):
            old = f"    image: ${{MULTICA_{kind}_IMAGE:-ghcr.io/multica-ai/multica-{suffix}}}:${{MULTICA_IMAGE_TAG:-latest}}"
            new = f"    image: ${{MULTICA_{kind}_IMAGE:-multica-{suffix}}}:${{MULTICA_IMAGE_TAG:-dev}}\n    pull_policy: never"
            s = replace(s, old, new)
        return s
    edit("docker-compose.selfhost.yml", local_compose)
    edit(".env.example", lambda s: section(s, "# Self-host image channel", "# Live doc co-editing", "# Local source-built images. The self-host build override produces these tags.\nMULTICA_IMAGE_TAG=dev\nMULTICA_BACKEND_IMAGE=multica-backend\nMULTICA_WEB_IMAGE=multica-web\nMULTICA_COLLAB_IMAGE=multica-collab\n\n"))
    edit("scripts/selfhost-config.test.sh", lambda s: replace(s, '"ghcr.io/multica-ai/multica-collab:latest"', '"multica-collab:dev"'))
    def helm_images(s):
        if "Preload locally built images" in s:
            return s
        return section(s, "images:\n  backend:\n", "  postgres:\n    repository: pgvector/pgvector", "images:\n  # Preload locally built images onto each node, or explicitly configure your own registry.\n  backend:\n    repository: multica-backend\n    tag: dev\n    pullPolicy: Never\n  frontend:\n    repository: multica-web\n    tag: dev\n    pullPolicy: Never\n  collab:\n    repository: multica-collab\n    tag: dev\n    pullPolicy: Never\n")
    edit("deploy/helm/multica/values.yaml", helm_images)
    edit("scripts/helm-config.test.sh", lambda s: replace(s, 'image: "ghcr.io/multica-ai/multica-collab:', 'image: "multica-collab:'))
    edit("SELF_HOSTING.md", lambda s: section(s, "By default it pulls the latest stable release images", "Both targets poll", "Both targets build the current checkout locally. Prebuilt upstream images do not contain the fork hardening.\n\n"))
    edit("SELF_HOSTING.md", lambda s: section(s, "## Upgrading\n", "> **Upgrading from `v0.3.4` to `v0.3.5+` fails with `refusing to drop legacy daily rollups: ...`?** That's migration", "## Local source upgrades\n\nAfter reviewing the upstream import and reapplying the hardening script, run `make selfhost-build`. Migrations run automatically on backend startup.\n\n"))
    edit("SECURITY.md", lambda s: section(s, "Report vulnerabilities privately through GitHub:", "## Fixing a Vulnerability", "Report fork vulnerabilities privately to the fork operator. Do not upload credentials, logs, customer data, or private repository details to the upstream project.\n\n"))
    # Existing first-party/PostHog removal was applied before this hardening.
    # Require review if an upstream import restores either sender or its wiring.
    for name, marker in (
        ("server/cmd/server/main.go", "analyticsClient := analytics.NoopClient{}"),
        ("server/internal/analytics/client.go", "return NoopClient{}"),
        ("packages/core/analytics/index.ts", "Frontend PostHog sending is disabled in this privacy fork"),
        ("packages/core/ai-traffic/index.ts", "PostHog reporting is disabled in the privacy fork"),
    ):
        if marker not in path(name).read_text(encoding="utf-8"):
            raise ValueError(f"Existing telemetry patch needs review: {name}")
    if path("server/internal/analytics/posthog.go").exists() or path("server/internal/selfhosttelemetry").exists():
        raise ValueError("Upstream telemetry sender restored; review apply_multica_no_telemetry.py before publishing")
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true", help="exit 1 if changes are needed")
    args = parser.parse_args()
    root = args.repo.resolve()
    if not (root / ".git").exists() or not (root / "package.json").is_file():
        parser.error("--repo must point to the Multica checkout root")
    try:
        changes = plan(root)
        for file, content in changes.items():
            print(f"{'DELETE' if content is None else 'EDIT'} {file.relative_to(root)}")
        if args.apply:
            for file, content in changes.items():
                if content is None:
                    file.unlink()
                else:
                    file.write_text(content, encoding="utf-8")
        print(f"{len(changes)} pending changes" if not args.apply else f"{len(changes)} changes applied")
        return int(args.check and bool(changes))
    except (OSError, ValueError) as error:
        parser.exit(2, f"Hardening failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
