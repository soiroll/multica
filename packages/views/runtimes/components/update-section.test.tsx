// @vitest-environment jsdom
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
