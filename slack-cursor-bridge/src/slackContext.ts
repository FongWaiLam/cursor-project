import { bridgeDebugPromptEnabled } from "./debugPrompt.js";

const DEFAULT_LOOKBACK_MS = 7 * 24 * 60 * 60 * 1000;
const PAGE_SIZE = 20;
const CONTEXT_LIMIT = 20;

const JOIN_LEAVE_SUBTYPES = new Set(["channel_join", "channel_leave"]);

const STRONG_HISTORY_HINT_RE =
  /\b(previous|earlier|before|above|as discussed|follow[ -]?up|continue|same (thread|channel)|this channel|in this channel|last (message|chat|discussion)|what i said|summari[sz]e .* (channel|thread)|what happened)\b/i;

type SlackMessage = {
  ts?: string;
  text?: string;
  user?: string;
  /** Present on many bot/app messages; preferred human-readable app name. */
  bot_profile?: { name?: string };
  /** Legacy / custom integration bot display string when `user` is absent. */
  username?: string;
  bot_id?: string;
  subtype?: string;
  thread_ts?: string;
  files?: { name?: string; title?: string }[];
};

type SlackHistoryResponse = {
  messages?: SlackMessage[];
  has_more?: boolean;
  response_metadata?: { next_cursor?: string };
};

type SlackUserInfoResponse = {
  ok?: boolean;
  user?: {
    name?: string;
    real_name?: string;
    profile?: { display_name?: string; real_name?: string };
  };
};

type SlackBotInfoResponse = {
  ok?: boolean;
  bot?: { name?: string };
};

type SlackClientLike = {
  conversations: {
    history: (args: {
      channel: string;
      limit?: number;
      oldest?: string;
      latest?: string;
      inclusive?: boolean;
      cursor?: string;
    }) => Promise<SlackHistoryResponse>;
    replies: (args: {
      channel: string;
      ts: string;
      limit?: number;
      oldest?: string;
      latest?: string;
      inclusive?: boolean;
      cursor?: string;
    }) => Promise<SlackHistoryResponse>;
  };
  /** Optional: when set, member `U…` ids in history are resolved to display names (`users:read`). */
  users?: {
    info: (args: { user: string }) => Promise<SlackUserInfoResponse>;
  };
  /** Optional: resolves `bot_id` when no `username` / `bot_profile.name` (`bots:read`). */
  bots?: {
    info: (args: { bot: string }) => Promise<SlackBotInfoResponse>;
  };
};

export type ContextCollectionInput = {
  client: SlackClientLike;
  channel: string;
  messageTs: string;
  threadTs: string;
  prompt: string;
};

export type ConversationSurface =
  | "public_channel"
  | "private_channel"
  | "im"
  | "mpim"
  | "unknown";

/**
 * Best-effort surface for OAuth scope hints. `G…` IDs are ambiguous (private channel vs mpim);
 * prefer `channelType` from Slack message payloads when available.
 */
export function inferConversationSurface(channelId: string, channelType?: string): ConversationSurface {
  const ct = channelType?.toLowerCase();
  if (ct === "im") {
    return "im";
  }
  if (ct === "mpim") {
    return "mpim";
  }
  if (ct === "channel") {
    return "public_channel";
  }
  if (ct === "group") {
    return "private_channel";
  }
  if (channelId.startsWith("D")) {
    return "im";
  }
  if (channelId.startsWith("C")) {
    return "public_channel";
  }
  if (channelId.startsWith("G")) {
    return "private_channel";
  }
  return "unknown";
}

/** Short hint listing the history scope(s) most likely needed for this conversation. */
export function historyScopeHintForSurface(surface: ConversationSurface): string {
  switch (surface) {
    case "public_channel":
      return "`channels:history`";
    case "private_channel":
      return "`groups:history` (private channels); for **group DMs** also `mpim:history`";
    case "im":
      return "`im:history`";
    case "mpim":
      return "`mpim:history`";
    default:
      return "`channels:history`, `groups:history`, `im:history`, and `mpim:history` as applicable";
  }
}

