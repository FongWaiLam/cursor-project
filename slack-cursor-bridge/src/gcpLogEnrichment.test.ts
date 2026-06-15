import { describe, expect, it } from "vitest";
import {
  buildLoggingFilter,
  buildLogsExplorerUrl,
  decodeSlackHtmlEntities,
  extractKeywordsForLogFilter,
  extractLatestMonitoringLineIso,
  extractProjectIdsFromText,
  isLikelyGoogleCloudMonitoringPrompt,
  slackMessageTsToDate,
} from "./gcpLogEnrichment.js";

describe("decodeSlackHtmlEntities", () => {
  it("decodes ampersands in URLs", () => {
    expect(decodeSlackHtmlEntities("project=hktvmall-koc-nonprod&amp;utm=1")).toBe(
      "project=hktvmall-koc-nonprod&utm=1"
    );
  });
});

describe("extractProjectIdsFromText", () => {
  it("reads project query params after HTML decode", () => {
    const t =
      "https://console.cloud.google.com/errors/detail/X?project=hktvmall-koc-nonprod&amp;time=1";
    expect(extractProjectIdsFromText(t)).toEqual(["hktvmall-koc-nonprod"]);
  });
});

describe("isLikelyGoogleCloudMonitoringPrompt", () => {
  it("detects Monitoring and Error Reporting URLs", () => {
    expect(isLikelyGoogleCloudMonitoringPrompt("Google Cloud Monitoring: *New error*")).toBe(true);
    expect(isLikelyGoogleCloudMonitoringPrompt("see console.cloud.google.com/errors/detail")).toBe(
      true
    );
    expect(isLikelyGoogleCloudMonitoringPrompt("hello world")).toBe(false);
  });
});

describe("buildLoggingFilter", () => {
  it("combines timestamp bounds with keyword =~ clauses", () => {
    const center = new Date("2026-05-12T08:00:00.000Z");
    const f = buildLoggingFilter(center, 5, "hktv-koc-backend-mongo-deployment-7b4f9c978b User H9372005ABC");
    expect(f).toContain('timestamp>="2026-05-12T07:55:00.000Z"');
    expect(f).toContain('timestamp<="2026-05-12T08:05:00.000Z"');
    expect(f).toContain("textPayload=~");
    expect(f).toContain("hktv-koc-backend-mongo-deployment-7b4f9c978b");
  });
});

describe("buildLogsExplorerUrl", () => {
  it("URL-encodes the filter and appends project", () => {
    const u = buildLogsExplorerUrl("my-proj", 'timestamp>="2026-01-01T00:00:00Z"');
    expect(u).toContain("console.cloud.google.com/logs/query");
    expect(u).toContain("project=my-proj");
    expect(u).toContain(encodeURIComponent('timestamp>="2026-01-01T00:00:00Z"'));
  });
});

describe("extractLatestMonitoringLineIso", () => {
  it("returns the last Monitoring line timestamp", () => {
    const text = `
- [2026-05-11T01:00:00.000Z] Google Cloud Monitoring: a
- [2026-05-12T06:34:01.627Z] IT - Adriane Lam: ping
- [2026-05-12T08:00:00.000Z] Google Cloud Monitoring: b
`;
    expect(extractLatestMonitoringLineIso(text)).toBe("2026-05-12T08:00:00.000Z");
  });
});

describe("slackMessageTsToDate", () => {
  it("converts Slack ts to Date", () => {
    const d = slackMessageTsToDate("1747040000.123456");
    expect(d.getTime()).toBeGreaterThan(1e12);
  });
});

describe("extractKeywordsForLogFilter", () => {
  it("strips URLs and Slack links", () => {
    const k = extractKeywordsForLogFilter(
      'See <https://x.com/a|link> and *New error in prod* pod-name-abc123extra'
    );
    expect(k.some((x) => x.includes("pod-name-abc123extra") || x.includes("error"))).toBe(true);
  });
});
