import { App, LogLevel } from "@slack/bolt";
import dotenv from "dotenv";
import path from "node:path";
import { parseAllowlistRoots } from "./validatePath.js";
import { handleBridgeInbound } from "./slackInbound.js";

dotenv.config();

/** Normalize Slack ids from `.env` (trim, strip wrapping quotes, uppercase for reliable matching). */
function parseIdList(s: string | undefined): string[] {
  if (!s?.trim()) {
    return [];
  }
  const normalize = (x: string) => {
    let t = x.trim();
    if (
      (t.startsWith("\"") && t.endsWith("\"")) ||
      (t.startsWith("'") && t.endsWith("'"))
    ) {
      t = t.slice(1, -1).trim();
    }
    return t.toUpperCase();
  };
  return s
    .split(/[,;\s]+/)
    .map(normalize)
    .filter(Boolean);
}

const allowedUserIds = parseIdList(process.env.ALLOWED_SLACK_USER_IDS);
const allowedChannelIds = parseIdList(process.env.ALLOWED_SLACK_CHANNEL_IDS);
/** Opt-in: `C…` / `G…` ids where **plain** channel messages (no @bot) invoke the bridge. Empty = disabled. */
const plainMessageChannelIds = parseIdList(process.env.BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS);
const allowlistRoots = parseAllowlistRoots(process.env.ALLOWLIST_ROOTS);
const workspacesPath = process.env.WORKSPACES_JSON;
const auditPath =
  process.env.AUDIT_LOG_FILE ?? path.join(process.cwd(), ".cursor-bridge", "audit.log");
const logDir = process.env.BRIDGE_LOG_DIR ?? path.join(process.cwd(), ".cursor-bridge", "agent-logs");
const agentCommand = process.env.CURSOR_AGENT_CMD;
const timeoutMs = Math.max(0, parseInt(process.env.AGENT_TIMEOUT_MS ?? "0", 10) || 0);
const appLogLevel = (process.env.SLACK_LOG_LEVEL as keyof typeof LogLevel) ?? "INFO";
const defaultWorkspace = process.env.BRIDGE_DEFAULT_WORKSPACE;

function getAgentBackend(): "sdk" | "cli" {
  const v = (process.env.BRIDGE_AGENT_BACKEND ?? "sdk").trim().toLowerCase();
  if (v === "cli" || v === "cursor-cli" || v === "agent") {
    return "cli";
  }
  return "sdk";
}

const agentBackend = getAgentBackend();
const cursorApiKey = process.env.CURSOR_API_KEY?.trim();

/**
 * `AGENT_MODEL` / `CURSOR_AGENT_MODEL` — for **CLI**, passed to `agent --model` (default `auto`). For **SDK**, the bridge maps `auto`/empty to `default`; set a concrete id to pin a model.
 */
function getAgentModelForSpawn(): string | undefined {
  const v = process.env.AGENT_MODEL ?? process.env.CURSOR_AGENT_MODEL;
  if (v === undefined) {
    return "auto";
  }
  const t = v.trim();
  if (t === "" || t === "-" || t.toLowerCase() === "none") {
    return undefined;
  }
  return t;
}

const token = process.env.SLACK_BOT_TOKEN;
const signingSecret = process.env.SLACK_SIGNING_SECRET;
const appToken = process.env.SLACK_APP_TOKEN;

if (agentBackend === "sdk" && !cursorApiKey) {
  // eslint-disable-next-line no-console
  console.error(
    "BRIDGE_AGENT_BACKEND is sdk (default) but CURSOR_API_KEY is not set. Add CURSOR_API_KEY to `.env` (see https://cursor.com/dashboard/cloud-agents), or set BRIDGE_AGENT_BACKEND=cli to use the `agent` CLI only."
  );
  process.exit(1);
}

if (!token || !signingSecret || !appToken) {
  // eslint-disable-next-line no-console
  console.error(
    "Set SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, and SLACK_APP_TOKEN in the environment (see .env.example)."
  );
  process.exit(1);
}

const app = new App({
  token,
  signingSecret,
  socketMode: true,
  appToken,
  logLevel: LogLevel[appLogLevel] ?? LogLevel.INFO,
  ignoreSelf: true,
});

/** Avoid double runs when a DM contains an @mention (Slack may deliver both `app_mention` and `message`). */
let cachedBotUserId: string | undefined;

async function getBotUserId(client: typeof app.client): Promise<string | undefined> {
  if (cachedBotUserId) {
    return cachedBotUserId;
  }
  try {
    const r = await client.auth.test();
    cachedBotUserId = r.user_id as string | undefined;
    return cachedBotUserId;
  } catch {
    return undefined;
  }
}

function getSlackApiErrorMessage(e: unknown): string {
  if (!e || typeof e !== "object") {
    return "unknown error";
  }
  const maybe = e as {
    data?: { error?: string };
    message?: string;
    code?: string;
  };
  return maybe.data?.error ?? maybe.code ?? maybe.message ?? "unknown error";
}

const IGNORED_MESSAGE_SUBTYPES = new Set([
  "bot_message",
  "message_changed",
  "message_deleted",
  "channel_join",
  "channel_leave",
  "channel_topic",
  "channel_purpose",
  "channel_archive",
  "channel_unarchive",
  "channel_name",
  "channel_posting_permissions",
  "pinned_item",
  "unpinned_item",
  "ekm_access_denied",
]);