export function historyScopeHintForChannel(channelId: string, channelType?: string): string {
  return historyScopeHintForSurface(inferConversationSurface(channelId, channelType));
}

function parseTs(ts: string | undefined): number | null {
  if (!ts) {
    return null;
  }
  const value = Number.parseFloat(ts);
  return Number.isFinite(value) ? value : null;
}

function normalizeText(s: string | undefined): string {
  return (s ?? "").replace(/\s+/g, " ").trim();
}

/**
 * Lexicographic compare for Slack `ts` (`sec.frac`). Avoids float precision issues
 * when deciding which messages are strictly before the triggering message.
 */
export function compareSlackTs(a: string, b: string): number {
  const [aInt, aFracRaw = ""] = a.split(".");
  const [bInt, bFracRaw = ""] = b.split(".");
  let intCmp = 0;
  try {
    const A = BigInt(aInt || "0");
    const B = BigInt(bInt || "0");
    if (A < B) {
      intCmp = -1;
    } else if (A > B) {
      intCmp = 1;
    }
  } catch {
    intCmp = aInt.localeCompare(bInt, undefined, { numeric: true });
  }
  if (intCmp !== 0) {
    return intCmp;
  }
  const pad = Math.max(aFracRaw.length, bFracRaw.length, 1);
  const af = aFracRaw.padEnd(pad, "0");
  const bf = bFracRaw.padEnd(pad, "0");
  return af < bf ? -1 : af > bf ? 1 : 0;
}

/** True iff `messageTs` is strictly before `boundaryTs` (the current user message). */
function slackTsStrictlyBefore(messageTs: string | undefined, boundaryTs: string): boolean {
  if (!messageTs) {
    return false;
  }
  return compareSlackTs(messageTs, boundaryTs) < 0;
}

function displayMessageText(message: SlackMessage): string {
  const t = normalizeText(message.text);
  if (t.length > 0) {
    return t;
  }
  const files = message.files;
  if (files?.length) {
    const names = files.map((f) => f.name || f.title || "unnamed").join(", ");
    return `_(shared ${files.length} file(s): ${names})_`;
  }
  return "_(no text)_";
}

function pickUserDisplayName(user: NonNullable<SlackUserInfoResponse["user"]>): string {
  const fromProfile =
    user.profile?.display_name?.trim() ||
    user.profile?.real_name?.trim();
  const real = user.real_name?.trim();
  const legacyName = user.name?.trim();
  return fromProfile || real || legacyName || "";
}

async function fetchUserDisplayNames(
  client: SlackClientLike,
  userIds: Iterable<string>
): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  const info = client.users?.info;
  if (!info) {
    for (const id of userIds) {
      out.set(id, id);
    }
    return out;
  }
  for (const uid of userIds) {
    try {
      const res = await info({ user: uid });
      if (res.ok && res.user) {
        const label = pickUserDisplayName(res.user);
        out.set(uid, label || uid);
      } else {
        out.set(uid, uid);
      }
    } catch {
      out.set(uid, uid);
    }
  }
  return out;
}

async function fetchBotDisplayNames(
  client: SlackClientLike,
  botIds: Iterable<string>
): Promise<Map<string, string>> {
  const out = new Map<string, string>();
  const info = client.bots?.info;
  if (!info) {
    for (const id of botIds) {
      out.set(id, "Bot");
    }
    return out;
  }
  for (const bid of botIds) {
    try {
      const res = await info({ bot: bid });
      if (res.ok && res.bot?.name?.trim()) {
        out.set(bid, res.bot.name.trim());
      } else {
        out.set(bid, "Bot");
      }
    } catch {
      out.set(bid, "Bot");
    }
  }
  return out;
}

function inlineBotAuthorName(message: SlackMessage): string | undefined {
  const fromProfile = message.bot_profile?.name?.trim();
  if (fromProfile) {
    return fromProfile;
  }
  const un = message.username?.trim();
  if (un) {
    return un;
  }
  return undefined;
}

