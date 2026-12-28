#!/usr/bin/env python3
"""Remove Multica first-party and PostHog telemetry senders from a local source checkout.

This is a source transformation, NOT a runtime setting. It is deliberately
fail-closed if an upstream change makes a known patch point ambiguous.
Run with --repo PATH; no write occurs unless --apply is passed.

The supported upstream commit is pinned below. Full build and network validation
of the modified application remain the operator's responsibility.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import re
import subprocess
import sys
from pathlib import Path

SUPPORTED_REVISION = '0ab6397e7bcb02bd20421d05b39d40a2ce02a88d'
REPLACED_TEST_HASHES = {
    'server/internal/analytics/client_test.go': '3cd97a7213810570ea68dd5fcabca37b4694faa289c7ab59a0cac5215f1911b1',
    'packages/core/analytics/index.test.ts': '8e58eea9d62d383299112fbe7230917623f058b9786f4074387fd11753fa0dae',
}


def replace_exact(src: str, old: str, new: str, label: str) -> str:
    count = src.count(old)
    if count != 1:
        raise ValueError(f"{label}: expected one match, found {count}; upstream changed or already patched")
    return src.replace(old, new, 1)


def patch_main(src: str) -> str:
    src = replace_exact(
        src,
        '\t"github.com/multica-ai/multica/server/internal/selfhosttelemetry"\n',
        "", "main.go first-party import"
    )
    src = replace_exact(
        src,
        "\t// Read the opt-out before constructing any telemetry dependency. In the\n"
        "\t// disabled case no collector or HTTP client is ever created.\n"
        '\ttelemetryConfig := selfhosttelemetry.ConfigFromDoNotTrack(os.Getenv("DO_NOT_TRACK"))\n'
        "\tselfhosttelemetry.LogStartupStatus(slog.Default(), telemetryConfig)\n",
        "", "main.go first-party initialization"
    )
    src = replace_exact(
        src,
        "\tanalyticsClient := analytics.NewFromEnv()\n\tdefer analyticsClient.Close()\n",
        "\t// No external analytics client is instantiated in this privacy build.\n"
        "\tanalyticsClient := analytics.NoopClient{}\n",
        "main.go PostHog initialization"
    )
    src = replace_exact(
        src,
        "\t// member_delegation_day exists only for self-host telemetry; DO_NOT_TRACK\n"
        "\t// stops writing it as well as sending the snapshot.\n"
        "\th.TaskService.RecordMemberActivity = telemetryConfig.Enabled\n",
        "\t// Member-delegation telemetry ledger remains disabled (default false).\n",
        "main.go member collection switch"
    )
    src = replace_exact(
        src,
        "\ttelemetryWorker := selfhosttelemetry.New(pool, version, telemetryConfig, slog.Default())\n",
        "", "main.go worker construction"
    )
    src = replace_exact(
        src,
        "\tif telemetryWorker != nil {\n\t\tgo telemetryWorker.Run(sweepCtx)\n\t}\n",
        "", "main.go worker start"
    )
    for bad in ("selfhosttelemetry", "telemetryWorker", "telemetryConfig"):
        if bad in src:
            raise ValueError(f"main.go: unexpected remaining symbol {bad}")
    return src


def patch_client(src: str) -> str:
    src = replace_exact(src, '\t"log/slog"\n', '', 'analytics/client.go logging import')
    start = src.index('// NewFromEnv returns a Client configured from environment variables:')
    end = src.index('\nfunc isDisabled() bool {', start)
    old = src[start:end]
    replacement = (
        "// NewFromEnv always returns a local no-op client in the privacy fork.\n"
        "// API keys and analytics environment variables cannot enable reporting.\n"
        "func NewFromEnv() Client {\n"
        "\treturn NoopClient{}\n"
        "}\n"
    )
    src = replace_exact(src, old, replacement, 'analytics/client.go constructor')
    src = replace_exact(
        src,
        "// Package analytics provides a buffered PostHog client.\n"
        "// Product events go through metrics.RecordEvent; current server events are\n"
        "// metrics-only. The client remains available for non-metrics-only events.\n"
        "//\n"
        "// Capture never blocks request handlers: a bounded queue drops excess events,\n"
        "// and a worker sends batches. Empty POSTHOG_API_KEY selects a no-op client.\n",
        "// Package analytics preserves local event contracts. The external sender\n"
        "// is intentionally absent in this privacy fork.\n",
        'analytics/client.go package comment'
    )
    if "NewPostHogClient" in src:
        raise ValueError('analytics/client.go still references PostHog sender')
    return src


def make_client_test() -> str:
    return '''package analytics

import "testing"

func TestNewFromEnvDoesNotEnableNetworkAnalytics(t *testing.T) {
\tt.Setenv("POSTHOG_API_KEY", "configured-but-must-be-ignored")
\tt.Setenv("POSTHOG_HOST", "https://invalid.example.invalid")
\tt.Setenv("ANALYTICS_DISABLED", "false")
\tclient := NewFromEnv()
\tif _, ok := client.(NoopClient); !ok {
\t\tt.Fatalf("NewFromEnv returned %T, want NoopClient", client)
\t}
\tclient.Capture(Event{Name: "signup", DistinctID: "never-send"})
\tclient.Close()
}

func TestEmailDomain(t *testing.T) {
\tcases := map[string]string{
\t\t"a@example.com":      "example.com",
\t\t"user@Company.co.uk": "company.co.uk",
\t\t"":                   "",
\t\t"no-at":              "",
\t\t"trailing@":          "",
\t}
\tfor in, want := range cases {
\t\tif got := emailDomain(in); got != want {
\t\t\tt.Errorf("emailDomain(%q) = %q, want %q", in, got, want)
\t\t}
\t}
}
'''


def patch_handler_config(src: str) -> str:
    src = replace_exact(
        src,
        '\t"github.com/multica-ai/multica/server/internal/analytics"\n',
        "", "handler/config.go analytics import"
    )
    src = replace_exact(
        src,
        "\t// PostHog public config for the frontend. The key is the same Project\n"
        "\t// API Key the backend uses; returning it here (instead of baking it\n"
        "\t// into the frontend bundle via NEXT_PUBLIC_*) means self-hosted\n"
        "\t// instances — whose server returns an empty key — automatically\n"
        "\t// disable frontend event shipping too.\n"
        '\tPosthogKey           string `json:"posthog_key"`\n'
        '\tPosthogHost          string `json:"posthog_host"`\n'
        '\tAnalyticsEnvironment string `json:"analytics_environment"`\n',
        "\t// Legacy PostHog config fields remain empty for response compatibility.\n"
        '\tPosthogKey           string `json:"posthog_key"`\n'
        '\tPosthogHost          string `json:"posthog_host"`\n'
        '\tAnalyticsEnvironment string `json:"analytics_environment"`\n',
        "handler/config.go PostHog response fields"
    )
    src = replace_exact(
        src,
        "\t// Re-read from env on every request so operators can rotate keys via\n"
        "\t// secret refresh without a server restart.\n"
        '\tif v := os.Getenv("ANALYTICS_DISABLED"); v != "true" && v != "1" {\n'
        '\t\tconfig.PosthogKey = os.Getenv("POSTHOG_API_KEY")\n'
        '\t\tconfig.PosthogHost = os.Getenv("POSTHOG_HOST")\n'
        '\t\tconfig.AnalyticsEnvironment = analytics.EnvironmentFromEnv()\n'
        '\t\tif config.PosthogHost == "" && config.PosthogKey != "" {\n'
        '\t\t\tconfig.PosthogHost = "https://us.i.posthog.com"\n'
        "\t\t}\n"
        "\t}\n",
        "\t// PostHog configuration is intentionally not exposed to browser clients.\n",
        "handler/config.go PostHog config response"
    )
    return src


def patch_handler_config_test(src: str) -> str:
    src = replace_exact(
        src,
        '\tif cfg.PosthogKey != "phc_test" {\n'
        '\t\tt.Fatalf("posthog_key: want phc_test, got %q", cfg.PosthogKey)\n'
        "\t}\n"
        '\tif cfg.PosthogHost != "https://eu.i.posthog.com" {\n'
        '\t\tt.Fatalf("posthog_host: want https://eu.i.posthog.com, got %q", cfg.PosthogHost)\n'
        "\t}\n"
        '\tif cfg.AnalyticsEnvironment != "dev" {\n'
        '\t\tt.Fatalf("analytics_environment: want dev, got %q", cfg.AnalyticsEnvironment)\n'
        "\t}\n",
        '\tif cfg.PosthogKey != "" {\n'
        '\t\tt.Fatalf("posthog_key: want empty, got %q", cfg.PosthogKey)\n'
        "\t}\n"
        '\tif cfg.PosthogHost != "" {\n'
        '\t\tt.Fatalf("posthog_host: want empty, got %q", cfg.PosthogHost)\n'
        "\t}\n"
        '\tif cfg.AnalyticsEnvironment != "" {\n'
        '\t\tt.Fatalf("analytics_environment: want empty, got %q", cfg.AnalyticsEnvironment)\n'
        "\t}\n",
        "handler/config_test.go PostHog config assertions"
    )
    return src


def patch_auth_initializer(src: str) -> str:
    src = replace_exact(src, "  identity,\n", "", "auth-initializer.tsx unused analytics identity")
    src = replace_exact(
        src,
        "import {\n"
        "  captureSignupSource,\n"
        "  identify as identifyAnalytics,\n"
        "  initAnalytics,\n"
        "} from \"../analytics\";\n",
        "import { captureSignupSource, identify as identifyAnalytics } from \"../analytics\";\n",
        "auth-initializer.tsx analytics imports"
    )
    src = replace_exact(
        src,
        "        if (cfg.posthog_key) {\n"
        "          initAnalytics({\n"
        "            key: cfg.posthog_key,\n"
        '            host: cfg.posthog_host || "",\n'
        "            appVersion: identity?.version,\n"
        "            environment: cfg.analytics_environment,\n"
        "          });\n"
        "        }\n",
        "",
        "auth-initializer.tsx PostHog initialization"
    )
    src = replace_exact(src, "  }, [identity?.version, qc]);", "  }, [qc]);", "auth-initializer.tsx analytics dependency")
    return src


def patch_auth_initializer_test(src: str) -> str:
    return replace_exact(
        src,
        "  initAnalytics: vi.fn(),\n",
        "",
        "auth-initializer.test.tsx initAnalytics mock"
    )


def patch_ai_traffic(src: str) -> str:
    start = src.index('function analyticsEnvironment(')
    end = src.index('\n/**\n * The PostHog capture for one visit.', start)
    block = src[start:end]
    if 'export function aiVisitPostHogConfig(env: Env)' not in block or 'env.POSTHOG_API_KEY' not in block:
        raise ValueError('ai-traffic/index.ts: unexpected PostHog config implementation')
    src = replace_exact(src, block, '''/** PostHog reporting is disabled in the privacy fork. */
export function aiVisitPostHogConfig(_env: Env): AiVisitPostHogConfig | null {
  return null;
}
''', 'ai-traffic/index.ts PostHog config')
    start = src.index('const POSTHOG_TIMEOUT_MS = 3000;')
    end = src.index('\n/**\n * Logs the visit', start)
    block = src[start:end]
    if 'await fetchImpl(' not in block or 'export async function sendAiVisitToPostHog(' not in block:
        raise ValueError('ai-traffic/index.ts: unexpected PostHog sender implementation')
    src = replace_exact(src, block, '''/** Retained as a no-op for compatibility with existing callers. */
export async function sendAiVisitToPostHog(
  _record: AiVisitRecord,
  _config: AiVisitPostHogConfig,
  _fetchImpl: typeof fetch = fetch,
): Promise<void> {
}
''', 'ai-traffic/index.ts PostHog sender')
    return replace_exact(src,
        ' * Logs the visit and, when PostHog is configured, sends it for retention.\n'
        ' * The send runs after the response through `waitUntil`, so it never adds\n'
        ' * latency to the request.\n',
        ' * Logs the visit locally without sending it to an analytics provider.\n',
        'ai-traffic/index.ts reporting comment')


def patch_ai_traffic_test(src: str) -> str:
    changes = [
        ('it("reads the same variables as the Go server",', 'it("does not enable reporting from environment variables",'),
        ('''expect(aiVisitPostHogConfig({ POSTHOG_API_KEY: " phc_test " })).toEqual({
      apiKey: "phc_test",
      host: "https://us.i.posthog.com",
      environment: "dev",
    });''', '''expect(aiVisitPostHogConfig({ POSTHOG_API_KEY: " phc_test " })).toBeNull();'''),
        (''').toEqual(config);
    expect(
      aiVisitPostHogConfig({ POSTHOG_API_KEY: "phc_test", ANALYTICS_ENVIRONMENT: "staging", APP_ENV: "production" })
        ?.environment,
    ).toBe("staging");''', ''').toBeNull();
    expect(
      aiVisitPostHogConfig({ POSTHOG_API_KEY: "phc_test", ANALYTICS_ENVIRONMENT: "staging", APP_ENV: "production" })
    ).toBeNull();'''),
        ('it("posts to the batch endpoint and never rejects",', 'it("never sends a request, even with an explicit configuration",'),
        ('''const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("https://eu.i.posthog.com/batch/");
    const body = JSON.parse(String(init?.body));
    expect(body.api_key).toBe("phc_test");
    expect(body.batch).toEqual([aiVisitPostHogEvent(record, "production")]);
    expect(String(init?.body)).not.toContain("secret");''', '''expect(fetchMock).not.toHaveBeenCalled();'''),
        ('it("hands the send to waitUntil only when PostHog is configured",', 'it("logs locally without sending even when PostHog is configured",'),
        ('''expect(waitUntil).toHaveBeenCalledWith(expect.any(Promise));
    expect(fetchMock).toHaveBeenCalledTimes(1);''', '''expect(waitUntil).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();'''),
    ]
    for old, new in changes:
        src = replace_exact(src, old, new, 'ai-traffic/index.test.ts')
    return src


def patch_frontend_analytics(src: str) -> str:
    for anchor in (
        'import posthog from "posthog-js";\n',
        "posthog.init(config.key, {",
        "posthog.captureException(error, withClientEventProperties(props));",
        'const SIGNUP_SOURCE_COOKIE = "multica_signup_source";',
        "export function captureSignupSource(): void {",
    ):
        if anchor not in src:
            raise ValueError(f"analytics/index.ts: expected anchor missing: {anchor.splitlines()[0]}")

    constants_start = src.index('const SIGNUP_SOURCE_COOKIE = "multica_signup_source";')
    constants_end = src.index("\nlet initialized = false;", constants_start)
    signup_constants = src[constants_start:constants_end].rstrip()
    signup_constants = replace_exact(
        signup_constants,
        "// JSON is worse than no attribution because PostHog can't parse it.",
        "// JSON is worse than no attribution because the backend can't parse it.",
        "analytics/index.ts signup attribution comment"
    )
    attribution_start = src.index("export function captureSignupSource(): void {")
    attribution = src[attribution_start:]

    prefix = '''/**
 * Frontend PostHog sending is disabled in this privacy fork.
 * The signup-source cookie remains because the first-party API consumes it for
 * local Prometheus labels; it is not sent to an analytics provider by this code.
 */
export const EVENT_SCHEMA_VERSION = 2;

'''
    suffix = '''

export interface AnalyticsConfig {
  key: string;
  host: string;
  appVersion?: string;
  environment?: string;
}

export type ClientType = "desktop" | "web";

export function detectClientType(): ClientType {
  if (typeof window === "undefined") return "web";
  const w = window as unknown as { electron?: unknown; desktopAPI?: unknown };
  if (w.electron || w.desktopAPI) return "desktop";
  if (typeof navigator !== "undefined" && /Electron/i.test(navigator.userAgent)) {
    return "desktop";
  }
  return "web";
}

export function initAnalytics(_config: AnalyticsConfig | null | undefined): boolean {
  return false;
}

export function identify(_userId: string, _userProperties?: Record<string, unknown>): void {}

export function resetAnalytics(): void {}

export interface CaptureEventOptions {
  sendInstantly?: boolean;
  onCaptured?: () => void;
}

export function captureEvent(
  _name: string,
  _props?: Record<string, unknown>,
  _options?: CaptureEventOptions,
): void {}

export function captureException(
  _error: unknown,
  _props?: Record<string, unknown>,
): void {}

export function setPersonProperties(_props: Record<string, unknown>): void {}

'''
    return prefix + signup_constants + suffix + attribution


def make_frontend_analytics_test() -> str:
    return '''import { afterEach, describe, expect, it, vi } from "vitest";
import {
  captureEvent,
  captureException,
  captureSignupSource,
  identify,
  initAnalytics,
  resetAnalytics,
  setPersonProperties,
} from "./index";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("privacy fork analytics", () => {
  it("does not initialize an external client even when configured", () => {
    expect(
      initAnalytics({ key: "configured", host: "https://analytics.example" }),
    ).toBe(false);
  });

  it("drops external reporting calls without invoking delivery callbacks", () => {
    const onCaptured = vi.fn();
    identify("user-1", { role: "member" });
    captureEvent("client_unresponsive", {}, { onCaptured });
    captureException(new Error("private detail"));
    setPersonProperties({ role: "member" });
    resetAnalytics();
    expect(onCaptured).not.toHaveBeenCalled();
  });

  it("keeps first-party signup attribution for local metrics", () => {
    vi.stubGlobal("window", {
      location: { search: "?utm_source=local-docs", origin: "https://selfhost.example" },
    });
    vi.stubGlobal("document", { referrer: "", cookie: "" });

    captureSignupSource();

    expect(document.cookie).toContain("multica_signup_source=");
  });
});
'''


def patch_env_example(src: str) -> str:
    start = src.index("# ==================== Anonymous Self-host Telemetry ====================\n")
    end = src.index("# Server-managed Qoder Cloud Agents connections require\n", start)
    return src[:start] + (
        "# ==================== Analytics (privacy fork) ====================\n"
        "# This source fork removes first-party deployment telemetry and the\n"
        "# PostHog sender from both the backend and browser/desktop clients.\n"
        "# These legacy variables do not re-enable analytics in this fork.\n"
        "DO_NOT_TRACK=\n"
        "POSTHOG_API_KEY=\n"
        "POSTHOG_HOST=https://us.i.posthog.com\n"
        "ANALYTICS_ENVIRONMENT=\n"
        "ANALYTICS_DISABLED=\n\n"
    ) + src[end:]


def patch_core_package(src: str) -> str:
    return replace_exact(
        src,
        '    "posthog-js": "catalog:",\n',
        "",
        "packages/core/package.json PostHog dependency"
    )


def patch_workspace_catalog(src: str) -> str:
    return replace_exact(
        src,
        "  posthog-js: ^1.176.1\n",
        "",
        "pnpm-workspace.yaml PostHog catalog entry"
    )


def patch_lockfile(src: str) -> str:
    src = replace_exact(
        src,
        "    posthog-js:\n"
        "      specifier: ^1.176.1\n"
        "      version: 1.369.3\n",
        "",
        "pnpm-lock.yaml PostHog catalog resolution"
    )
    src = replace_exact(
        src,
        "      posthog-js:\n"
        "        specifier: 'catalog:'\n"
        "        version: 1.369.3\n",
        "",
        "pnpm-lock.yaml core PostHog dependency"
    )
    src = replace_exact(
        src,
        "  '@posthog/core@1.25.2':\n"
        "    resolution: {integrity: sha512-h2FO7ut/BbfwpAXWpwdDHTzQgUo9ibDFEs6ZO+3cI3KPWQt5XwczK1OLAuPprcjm8T/jl0SH8jSFo5XdU4RbTg==}\n\n"
        "  '@posthog/types@1.369.3':\n"
        "    resolution: {integrity: sha512-Ywqvs4513PixR2TIA5O3GMEyK4F65uefwxPfsIUeHr9ruGylyXp00YJ4CEbp8U0DMzCkeF+LsMKVnHgN3pAXcA==}\n",
        "",
        "pnpm-lock.yaml PostHog package resolutions"
    )
    src = replace_exact(
        src,
        "  posthog-js@1.369.3:\n"
        "    resolution: {integrity: sha512-t4vk8mgkSdhIYr8YDRdLG45uJYH58MC7bPL83lKTEeDgoejyXbJ1/G77GZB/aWVQDST055GkgjQtUtK5DiYGkg==}\n",
        "",
        "pnpm-lock.yaml PostHog SDK package resolution"
    )
    src = replace_exact(
        src,
        "  '@posthog/core@1.25.2': {}\n\n"
        "  '@posthog/types@1.369.3': {}\n\n",
        "",
        "pnpm-lock.yaml PostHog snapshots"
    )
    return replace_exact(
        src,
        "  posthog-js@1.369.3:\n"
        "    dependencies:\n"
        "      '@opentelemetry/api': 1.9.1\n"
        "      '@opentelemetry/api-logs': 0.208.0\n"
        "      '@opentelemetry/exporter-logs-otlp-http': 0.208.0(@opentelemetry/api@1.9.1)\n"
        "      '@opentelemetry/resources': 2.7.0(@opentelemetry/api@1.9.1)\n"
        "      '@opentelemetry/sdk-logs': 0.208.0(@opentelemetry/api@1.9.1)\n"
        "      '@posthog/core': 1.25.2\n"
        "      '@posthog/types': 1.369.3\n"
        "      core-js: 3.49.0\n"
        "      dompurify: 3.4.0\n"
        "      fflate: 0.4.8\n"
        "      preact: 10.29.1\n"
        "      query-selector-shadow-dom: 1.0.1\n"
        "      web-vitals: 5.2.0\n",
        "",
        "pnpm-lock.yaml PostHog SDK snapshot"
    )


def patch_hosting(src: str) -> str:
    start = src.index('## Anonymous Deployment Telemetry\n')
    end = src.index('## Quick Install (Recommended)\n', start)
    return src[:start] + (
        '## Analytics egress — privacy fork\n\n'
        'This source fork removes the first-party `selfhosttelemetry` worker, the\n'
        'PostHog HTTP sender, and the browser/desktop `posthog-js` sender. AI-visit\n'
        'PostHog reporting is also disabled. The API does not expose a PostHog\n'
        'key to clients, and analytics environment\n'
        'variables cannot re-enable the removed senders. The first-party\n'
        'signup-source cookie remains for local Prometheus metrics. The database\n'
        'may retain legacy tables from earlier upstream migrations, and this change\n'
        'does not disable functional network traffic (Git, LLM APIs, email, and\n'
        'configured integrations). Optional Google Analytics is outside this scope.\n\n'
        'Build the backend **from this modified source** (`make selfhost-build`);\n'
        'prebuilt `:latest` GHCR images do not contain the privacy changes.\n\n'
    ) + src[end:]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repo', type=Path, required=True, help='path to cloned multica-ai/multica source')
    ap.add_argument('--apply', action='store_true', help='write changes (default: preview only)')
    args = ap.parse_args()
    root = args.repo.expanduser().resolve()
    git = subprocess.run(['git', 'rev-parse', '--show-toplevel', 'HEAD'], cwd=root,
                         text=True, capture_output=True, check=True)
    lines = git.stdout.splitlines()
    if len(lines) != 2 or Path(lines[0]).resolve() != root:
        raise SystemExit('Target must be the root of its own Git checkout.')
    if lines[1] != SUPPORTED_REVISION:
        raise SystemExit(f'Unsupported HEAD {lines[1]}; expected {SUPPORTED_REVISION}. '
                         'This script is version-specific and does not verify already-patched trees.')
    relative = [
        'server/cmd/server/main.go',
        'server/internal/analytics/client.go',
        'server/internal/analytics/client_test.go',
        'server/internal/handler/config.go',
        'server/internal/handler/config_test.go',
        'packages/core/analytics/index.ts',
        'packages/core/analytics/index.test.ts',
        'packages/core/ai-traffic/index.ts',
        'packages/core/ai-traffic/index.test.ts',
        'packages/core/platform/auth-initializer.tsx',
        'packages/core/platform/auth-initializer.test.tsx',
        'packages/core/package.json',
        'pnpm-workspace.yaml',
        'pnpm-lock.yaml',
        '.env.example',
        'SELF_HOSTING.md',
    ]
    for rel in relative:
        if (root / rel).resolve() != root / rel:
            raise SystemExit(f'Refusing symlinked target: {rel}')
        if not (root / rel).is_file():
            raise SystemExit(f'missing file: {root/rel}')
    firstparty = root / 'server/internal/selfhosttelemetry'
    sender = root / 'server/internal/analytics/posthog.go'
    if not firstparty.is_dir() or not sender.is_file():
        raise SystemExit('first-party directory or PostHog sender missing: upstream layout changed')
    old = {rel: (root/rel).read_text(encoding='utf-8') for rel in relative}
    for rel, expected in REPLACED_TEST_HASHES.items():
        if hashlib.sha256(old[rel].encode('utf-8')).hexdigest() != expected:
            raise SystemExit(f'Refusing to replace changed test file: {rel}')
    updates = {
        'server/cmd/server/main.go': patch_main(old['server/cmd/server/main.go']),
        'server/internal/analytics/client.go': patch_client(old['server/internal/analytics/client.go']),
        'server/internal/analytics/client_test.go': make_client_test(),
        'server/internal/handler/config.go': patch_handler_config(old['server/internal/handler/config.go']),
        'server/internal/handler/config_test.go': patch_handler_config_test(old['server/internal/handler/config_test.go']),
        'packages/core/analytics/index.ts': patch_frontend_analytics(old['packages/core/analytics/index.ts']),
        'packages/core/analytics/index.test.ts': make_frontend_analytics_test(),
        'packages/core/ai-traffic/index.ts': patch_ai_traffic(old['packages/core/ai-traffic/index.ts']),
        'packages/core/ai-traffic/index.test.ts': patch_ai_traffic_test(old['packages/core/ai-traffic/index.test.ts']),
        'packages/core/platform/auth-initializer.tsx': patch_auth_initializer(old['packages/core/platform/auth-initializer.tsx']),
        'packages/core/platform/auth-initializer.test.tsx': patch_auth_initializer_test(old['packages/core/platform/auth-initializer.test.tsx']),
        'packages/core/package.json': patch_core_package(old['packages/core/package.json']),
        'pnpm-workspace.yaml': patch_workspace_catalog(old['pnpm-workspace.yaml']),
        'pnpm-lock.yaml': patch_lockfile(old['pnpm-lock.yaml']),
        '.env.example': patch_env_example(old['.env.example']),
        'SELF_HOSTING.md': patch_hosting(old['SELF_HOSTING.md']),
    }

    # Fail closed if the source contains additional direct calls to the removed
    # implementations. Documentation and schema references are not Go call sites.
    ignored = {str(root / p) for p in updates}
    expected_go = {firstparty / name for name in (
        'client.go', 'client_test.go', 'collector.go', 'config.go', 'event.go',
        'event_test.go', 'postgres_test.go', 'store.go', 'worker.go', 'worker_test.go',
    )}
    if set(firstparty.rglob('*.go')) != expected_go:
        raise SystemExit('Unexpected first-party Go files; review before removal.')
    delete_go = sorted(expected_go) + [sender]
    if any(p.resolve() != p for p in delete_go):
        raise SystemExit('Refusing symlinked deletion target.')
    ignored.update(str(p) for p in delete_go)
    signatures = re.compile(r'\b(?:selfhosttelemetry|NewPostHogClient|PostHogConfig|PostHogClient|capturePayload|captureItem)\b')
    leftovers = []
    for path in root.rglob('*.go'):
        if str(path) in ignored:
            continue
        txt = path.read_text(encoding='utf-8', errors='replace')
        if signatures.search(txt):
            leftovers.append(str(path.relative_to(root)))
    if leftovers:
        raise SystemExit('Unreviewed Go references prevent safe removal:\n  '+ '\n  '.join(leftovers[:30]))

    frontend_sender = re.compile(r'(?m)^\s*import\b.*(?:from\s+["\']posthog-js["\']|\(\s*["\']posthog-js["\'])')
    frontend_leftovers = []
    for pattern in ('*.ts', '*.tsx', '*.js', '*.jsx'):
        for path in root.rglob(pattern):
            if str(path) in {str(root / p) for p in updates}:
                continue
            txt = path.read_text(encoding='utf-8', errors='replace')
            if frontend_sender.search(txt):
                frontend_leftovers.append(str(path.relative_to(root)))
    if frontend_leftovers:
        raise SystemExit('Unreviewed frontend analytics senders prevent safe removal:\n  '+ '\n  '.join(frontend_leftovers[:30]))

    # The bulk delete is intentionally constrained to the known analytics
    # package and only .go files. Leave non-source documentation in place.
    print('Files to update:')
    for rel in updates:
        print('  M', rel)
    print('Files to delete:')
    for p in sorted(delete_go):
        print('  D', p.relative_to(root))
    print('\nDiff of modified files:')
    for rel in updates:
        lines = list(difflib.unified_diff(old[rel].splitlines(keepends=True), updates[rel].splitlines(keepends=True),
            fromfile='a/'+rel, tofile='b/'+rel))
        sys.stdout.writelines(lines[:250])
        if len(lines) > 250:
            print(f'... ({len(lines) - 250} more diff lines)')
    if not args.apply:
        print('\nPREVIEW ONLY. Pass --apply after reviewing the above changes.')
        return 0

    # Avoid overwriting locally edited files; run on a clean clone/branch.
    status = subprocess.run(['git','status','--porcelain','--','server/cmd/server/main.go',
         'server/internal/analytics','server/internal/selfhosttelemetry','server/internal/handler/config.go',
         'server/internal/handler/config_test.go','packages/core/analytics','packages/core/ai-traffic','packages/core/platform/auth-initializer.tsx',
         'packages/core/platform/auth-initializer.test.tsx','packages/core/package.json','pnpm-workspace.yaml',
         'pnpm-lock.yaml','.env.example','SELF_HOSTING.md'],
         cwd=root, text=True, capture_output=True, check=True)
    if status.stdout.strip():
        raise SystemExit('Refusing to overwrite existing edits to targeted paths:\n'+status.stdout)
    for rel, updated in updates.items():
        (root/rel).write_text(updated,encoding='utf-8')
    for p in delete_go:
        p.unlink()
    empty_dirs = sorted(firstparty.rglob('*'),reverse=True)
    for p in empty_dirs:
        if p.is_dir() and not any(p.iterdir()):
            p.rmdir()
    if firstparty.exists() and not any(firstparty.iterdir()):
        firstparty.rmdir()
    print('\nApplied. Run: cd server && gofmt -w cmd/server/main.go internal/analytics/client.go internal/analytics/client_test.go internal/handler/config.go internal/handler/config_test.go')
    print('Run: pnpm --filter @multica/core test -- analytics/index.test.ts ai-traffic/index.test.ts platform/auth-initializer.test.tsx')
    print('Then rebuild your custom backend and frontend images (e.g. make selfhost-build).')
    print('Do NOT deploy the unmodified upstream GHCR image.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except ValueError as e:
        print('PATCH NOT APPLIED:',e,file=sys.stderr)
        sys.exit(2)