function passesPlainMessageSafety(event: {
  type: string;
  subtype?: string;
  bot_id?: string;
}): boolean {
  if (event.type !== "message") {
    return false;
  }
  if (event.bot_id) {
    return false;
  }
  if (event.subtype && IGNORED_MESSAGE_SUBTYPES.has(event.subtype)) {
    return false;
  }
  return true;
}

function isDmOrMpimPlainMessageSurface(event: {
  type: string;
  channel: string;
  subtype?: string;
  channel_type?: string;
  bot_id?: string;
}): boolean {
  if (!passesPlainMessageSafety(event)) {
    return false;
  }
  const ct = event.channel_type;
  if (ct === "im" || ct === "mpim") {
    return true;
  }
  // 1:1 DMs use `D…` IDs; `channel_type` is usually present but keep a safe fallback.
  if (event.channel.startsWith("D")) {
    return true;
  }
  // Do not treat `G…` as group DM without `channel_type: mpim` — that would match private channels.
  return false;
}

/**
 * Public / private **workspace** channel (not IM/mpim). Used only when the channel id is in
 * `BRIDGE_PLAIN_MESSAGE_CHANNEL_IDS`.
 */
function isWorkspaceChannelPlainMessageSurface(event: {
  type: string;
  channel: string;
  subtype?: string;
  channel_type?: string;
  bot_id?: string;
}): boolean {
  if (!passesPlainMessageSafety(event)) {
    return false;
  }
  if (isDmOrMpimPlainMessageSurface(event)) {
    return false;
  }
  const ct = event.channel_type;
  if (ct === "channel" || ct === "group") {
    return true;
  }
  // When `channel_type` is missing, restrict to common public/private channel id prefixes.
  return event.channel.startsWith("C") || event.channel.startsWith("G");
}

function bridgeDeps(client: typeof app.client, logger: (typeof app)["logger"]) {
  return {
    client,
    logger,
    allowedUserIds,
    allowedChannelIds,
    allowlistRoots,
    workspacesPath,
    auditPath,
    logDir,
    agentCommand,
    agentBackend,
    cursorApiKey: cursorApiKey || undefined,
    timeoutMs,
    defaultWorkspace,
    agentModel: getAgentModelForSpawn(),
    getSlackApiErrorMessage,
  };
}

app.event("app_mention", async ({ event, client, logger }) => {
  if (event.type !== "app_mention" || "subtype" in event) {
    return;
  }
  const threadTs = event.thread_ts ?? event.ts;
  const promptMessageTs = event.ts;
  const rawText = (event as { text?: string }).text ?? "";
  await handleBridgeInbound({
    ...bridgeDeps(client, logger),
    channel: event.channel,
    user: event.user!,
    threadTs,
    promptMessageTs,
    rawText,
    surface: "channel_mention",
    channelType: (event as { channel_type?: string }).channel_type,
  });
});

app.event("message", async ({ event, client, logger }) => {
  if (event.type !== "message") {
    return;
  }
  const ev = event as {
    type: string;
    channel: string;
    user?: string;
    text?: string;
    ts: string;
    thread_ts?: string;
    subtype?: string;
    channel_type?: string;
    bot_id?: string;
  };
  const rawText = ev.text ?? "";
  if (!rawText.trim()) {
    return;
  }
  if (!ev.user) {
    return;
  }
  const botId = await getBotUserId(client);
  if (botId && rawText.includes(`<@${botId}>`)) {
    return;
  }
  if (isDmOrMpimPlainMessageSurface(ev)) {
    const threadTs = ev.thread_ts ?? ev.ts;
    const promptMessageTs = ev.ts;
    await handleBridgeInbound({
      ...bridgeDeps(client, logger),
      channel: ev.channel,
      user: ev.user,
      threadTs,
      promptMessageTs,
      rawText,
      surface: "dm_plain",
      channelType: ev.channel_type,
    });
    return;
  }
  const channelIdUpper = ev.channel?.trim().toUpperCase() ?? "";
  if (
    plainMessageChannelIds.length > 0 &&
    channelIdUpper &&
    plainMessageChannelIds.includes(channelIdUpper) &&
    isWorkspaceChannelPlainMessageSurface(ev)
  ) {
    const threadTs = ev.thread_ts ?? ev.ts;
    const promptMessageTs = ev.ts;
    await handleBridgeInbound({
      ...bridgeDeps(client, logger),
      channel: ev.channel,
      user: ev.user,
      threadTs,
      promptMessageTs,
      rawText,
      surface: "channel_plain",
      channelType: ev.channel_type,
    });
  }
});

(async () => {
  const port = parseInt(process.env.PORT ?? "0", 10) || 0;
  await app.start(port);
  // eslint-disable-next-line no-console
  console.log("Slack Cursor bridge is running (Socket Mode).");
  if (plainMessageChannelIds.length > 0) {
    // eslint-disable-next-line no-console
    console.log(
      `Plain-message channel triggers: ${plainMessageChannelIds.length} id(s): ${plainMessageChannelIds.join(", ")}. Ensure Slack bot events include message.channels / message.groups, and the bot is invited to those channels.`
    );
  }
})().catch((e) => {
  // eslint-disable-next-line no-console
  console.error(e);
  process.exit(1);
});
