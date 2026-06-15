import type { PromptSurface } from "./promptPolicy.js";

const SCHEMA = "slack-cursor-bridge.workflow/v1" as const;

export type BridgeWorkflowEventType =
  | "inbound"
  | "parse_error"
  | "path_error"
  | "context_error"
  | "agent_ok"
  | "agent_fail";

export type BridgeWorkflowPayload = {
  schema: typeof SCHEMA;
  type: BridgeWorkflowEventType;
  ts: string;
  channel: string;
  user: string;
  thread_ts: string;
  prompt_message_ts: string;
  surface: PromptSurface;
  agent_backend?: "sdk" | "cli";
  workspace?: string;
  /** Human-readable error or status detail (no full agent stdout/stderr). */
  error?: string;
  exit_code?: number | null;
  log_file?: string;
  blocked?: boolean;
  context_read_failed_reason?: string;
};

type WebhookEnvConfig = {
  url: string | undefined;
  secret: string | undefined;
  timeoutMs: number;
};

export function readBridgeWebhookEnv(): WebhookEnvConfig {
  const url = process.env.BRIDGE_WEBHOOK_URL?.trim();
  const secret = process.env.BRIDGE_WEBHOOK_SECRET?.trim();
  const raw = process.env.BRIDGE_WEBHOOK_TIMEOUT_MS?.trim();
  const parsed = raw ? parseInt(raw, 10) : 10_000;
  const timeoutMs = Number.isFinite(parsed) && parsed > 0 ? parsed : 10_000;
  return { url: url || undefined, secret: secret || undefined, timeoutMs };
}

export function buildBridgeWorkflowPayload(
  base: Omit<BridgeWorkflowPayload, "schema" | "ts">
): BridgeWorkflowPayload {
  return {
    schema: SCHEMA,
    ts: new Date().toISOString(),
    ...base,
  };
}

async function postJson(
  url: string,
  secret: string | undefined,
  timeoutMs: number,
  json: string,
  logError?: (message: string, err?: unknown) => void
): Promise<void> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "User-Agent": "slack-cursor-bridge/1.0",
  };
  if (secret) {
    headers.Authorization = `Bearer ${secret}`;
  }
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const res = await fetch(url, { method: "POST", headers, body: json, signal: ac.signal });
    if (!res.ok) {
      const snippet = await res.text().catch(() => "");
      throw new Error(
        `BRIDGE_WEBHOOK_URL returned ${res.status}${snippet ? `: ${snippet.slice(0, 200)}` : ""}`
      );
    }
  } catch (e) {
    logError?.("Bridge workflow webhook failed", e);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Fire-and-forget POST of a JSON event to `BRIDGE_WEBHOOK_URL` when set.
 * Does not throw; failures are optionally logged.
 */
export function enqueueBridgeWorkflowEvent(
  partial: Omit<BridgeWorkflowPayload, "schema" | "ts">,
  logError?: (message: string, err?: unknown) => void
): void {
  const { url, secret, timeoutMs } = readBridgeWebhookEnv();
  if (!url) {
    return;
  }
  const body = buildBridgeWorkflowPayload(partial);
  const json = JSON.stringify(body);
  setImmediate(() => {
    void postJson(url, secret, timeoutMs, json, logError);
  });
}