function collectBotIdsNeedingLookup(messages: SlackMessage[]): string[] {
  const ids: string[] = [];
  for (const m of messages) {
    if (m.user) {
      continue;
    }
    if (inlineBotAuthorName(m)) {
      continue;
    }
    if (m.bot_id) {
      ids.push(m.bot_id);
    }
  }
  return [...new Set(ids)];
}

function resolveMessageAuthorLabel(
  message: SlackMessage,
  userDisplayById: Map<string, string>,
  botDisplayById: Map<string, string>
): string {
  if (message.user) {
    return userDisplayById.get(message.user) ?? message.user;
  }
  const inline = inlineBotAuthorName(message);
  if (inline) {
    return inline;
  }
  if (message.bot_id) {
    return botDisplayById.get(message.bot_id) ?? "Bot";
  }
  return "unknown";
}

async function buildAuthorByTsMap(
  client: SlackClientLike,
  messages: SlackMessage[]
): Promise<Map<string, string>> {
  const userIds = new Set<string>();
  for (const m of messages) {
    if (m.user) {
      userIds.add(m.user);
    }
  }
  const userDisplayById = await fetchUserDisplayNames(client, userIds);
  const botDisplayById = await fetchBotDisplayNames(client, collectBotIdsNeedingLookup(messages));
  const byTs = new Map<string, string>();
  for (const m of messages) {
    if (!m.ts) {
      continue;
    }
    byTs.set(m.ts, resolveMessageAuthorLabel(m, userDisplayById, botDisplayById));
  }
  return byTs;
}

function shouldSkipMessage(message: SlackMessage, boundaryTs: string): boolean {
  if (JOIN_LEAVE_SUBTYPES.has(message.subtype ?? "")) {
    return true;
  }
  return !slackTsStrictlyBefore(message.ts, boundaryTs);
}

function unitToMs(unit: string): number {
  const normalized = unit.toLowerCase();
  if (normalized.startsWith("min")) {
    return 60_000;
  }
  if (normalized.startsWith("hour") || normalized === "hr" || normalized === "hrs" || normalized === "h") {
    return 60 * 60_000;
  }
  if (normalized.startsWith("day") || normalized === "d") {
    return 24 * 60 * 60_000;
  }
  if (normalized.startsWith("week") || normalized === "w") {
    return 7 * 24 * 60 * 60_000;
  }
  if (normalized.startsWith("month")) {
    return 30 * 24 * 60 * 60_000;
  }
  return 0;
}

