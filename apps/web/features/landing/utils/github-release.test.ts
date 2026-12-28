// @vitest-environment node
import { afterEach, expect, it, vi } from "vitest";
import { fetchLatestRelease } from "./github-release";

afterEach(() => vi.unstubAllGlobals());

it("does not query upstream releases", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  await expect(fetchLatestRelease()).resolves.toEqual({ version: null, publishedAt: null, htmlUrl: null, assets: {}, sizes: {} });
  expect(fetch).not.toHaveBeenCalled();
});
