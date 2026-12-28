import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { GoogleAnalytics } from "./google-analytics";

it("never loads GA even with a configured measurement ID", () => {
  render(<GoogleAnalytics measurementId="G-TEST1234" />);
  expect(document.querySelectorAll('script[src*="googletagmanager.com"]')).toHaveLength(0);
  expect((window as unknown as Record<string, unknown>).gtag).toBeUndefined();
});