export function extractRequestedLookbackMs(prompt: string): number | null {
  const text = prompt.toLowerCase();
  const ranged = /\b(?:last|past)\s+(\d{1,3})\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\b/i.exec(
    text
  );
  if (ranged) {
    const n = Number.parseInt(ranged[1] ?? "", 10);
    const ms = n * unitToMs(ranged[2] ?? "");
    return ms > 0 ? ms : null;
  }

  const ago = /\b(\d{1,3})\s*(minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\s*(?:ago|back)\b/i.exec(
    text
  );
  if (ago) {
    const n = Number.parseInt(ago[1] ?? "", 10);
    const ms = n * unitToMs(ago[2] ?? "");
    return ms > 0 ? ms : null;
  }

  if (/\byesterday\b/i.test(text)) {
    return 24 * 60 * 60_000;
  }
  if (/\btoday\b/i.test(text)) {
    return 12 * 60 * 60_000;
  }
  if (/\bthis week\b/i.test(text)) {
    return 7 * 24 * 60 * 60_000;
  }

  return null;
}

export function shouldCollectContext(prompt: string, isThreadReply: boolean): boolean {
  const clean = normalizeText(prompt);
  if (!clean) {
    return false;
  }
  if (extractRequestedLookbackMs(clean) !== null) {
    return true;
  }
  if (isThreadReply) {
    return true;
  }
  if (STRONG_HISTORY_HINT_RE.test(clean)) {
    return true;
  }
  if (/^(and|also|then|so)\b/i.test(clean)) {
    return true;
  }
  return false;
}

async function fetchChannelCandidates(
  client: SlackClientLike,
  channel: string,
  messageTs: string,
  oldestTs: string,
  boundaryTs: string
): Promise<SlackMessage[]> {
  const out: SlackMessage[] = [];
  let cursor: string | undefined;

  while (out.length < CONTEXT_LIMIT) {
    const resp = await client.conversations.history({
      channel,
      limit: PAGE_SIZE,
      latest: messageTs,
      inclusive: false,
      oldest: oldestTs,
      cursor,
    });
    const messages = resp.messages ?? [];
    for (const message of messages) {
      if (!shouldSkipMessage(message, boundaryTs)) {
        out.push(message);
        if (out.length >= CONTEXT_LIMIT) {
          break;
        }
      }
    }
    cursor = resp.response_metadata?.next_cursor?.trim() || undefined;
    if (!cursor || resp.has_more === false || messages.length === 0) {
      break;
    }
  }

  return out;
}

async function fetchThreadCandidates(
  client: SlackClientLike,
  channel: string,
  threadTs: string,
  messageTs: string,
  oldestTs: string,
  boundaryTs: string
): Promise<SlackMessage[]> {
  const out: SlackMessage[] = [];
  let cursor: string | undefined;

  while (out.length < CONTEXT_LIMIT) {
    const resp = await client.conversations.replies({
      channel,
      ts: threadTs,
      limit: PAGE_SIZE,
      latest: messageTs,
      inclusive: false,
      oldest: oldestTs,
      cursor,
    });
    const messages = resp.messages ?? [];
    for (const message of messages) {
      if (!shouldSkipMessage(message, boundaryTs)) {
        out.push(message);
        if (out.length >= CONTEXT_LIMIT) {
          break;
        }
      }
    }
    cursor = resp.response_metadata?.next_cursor?.trim() || undefined;
    if (!cursor || resp.has_more === false || messages.length === 0) {
      break;
    }
  }

  return out;
}

function buildContextBlock(
  messages: SlackMessage[],
  lookbackLabel: string,
  authorByTs: Map<string, string>,
  threadOnlyScope: boolean
): string | null {
  if (messages.length === 0) {
    return null;
  }
  const lines = messages.map((m) => {
    const ts = parseTs(m.ts);
    const at = ts !== null ? new Date(ts * 1000).toISOString() : "unknown-time";
    const who =
      (m.ts && authorByTs.get(m.ts)) ??
      resolveMessageAuthorLabel(m, new Map(), new Map());
    return `- [${at}] ${who}: ${displayMessageText(m)}`;
  });

  const intro = threadOnlyScope
    ? "Slack transcript (messages below were returned by the Slack API from **this thread only** (parent + replies); channel timeline outside this thread was not fetched; they are not from the Cursor IDE):"
    : "Slack transcript (messages below were returned by the Slack API from this channel/thread; they are not from the Cursor IDE):";

  return [
    intro,
    "",
    `Additional Slack context (${lookbackLabel}, max ${CONTEXT_LIMIT} messages):`,
    ...lines,
  ].join("\n");
}

/**
 * Puts Slack transcript **before** the user question so the model does not anchor on
 * “only this Cursor thread”. Strong instructions reduce refusals when context exists.
 */
export function attachSlackContextToUserPrompt(
  contextBlock: string,
  userPrompt: string,
  opts?: { threadScoped?: boolean }
): string {
  const threadScopeBullet = opts?.threadScoped
    ? "- **Thread scope:** The transcript below is **this Slack thread only** (parent + replies). Channel messages outside this thread were intentionally excluded—use it as the full evidence set for “this discussion” unless the user explicitly asks for the wider channel.\n"
    : "";

  const externalLinkBullet =
    "- **External links** (for example `console.cloud.google.com`, GitLab, dashboards): Slack only passes **URLs and visible text**. You do **not** have the user’s authenticated browser session. Use **error strings, stack fragments, class names, deployment/pod names**, and **URL parameters** (project id, error id, etc.) plus **code search in this agent’s workspace** to propose fixes or grep targets; say clearly when opening the live GCP Console / GitLab UI needs a human with credentials.\n";

  const bridge = `You are invoked by the **Slack → local Cursor bridge**. The next section is **Slack workspace message history** (fetched via Slack APIs). It is **not** the Cursor IDE chat transcript.

You **must**:
- When the user asks what was said “today”, to summarize the channel/DM/thread, or what “we” mentioned: answer **from the Slack transcript lines below** (paraphrase or quote them).
- **Not** say you only see one message, cannot see Slack, or cannot see DMs—unless the transcript section is empty, the evidence is right there.
- Treat the user’s “this chat / this DM” as **Slack**, not as “this agent session”, when the transcript applies.
${threadScopeBullet}${externalLinkBullet}
`;
  return `${bridge}${contextBlock}

---
User question (answer using the Slack transcript above when relevant):
${userPrompt.trim()}`;
}

export type SlackContextBuildResult = {
  /** Markdown block (Slack lines + header) before the bridge preamble is applied. */
  block: string;
  /** True when the transcript was built from this thread only (no channel timeline merge). */
  threadScoped: boolean;
};

export async function maybeBuildContextBlock(
  input: ContextCollectionInput
): Promise<SlackContextBuildResult | null> {
  const isThreadReply = input.threadTs !== input.messageTs;
  if (!shouldCollectContext(input.prompt, isThreadReply)) {
    return null;
  }

  const currentTs = parseTs(input.messageTs);
  if (currentTs === null) {
    return null;
  }

  const boundaryTs = input.messageTs;
  const requestedLookback = extractRequestedLookbackMs(input.prompt);
  const lookbackMs = requestedLookback ?? DEFAULT_LOOKBACK_MS;
  const oldestTs = String(Math.max(0, currentTs - lookbackMs / 1000));

  const label = isThreadReply
    ? requestedLookback
      ? "this thread (user-requested time range)"
      : "this thread"
    : requestedLookback
      ? "user-requested time range"
      : "last 7 days";

  let channelMessages: SlackMessage[] = [];
  let threadMessages: SlackMessage[] = [];

  if (isThreadReply) {
    threadMessages = await fetchThreadCandidates(
      input.client,
      input.channel,
      input.threadTs,
      input.messageTs,
      oldestTs,
      boundaryTs
    );
  } else {
    [channelMessages, threadMessages] = await Promise.all([
      fetchChannelCandidates(input.client, input.channel, input.messageTs, oldestTs, boundaryTs),
      fetchThreadCandidates(
        input.client,
        input.channel,
        input.threadTs,
        input.messageTs,
        oldestTs,
        boundaryTs
      ),
    ]);
  }

  if (bridgeDebugPromptEnabled()) {
    if (isThreadReply) {
      // eslint-disable-next-line no-console
      console.log("[slack-bridge] Slack context: thread reply — using conversations.replies only (no channel history merge).");
    }
    // eslint-disable-next-line no-console
    console.log(
      `[slack-bridge] SlackMessage[] channel candidates (${channelMessages.length}):\n${JSON.stringify(channelMessages, null, 2)}`
    );
    // eslint-disable-next-line no-console
    console.log(
      `[slack-bridge] SlackMessage[] thread candidates (${threadMessages.length}):\n${JSON.stringify(threadMessages, null, 2)}`
    );
  }

  const dedup = new Map<string, SlackMessage>();
  for (const message of [...channelMessages, ...threadMessages]) {
    if (message.ts) {
      dedup.set(message.ts, message);
    }
  }

  const merged = [...dedup.values()]
    .sort((a, b) => compareSlackTs(a.ts ?? "", b.ts ?? ""))
    .slice(-CONTEXT_LIMIT);

  if (bridgeDebugPromptEnabled()) {
    // eslint-disable-next-line no-console
    console.log(
      `[slack-bridge] SlackMessage[] merged into context block (${merged.length} of max ${CONTEXT_LIMIT}):\n${JSON.stringify(merged, null, 2)}`
    );
  }

  const authorByTs = await buildAuthorByTsMap(input.client, merged);
  const block = buildContextBlock(merged, label, authorByTs, isThreadReply);
  if (!block) {
    return null;
  }
  return { block, threadScoped: isThreadReply };
}
