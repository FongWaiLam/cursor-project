import { App, LogLevel } from "@slack/bolt";
import dotenv from "dotenv";
import path from "node:path";
import {
  loadWorkspacesMap,
  parseSlackMessage,
  resolveWorkspacePath,
  stripSlackMentions,
  buildAgentPrompt,
} from "./parseRequest.js";
import { parseAllowlistRoots } from "./validatePath.js";
import { runAgentCli, formatSlackExcerpt } from "./runAgent.js";
import { appendAuditLine, hashPrompt } from "./auditLog.js";
import { withWorkspaceLock } from "./queue.js";
import { addOutcomeReaction } from "./slackReactions.js";

dotenv.config();

function parseIdList(s: string | undefined): string[] {
  if (!s?.trim()) {
    return [];
  }
  return s
    .split(/[,;\s]+/)
    .map((x) => x.trim())
    .filter(Boolean);
}

const allowedUserIds = parseIdList(process.env.ALLOWED_SLACK_USER_IDS);
const allowedChannelIds = parseIdList(process.env.ALLOWED_SLACK_CHANNEL_IDS);
const allowlistRoots = parseAllowlistRoots(process.env.ALLOWLIST_ROOTS);
const workspacesPath = process.env.WORKSPACES_JSON;
const auditPath =
  process.env.AUDIT_LOG_FILE ??
  path.join(process.cwd(), ".cursor-bridge", "audit.log");
const logDir = process.env.BRIDGE_LOG_DIR ?? path.join(process.cwd(), ".cursor-bridge", "agent-logs");
const agentCommand = process.env.CURSOR_AGENT_CMD;
const timeoutMs = Math.max(0, parseInt(process.env.AGENT_TIMEOUT_MS ?? "0", 10) || 0);
const appLogLevel = (process.env.SLACK_LOG_LEVEL as keyof typeof LogLevel) ?? "INFO";
const defaultWorkspace = process.env.BRIDGE_DEFAULT_WORKSPACE;

/**
 * `AGENT_MODEL` / `CURSOR_AGENT_MODEL` — passed to `agent --model`. Default: `auto` (Cursor’s automatic / cost-aware selection). Set to `none` or `-` to omit the flag and use the CLI’s default.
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
});

function isUserAllowed(slackUserId: string | undefined): boolean {
  if (!slackUserId) {
    return false;
  }
  if (allowedUserIds.length === 0) {
    return false;
  }
  return allowedUserIds.includes(slackUserId);
}

function isChannelAllowed(channel: string | undefined): boolean {
  if (!channel) {
    return false;
  }
  if (allowedChannelIds.length === 0) {
    return true;
  }
  return allowedChannelIds.includes(channel);
}

app.event("app_mention", async ({ event, client, logger }) => {
  if (event.type !== "app_mention" || "subtype" in event) {
    return;
  }
  const threadTs = event.thread_ts ?? event.ts;
  /** The user’s @mention line that contains the request text — used for pass/fail reactions. */
  const promptMessageTs = event.ts;
  if (!isChannelAllowed(event.channel) || !isUserAllowed(event.user)) {
    await client.chat
      .postMessage({
        channel: event.channel,
        thread_ts: threadTs,
        text: "⛔ You are not allowed to use this bridge, or the channel is not on the allowlist. Set `ALLOWED_SLACK_USER_IDS` (and optionally `ALLOWED_SLACK_CHANNEL_IDS`) in the bridge `.env`.",
      })
      .catch((e) => logger.error(e));
    return;
  }

  const rawText = (event as { text?: string }).text ?? "";
  const text = stripSlackMentions(rawText);

  const agentModel = getAgentModelForSpawn();
  const modelLabel = agentModel ?? "default";
  try {
    await client.chat.postMessage({
      channel: event.channel,
      thread_ts: threadTs,
      text: `⏳ *Got it* — starting local \`agent\` (model: \`${modelLabel}\`)…`,
    });
  } catch (e) {
    logger.error(e);
  }

  const workspaces = loadWorkspacesMap(workspacesPath);
  const parsed = parseSlackMessage(text, { defaultWorkspace });
  if (!parsed.ok) {
    await client.chat
      .postMessage({
        channel: event.channel,
        thread_ts: threadTs,
        text: `❌ *Parse error:* ${parsed.error}`,
      })
      .catch((e) => logger.error(e));
    await addOutcomeReaction(client, event.channel, promptMessageTs, false);
    return;
  }

  const { result } = resolveWorkspacePath(parsed, allowlistRoots, workspaces);
  if (!result.ok) {
    await client.chat
      .postMessage({
        channel: event.channel,
        thread_ts: threadTs,
        text: `❌ *Path error:* ${result.error}`,
      })
      .catch((e) => logger.error(e));
    await addOutcomeReaction(client, event.channel, promptMessageTs, false);
    return;
  }

  const workspace = result.resolved;
  const agentInput = buildAgentPrompt(parsed, parsed.prompt);
  const userId = event.user!;

  appendAuditLine(auditPath, {
    slackUser: userId,
    workspace,
    promptHash: hashPrompt(agentInput),
  });

  setImmediate(() => {
    void (async () => {
      const r = await withWorkspaceLock(workspace, () =>
        runAgentCli(workspace, agentInput, {
          command: agentCommand,
          timeoutMs,
          logDir,
          model: agentModel,
        })
      );
      if (r && typeof r === "object" && "blocked" in r && (r as { blocked: boolean }).blocked) {
        const msg = (r as { message: string }).message;
        await client.chat
          .postMessage({
            channel: event.channel,
            thread_ts: threadTs,
            text: `😢 *Skipped* — ${msg}`,
          })
          .catch((e) => logger.error(e));
        await addOutcomeReaction(client, event.channel, promptMessageTs, false);
        return;
      }
      const out = r as Awaited<ReturnType<typeof runAgentCli>>;
      const ok = out.exitCode === 0;
      const lead = ok
        ? "🎉 *Agent finished!* (exit 0)\n"
        : "💥 *Agent run finished with an error* (see stderr / log).\n";
      const body =
        lead + formatSlackExcerpt(out) + (out.logFile ? `\n\n📎 _log:_ \`${out.logFile}\`` : "");
      await client.chat
        .postMessage({
          channel: event.channel,
          thread_ts: threadTs,
          text: body,
        })
        .catch((e) => logger.error(e));
      await addOutcomeReaction(client, event.channel, promptMessageTs, ok);
    })();
  });
});

(async () => {
  const port = parseInt(process.env.PORT ?? "0", 10) || 0;
  await app.start(port);
  // eslint-disable-next-line no-console
  console.log("Slack Cursor bridge is running (Socket Mode).");
})().catch((e) => {
  // eslint-disable-next-line no-console
  console.error(e);
  process.exit(1);
});
