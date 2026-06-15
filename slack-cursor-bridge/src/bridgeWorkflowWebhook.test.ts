import { describe, it, expect, vi, afterEach } from "vitest";
import {
  buildBridgeWorkflowPayload,
  readBridgeWebhookEnv,
  enqueueBridgeWorkflowEvent,
} from "./bridgeWorkflowWebhook.js";

describe("buildBridgeWorkflowPayload", () => {
  it("sets schema and ISO ts", () => {
    const p = buildBridgeWorkflowPayload({
      type: "inbound",
      channel: "C1",
      user: "U1",
      thread_ts: "1.0",
      prompt_message_ts: "1.0",
      surface: "channel_mention",
    });
    expect(p.schema).toBe("slack-cursor-bridge.workflow/v1");
    expect(p.type).toBe("inbound");
    expect(p.ts).toMatch(/^\d{4}-\d{2}-\d{2}T/);
  });
});

describe("readBridgeWebhookEnv", () => {
  afterEach(() => {
    delete process.env.BRIDGE_WEBHOOK_URL;
    delete process.env.BRIDGE_WEBHOOK_SECRET;
    delete process.env.BRIDGE_WEBHOOK_TIMEOUT_MS;
  });

  it("returns undefined url when unset", () => {
    delete process.env.BRIDGE_WEBHOOK_URL;
    expect(readBridgeWebhookEnv().url).toBeUndefined();
  });

  it("parses timeout with fallback", () => {
    process.env.BRIDGE_WEBHOOK_URL = "https://x";
    process.env.BRIDGE_WEBHOOK_TIMEOUT_MS = "0";
    expect(readBridgeWebhookEnv().timeoutMs).toBe(10_000);
    process.env.BRIDGE_WEBHOOK_TIMEOUT_MS = "5000";
    expect(readBridgeWebhookEnv().timeoutMs).toBe(5000);
  });
});

describe("enqueueBridgeWorkflowEvent", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    delete process.env.BRIDGE_WEBHOOK_URL;
    delete process.env.BRIDGE_WEBHOOK_SECRET;
    vi.restoreAllMocks();
  });

  it("does not call fetch when BRIDGE_WEBHOOK_URL is unset", async () => {
    delete process.env.BRIDGE_WEBHOOK_URL;
    const fetchSpy = vi.fn();
    globalThis.fetch = fetchSpy;
    enqueueBridgeWorkflowEvent(
      {
        type: "inbound",
        channel: "C1",
        user: "U1",
        thread_ts: "t",
        prompt_message_ts: "p",
        surface: "dm_plain",
      },
      () => {}
    );
    await new Promise<void>((resolve) => setImmediate(resolve));
    await new Promise<void>((r) => setTimeout(r, 25));
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("POSTs JSON with optional bearer when URL is set", async () => {
    process.env.BRIDGE_WEBHOOK_URL = "https://example.com/hook";
    process.env.BRIDGE_WEBHOOK_SECRET = "s3cr3t";
    const fetchSpy = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => "",
    });
    globalThis.fetch = fetchSpy as typeof fetch;

    enqueueBridgeWorkflowEvent(
      {
        type: "parse_error",
        channel: "C1",
        user: "U1",
        thread_ts: "t",
        prompt_message_ts: "p",
        surface: "dm_plain",
        error: "bad",
      },
      () => {}
    );

    await new Promise<void>((resolve) => setImmediate(resolve));
    for (let i = 0; i < 50 && fetchSpy.mock.calls.length === 0; i++) {
      await new Promise<void>((r) => setTimeout(r, 20));
    }

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy.mock.calls[0][0]).toBe("https://example.com/hook");
    const init = fetchSpy.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe("POST");
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer s3cr3t");
    const body = JSON.parse(init.body as string);
    expect(body.type).toBe("parse_error");
    expect(body.error).toBe("bad");
    expect(body.schema).toBe("slack-cursor-bridge.workflow/v1");
  });
});
