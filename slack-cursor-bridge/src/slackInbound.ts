import type { WebClient } from "@slack/web-api";
import {
  loadWorkspacesMap,
  parseSlackMessage,
  resolveWorkspacePath,
  stripSlackMentions,
  buildAgentPrompt,
} from "./parseRequest.js";
import { runAgentCli, formatSlackChatMessage, type RunAgentResult } from "./runAgent.js";
import { runAgentSdk, mapAgentModelForSdk } from "./runAgentSdk.js";
import { appendAuditLine, hashPrompt } from "./auditLog.js";
import { withWorkspaceLock } from "./queue.js";
import { addOutcomeReaction } from "./slackReactions.js";
import {
  maybeBuildContextBlock,
  shouldCollectContext,
  historyScopeHintForChannel,
  attachSlackContextToUserPrompt,
} from "./slackContext.js";
import {
  applyAgentPromptPolicies,
  SLACK_AGENT_REPLY_STYLE,
  type PromptSurface,
} from "./promptPolicy.js";
import { logFullAgentPrompt } from "./debugPrompt.js";
import { enqueueBridgeWorkflowEvent } from "./bridgeWorkflowWebhook.js";
import { maybeAppendGcpMonitoringLogSummary } from "./gcpLogEnrichment.js";

export type InboundSurface = PromptSurface;

export type BridgeLogger = {
  error: (e: unknown) => void;
  warn: (msg: string) => void;
  debug: (e: unknown) => void;
};

export type BridgeInboundDeps = {
  client: WebClient;
  logger: BridgeLogger;
  channel: string;
  user: string;
  threadTs: string;
  /** Message ts used for pass/fail reactions (the user’s prompt line). */
  promptMessageTs: string;
  rawText: string;
  surface: InboundSurface;
  /** From Slack when present (improves scope hints). */
  channelType?: string;
  allowedUserIds: string[];
  allowedChannelIds: string[];
  allowlistRoots: string[];
  workspacesPath: string | undefined;
  auditPath: string;
  logDir: string;
  agentCommand: string | undefined;
  /** `sdk` (default): `@cursor/sdk` local agent. `cli`: spawn `agent -p`. */
  agentBackend: "sdk" | "cli";
  /** Optional override; SDK falls back to `process.env.CURSOR_API_KEY`. */
  cursorApiKey: string | undefined;
  timeoutMs: number;
  defaultWorkspace: string | undefined;
  agentModel: string | undefined;
  getSlackApiErrorMessage: (e: unknown) => string;
};

function isUserAllowed(slackUserId: string | undefined, allowedUserIds: string[]): boolean {
  if (!slackUserId) {
    return false;
  }
  if (allowedUserIds.length === 0) {
    return false;
  }
  return allowedUserIds.includes(slackUserId.trim().toUpperCase());
}

function isChannelAllowed(channel: string | undefined, allowedChannelIds: string[]): boolean {
  if (!channel) {
    return false;
  }
  if (allowedChannelIds.length === 0) {
    return true;
  }
  return allowedChannelIds.includes(channel.trim().toUpperCase());
}

