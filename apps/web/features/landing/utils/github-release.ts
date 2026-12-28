import type { DownloadAssets, DownloadSizes } from "./parse-release-assets";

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
