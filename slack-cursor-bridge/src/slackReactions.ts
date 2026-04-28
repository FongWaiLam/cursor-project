import type { WebClient } from "@slack/web-api";

const DEFAULT_OK = "grinning";
const DEFAULT_ERR = "disappointed";

/**
 * Adds a single reaction on the **user’s prompt message** (the @mention that carried the request;
 * `event.ts` from `app_mention`). Best-effort; ignores duplicate / invalid name.
 */
export async function addOutcomeReaction(
  client: WebClient,
  channel: string,
  messageTs: string,
  ok: boolean
): Promise<void> {
  const name = (ok
    ? process.env.SLACK_REACTION_OK
    : process.env.SLACK_REACTION_ERR
  )?.trim();
  const resolved = name && name.length > 0 ? name : (ok ? DEFAULT_OK : DEFAULT_ERR);
  try {
    await client.reactions.add({
      channel,
      timestamp: messageTs,
      name: resolved,
    });
  } catch (e: unknown) {
    const err = e as { data?: { error?: string } };
    const code = err?.data?.error;
    if (code === "already_reacted" || code === "invalid_name") {
      return;
    }
  }
}