export async function handleBridgeInbound(deps: BridgeInboundDeps): Promise<void> {
  const {
    client,
    logger,
    channel,
    user,
    threadTs,
    promptMessageTs,
    rawText,
    surface,
    channelType,
    allowedUserIds,
    allowedChannelIds,
    allowlistRoots,
    workspacesPath,
    auditPath,
    logDir,
    agentCommand,
    agentBackend,
    cursorApiKey,
    timeoutMs,
    defaultWorkspace,
    agentModel,
    getSlackApiErrorMessage,
  } = deps;

  if (!isChannelAllowed(channel, allowedChannelIds) || !isUserAllowed(user, allowedUserIds)) {
    await client.chat
      .postMessage({
        channel,
        thread_ts: threadTs,
        text: "⛔ You are not allowed to use this bridge, or the channel is not on the allowlist. Set `ALLOWED_SLACK_USER_IDS` (and optionally `ALLOWED_SLACK_CHANNEL_IDS`) in the bridge `.env`.",
      })
      .catch((e) => logger.error(e));
    return;
  }

  const wfLog = (message: string, err?: unknown) => {
    if (err !== undefined) {
      logger.warn(`${message}: ${err instanceof Error ? err.message : String(err)}`);
    } else {
      logger.warn(message);
    }
  };

  enqueueBridgeWorkflowEvent(
    {
      type: "inbound",
      channel,
      user,
      thread_ts: threadTs,
      prompt_message_ts: promptMessageTs,
      surface,
      agent_backend: agentBackend,
    },
    wfLog
  );

  const text = stripSlackMentions(rawText);
  const modelLabel =
    agentBackend === "sdk" ? mapAgentModelForSdk(agentModel) : agentModel ?? "default";
  const backendLabel =
    agentBackend === "sdk"
      ? `Cursor SDK local agent (model: \`${modelLabel}\`)`
      : `Cursor \`agent\` CLI (model: \`${modelLabel}\`)`;
  try {
    await client.chat.postMessage({
      channel,
      thread_ts: threadTs,
      text: `⏳ *Got it* — starting ${backendLabel}…`,
    });
  } catch (e) {
    logger.error(e);
  }

  const workspaces = loadWorkspacesMap(workspacesPath);
  const parsed = parseSlackMessage(text, { defaultWorkspace });
  if (!parsed.ok) {
    enqueueBridgeWorkflowEvent(
      {
        type: "parse_error",
        channel,
        user,
        thread_ts: threadTs,
        prompt_message_ts: promptMessageTs,
        surface,
        agent_backend: agentBackend,
        error: parsed.error,
      },
      wfLog
    );
    await client.chat
      .postMessage({
        channel,
        thread_ts: threadTs,
        text: `❌ *Parse error:* ${parsed.error}`,
      })
      .catch((e) => logger.error(e));
    await addOutcomeReaction(client, channel, promptMessageTs, false);
    return;
  }

  const { result } = resolveWorkspacePath(parsed, allowlistRoots, workspaces);
  if (!result.ok) {
    enqueueBridgeWorkflowEvent(
      {
        type: "path_error",
        channel,
        user,
        thread_ts: threadTs,
        prompt_message_ts: promptMessageTs,
        surface,
        agent_backend: agentBackend,
        error: result.error,
      },
      wfLog
    );
    await client.chat
      .postMessage({
        channel,
        thread_ts: threadTs,
        text: `❌ *Path error:* ${result.error}`,
      })
      .catch((e) => logger.error(e));
    await addOutcomeReaction(client, channel, promptMessageTs, false);
    return;
  }

  const workspace = result.resolved;
  let finalPrompt = parsed.prompt;
  const wantsContext = shouldCollectContext(parsed.prompt, threadTs !== promptMessageTs);
  let contextAttached = false;
  let contextReadFailedReason: string | null = null;
  try {
    const contextBuild = await maybeBuildContextBlock({
      client,
      channel,
      messageTs: promptMessageTs,
      threadTs,
      prompt: parsed.prompt,
    });
    if (contextBuild) {
      finalPrompt = attachSlackContextToUserPrompt(contextBuild.block, parsed.prompt, {
        threadScoped: contextBuild.threadScoped,
      });
      contextAttached = true;
    } else if (wantsContext) {
      await client.chat
        .postMessage({
          channel,
          thread_ts: threadTs,
          text: "ℹ️ Requested prior-chat context, but no matching messages were found in the selected timeframe.",
        })
        .catch((err) => {
          logger.error(err);
          // eslint-disable-next-line no-console
          console.error("[slack-bridge] chat.postMessage (no prior context info) failed:", err);
        });
    }
  } catch (e) {
    logger.warn("Failed to collect Slack context; continuing without it.");
    logger.debug(e);
    if (wantsContext) {
      const reason = getSlackApiErrorMessage(e);
      contextReadFailedReason = reason;
      enqueueBridgeWorkflowEvent(
        {
          type: "context_error",
          channel,
          user,
          thread_ts: threadTs,
          prompt_message_ts: promptMessageTs,
          surface,
          agent_backend: agentBackend,
          workspace,
          context_read_failed_reason: reason,
          error: reason,
        },
        wfLog
      );
      const scopeHint = historyScopeHintForChannel(channel, channelType);
      await client.chat
        .postMessage({
          channel,
          thread_ts: threadTs,
          text: `⚠️ Tried to read prior messages for context but failed (\`${reason}\`). Check Slack **Bot Token Scopes** (${scopeHint}), event subscriptions, and that the bot is in the channel or DM. Reinstall the app after changing scopes.`,
        })
        .catch((err) => {
          logger.error(err);
          // eslint-disable-next-line no-console
          console.error("[slack-bridge] chat.postMessage (context read failure) failed:", err);
        });
    }
  }

  finalPrompt = applyAgentPromptPolicies({
    userPrompt: parsed.prompt,
    finalPrompt,
    wantsContext,
    contextAttached,
    contextReadFailedReason,
    surface,
  });

  finalPrompt = await maybeAppendGcpMonitoringLogSummary(finalPrompt, promptMessageTs, logger);

  const agentInput = buildAgentPrompt(parsed, finalPrompt) + SLACK_AGENT_REPLY_STYLE;
  logFullAgentPrompt(agentInput);
  const userId = user;

  appendAuditLine(auditPath, {
    slackUser: userId,
    workspace,
    promptHash: hashPrompt(agentInput),
  });

  setImmediate(() => {
    void (async () => {
      const r = await withWorkspaceLock(workspace, () =>
        agentBackend === "sdk"
          ? runAgentSdk(workspace, agentInput, {
              apiKey: cursorApiKey,
              timeoutMs,
              logDir,
              model: agentModel,
            })
          : runAgentCli(workspace, agentInput, {
              command: agentCommand,
              timeoutMs,
              logDir,
              model: agentModel,
            })
      );
      if (r && typeof r === "object" && "blocked" in r && (r as { blocked: boolean }).blocked) {
        const msg = (r as { message: string }).message;
        enqueueBridgeWorkflowEvent(
          {
            type: "agent_fail",
            channel,
            user,
            thread_ts: threadTs,
            prompt_message_ts: promptMessageTs,
            surface,
            agent_backend: agentBackend,
            workspace,
            blocked: true,
            error: msg,
          },
          wfLog
        );
        await client.chat
          .postMessage({
            channel,
            thread_ts: threadTs,
            text: `😢 *Skipped* — ${msg}`,
          })
          .catch((e) => logger.error(e));
        await addOutcomeReaction(client, channel, promptMessageTs, false);
        return;
      }
      const out = r as RunAgentResult;
      const ok = out.exitCode === 0;
      if (ok) {
        enqueueBridgeWorkflowEvent(
          {
            type: "agent_ok",
            channel,
            user,
            thread_ts: threadTs,
            prompt_message_ts: promptMessageTs,
            surface,
            agent_backend: agentBackend,
            workspace,
            exit_code: out.exitCode,
            log_file: out.logFile,
          },
          wfLog
        );
      } else {
        enqueueBridgeWorkflowEvent(
          {
            type: "agent_fail",
            channel,
            user,
            thread_ts: threadTs,
            prompt_message_ts: promptMessageTs,
            surface,
            agent_backend: agentBackend,
            workspace,
            exit_code: out.exitCode,
            log_file: out.logFile,
            error:
              out.exitCode === null
                ? "agent exited with no exit code"
                : `agent exit code ${out.exitCode}`,
          },
          wfLog
        );
      }
      const reply = formatSlackChatMessage(out, ok);
      const body = ok
        ? reply
        : `💥 *Run failed*\n\n${reply}${out.logFile ? `\n\n📎 _log:_ \`${out.logFile}\`` : ""}`;
      await client.chat
        .postMessage({
          channel,
          thread_ts: threadTs,
          text: body,
        })
        .catch((e) => logger.error(e));
      await addOutcomeReaction(client, channel, promptMessageTs, ok);
    })();
  });
}
