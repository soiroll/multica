import { afterEach, describe, expect, it, vi } from "vitest";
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
